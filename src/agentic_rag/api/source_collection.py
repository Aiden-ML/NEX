"""Authenticated source collection trigger with a deployment-bound destination."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Depends

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.collection_service import SourceCollectionService


def create_source_collection_router(
    collection: SourceCollectionService,
    principal_dependency: Callable[..., Principal],
) -> APIRouter:
    """Expose an editor-only trigger that returns a durable intake task."""
    router = APIRouter(prefix="/v1/data", tags=["data"])

    @router.post("/sources/{source_id}/collect", status_code=202)
    async def collect_source(
        source_id: str, principal: Annotated[Principal, Depends(principal_dependency)]
    ):
        version, job_id = await collection.collect(principal, source_id)
        result = asdict(version)
        result.pop("cleaned_text")
        return {"version": result, "job_id": job_id}

    return router
