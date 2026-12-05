"""Authenticated, bounded raw-file intake and data-processing inspection APIs."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from agentic_rag.api.file_body import read_file_body
from agentic_rag.api.json_body import read_json_body
from agentic_rag.api.platform_requests import TextIngestRequest
from agentic_rag.api.responses import public_value
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import DocumentStatus
from agentic_rag.data_platform.parsing import ParseLimits
from agentic_rag.data_platform.service import DataPlatformService

_TEXT_REQUEST_BYTES = 25 * 1024 * 1024


def create_data_file_router(
    service: DataPlatformService, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Expose authenticated text and raw-byte intake and inspect processing state.

    For raw uploads, the body contains file bytes and query parameters identify
    the source, key and display name. Optional deduplication reuses an exact
    latest intake and its original job. Authentication determines tenant and user.
    Raw/cleaned document content is not returned by inspection endpoints.
    """

    router = APIRouter(prefix="/v1/data", tags=["data"])

    @router.post(
        "/documents/text",
        status_code=202,
        responses={
            413: {"description": "JSON body exceeds the byte limit"},
            422: {
                "description": "Validation Error",
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/HTTPValidationError"}
                    }
                },
            },
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": TextIngestRequest.model_json_schema()
                    }
                },
            }
        },
    )
    async def ingest_text(
        request: Request, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        """Queue JSON text from a source editor after identifying the caller."""
        payload = await read_json_body(request, _TEXT_REQUEST_BYTES, TextIngestRequest)
        version, job_id = await run_in_threadpool(
            service.ingest_text, principal, **payload.model_dump()
        )
        public_version = public_value(version)
        public_version["cleaned_text"] = ""
        job_status = "queued"
        if payload.deduplicate:
            job = await run_in_threadpool(service.get_job, principal, job_id)
            job_status = job.status.value
        return {"version": public_version, "job_id": job_id, "status": job_status}

    @router.post("/documents/file", status_code=202)
    async def ingest_file(
        request: Request,
        principal: Annotated[Principal, Depends(principal_dependency)],
        source_id: Annotated[str, Query(min_length=1)],
        document_key: Annotated[str, Query(min_length=1, max_length=500)],
        name: Annotated[str, Query(min_length=1, max_length=500)],
        deduplicate: Annotated[
            bool, Query(description="Reuse an exact match to the latest intake")
        ] = False,
    ):
        source = service.get_source(principal, source_id)
        service.access.require(principal, source, AccessRole.EDITOR)
        content = await read_file_body(request, ParseLimits().max_bytes)
        version, job_id = await run_in_threadpool(
            service.ingest_file,
            principal,
            source_id=source_id,
            document_key=document_key,
            name=name,
            content=content,
            content_type=request.headers.get(
                "content-type", "application/octet-stream"
            ),
            deduplicate=deduplicate,
        )
        # A reused revision may already contain a processed body. Keep the
        # intake response's existing empty field for both new and reused versions.
        public_version = asdict(version)
        public_version["cleaned_text"] = ""
        return {"version": public_version, "job_id": job_id}

    @router.get("/documents/{version_id}")
    def inspect_document(
        version_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        document, role = service.get_version_with_role(principal, version_id)
        version = asdict(document)
        version.pop("cleaned_text")
        version["access_role"] = role.value
        return version

    @router.get("/documents/{version_id}/preview")
    def preview_document(
        version_id: str,
        response: Response,
        principal: Annotated[Principal, Depends(principal_dependency)],
        offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
        limit: Annotated[int, Query(ge=1, le=20000)] = 10000,
    ):
        """Page published, cleaned text under current ACLs without exposing raw originals.

        Each request rechecks the document permission. Draft and deleted versions
        return 409. Offsets past the end return an empty page. No state changes.
        """
        version = service.get_version(principal, version_id)
        if version.status != DocumentStatus.PUBLISHED:
            raise HTTPException(409, "Only published documents can be previewed")
        text = version.cleaned_text
        end = min(offset + limit, len(text))
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return {
            "id": version.id,
            "name": version.name,
            "text": text[offset:end],
            "offset": offset,
            "total_characters": len(text),
            "next_offset": end if end < len(text) else None,
        }

    @router.get("/documents/{version_id}/lineage")
    def inspect_lineage(
        version_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        return [asdict(event) for event in service.get_lineage(principal, version_id)]

    @router.get("/documents/{version_id}/publication")
    def inspect_publication(
        version_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        """Return the current safe publication state, excluding native identities."""
        publication = service.get_publication_status(principal, version_id)
        if publication is None:
            return {"publication": None}
        return {
            "publication": {
                "status": publication.status,
                "last_error": publication.last_error,
                "updated_at": publication.updated_at,
            }
        }

    @router.get("/jobs/{job_id}")
    def inspect_job(
        job_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        return asdict(service.get_job(principal, job_id))

    @router.post("/documents/{version_id}/rebuild", status_code=202)
    def rebuild_document(
        version_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        version, job_id = service.rebuild_document(principal, version_id)
        return {"version": asdict(version), "job_id": job_id}

    @router.get("/jobs/{job_id}/delivery")
    def inspect_delivery(
        job_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        """Return the latest recorded delivery, or null for a manual job."""
        message = service.get_delivery(principal, job_id)
        return {"delivery": asdict(message) if message is not None else None}

    @router.get("/sources/{source_id}/delivery-backlog")
    def inspect_source_delivery_backlog(
        source_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        """Return aggregate delivery state without listing individual jobs."""
        return asdict(service.get_source_delivery_backlog(principal, source_id))

    @router.post("/jobs/{job_id}/delivery", status_code=202)
    def recover_delivery(
        job_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        """Schedule transport for one authorized historical queued job."""
        return {"delivery": asdict(service.recover_delivery(principal, job_id))}

    @router.get("/uploads/{raw_object_id}")
    def inspect_original_upload(
        raw_object_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ):
        """Expose safe upload/cleanup status to managers, excluding provider object keys."""
        upload = asdict(service.get_original_upload(principal, raw_object_id))
        upload.pop("object_key")
        return upload

    @router.delete("/documents/{version_id}", status_code=204)
    def delete_document(
        version_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        service.delete_version(principal, version_id)

    return router
