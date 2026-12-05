"""Authenticated long-horizon conversation endpoints."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from pydantic import ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.long_horizon.contracts import (
    ArchiveEntry,
    ArchivePage,
    MemoryInput,
    NonBlankText,
    Reference,
    TaskDefinition,
    TaskMemory,
)
from agentic_rag.long_horizon.service import LongHorizonService


class AdvanceRequest(MemoryInput):
    """Run a bounded number of windows against this expected revision."""

    revision: int = Field(ge=0)
    max_windows: int = Field(default=1, ge=1, le=3)
    allow_review: StrictBool = True


class GuidanceRequest(MemoryInput):
    """Append a verbatim instruction from the authenticated caller."""

    revision: int = Field(ge=0)
    model_config = ConfigDict(str_strip_whitespace=False)

    message: NonBlankText = Field(max_length=1700)


class ReviewRequest(MemoryInput):
    """Check each criterion in its original order for the current candidate."""

    revision: int = Field(ge=0)
    verified: tuple[StrictBool, ...] = Field(min_length=1, max_length=8)
    notes: str = Field(default="", max_length=1400)


def create_long_horizon_router(
    service: LongHorizonService, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Mount long-horizon operations over an owned, resumable conversation."""

    router = APIRouter(prefix="/v1/agent/conversations", tags=["long-horizon"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.post("", status_code=status.HTTP_201_CREATED)
    def create(payload: TaskDefinition, principal: Caller) -> TaskMemory:
        """Create a task with immutable user-defined success conditions."""
        return service.create(principal, payload)

    @router.get("/{task_id}")
    def get(task_id: Reference, principal: Caller) -> TaskMemory:
        """Return the latest committed revision and candidate reference."""
        return service.store.get(principal, task_id)

    @router.post("/{task_id}/run")
    async def run(
        task_id: Reference, payload: AdvanceRequest, principal: Caller
    ) -> TaskMemory:
        """Run fresh windows until the budget or review boundary is reached."""
        return await service.advance(
            principal,
            task_id,
            payload.revision,
            payload.max_windows,
            allow_review=payload.allow_review,
        )

    @router.post("/{task_id}/guidance")
    def guidance(
        task_id: Reference, payload: GuidanceRequest, principal: Caller
    ) -> TaskMemory:
        """Add an instruction that will appear verbatim in subsequent windows."""
        return service.add_guidance(
            principal, task_id, payload.revision, payload.message
        )

    @router.post("/{task_id}/review")
    def review(
        task_id: Reference, payload: ReviewRequest, principal: Caller
    ) -> TaskMemory:
        """Accept or reopen the candidate according to independent criterion checks."""
        return service.review(
            principal, task_id, payload.revision, payload.verified, payload.notes
        )

    @router.get("/{task_id}/archive")
    def search(
        task_id: Reference,
        principal: Caller,
        query: Annotated[str, Query(min_length=1, max_length=200)],
    ) -> list[ArchiveEntry]:
        """Find archive references by literal search within the owned conversation."""
        service.store.get(principal, task_id)
        return service.store.search(task_id, query)

    @router.get("/{task_id}/archive/{entry_id}")
    def read(
        task_id: Reference,
        entry_id: Reference,
        principal: Caller,
        offset: Annotated[int, Query(ge=0, le=2 * 1024 * 1024)] = 0,
        limit: Annotated[int, Query(ge=1, le=3500)] = 3500,
    ) -> ArchivePage:
        """Read the exact archived content using bounded character offsets."""
        service.store.get(principal, task_id)
        return service.store.read(task_id, entry_id, offset, limit)

    return router
