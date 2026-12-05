"""Administrator control of durable source sync policies and actual capture receipts."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.source_sync import SourceSyncConflict


class SyncInput(BaseModel):
    """A bounded interval and current revision; identity and destinations are server owned."""

    model_config = ConfigDict(extra="forbid")
    interval_seconds: int = Field(ge=60, le=604800, strict=True)
    enabled: StrictBool
    revision: int | None = Field(default=None, ge=1, strict=True)


def create_source_sync_router(service, principal_dependency):
    """Expose current-source authorization on every read, save, and manual trigger."""
    router = APIRouter(prefix="/v1/data/sources", tags=["source-sync"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("/{source_id}/sync")
    def inspect(source_id: str, principal: Caller):
        return service.inspect(principal, source_id)

    @router.put("/{source_id}/sync")
    def save(source_id: str, payload: SyncInput, principal: Caller):
        try:
            return service.save(
                principal,
                source_id,
                payload.interval_seconds,
                payload.enabled,
                payload.revision,
            )
        except SourceSyncConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.post("/{source_id}/sync/run")
    async def run(source_id: str, principal: Caller):
        try:
            await service.execute(principal, source_id)
        except SourceSyncConflict as error:
            raise HTTPException(409, str(error)) from error
        return service.inspect(principal, source_id)

    return router
