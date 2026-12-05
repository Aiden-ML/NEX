"""Read-only authenticated directory and revision navigation; no file content."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.catalog_contracts import CatalogQuery, SourceCategory
from agentic_rag.data_platform.contracts import DocumentStatus, JobStatus
from agentic_rag.data_platform.service import DataPlatformService


def create_data_catalog_router(
    service: DataPlatformService, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Expose keyset pages; source filters and cursors cannot grant resource access."""
    router = APIRouter(prefix="/v1/data", tags=["data"])

    @router.get("/documents")
    def list_documents(
        principal: Annotated[Principal, Depends(principal_dependency)],
        source_id: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
        status: DocumentStatus | None = None,
        job_status: JobStatus | None = None,
        query: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        after_key: Annotated[str | None, Query(min_length=1, max_length=500)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        source_category: SourceCategory | None = None,
    ):
        """List latest visible revisions; deleted latest revisions remain tombstones."""
        return asdict(
            service.catalog.documents(
                principal,
                CatalogQuery(
                    source_id,
                    status,
                    job_status,
                    query,
                    after_key,
                    limit,
                    source_category,
                ),
            )
        )

    @router.get("/documents/{version_id}/versions")
    def list_versions(
        version_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
        before_version: Annotated[int | None, Query(ge=1, le=2147483647)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ):
        """Read descending revision metadata under the logical document's current ACL."""
        return asdict(
            service.catalog.versions(
                principal, version_id, before_version=before_version, limit=limit
            )
        )

    return router
