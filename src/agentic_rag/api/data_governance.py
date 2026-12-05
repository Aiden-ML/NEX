"""Admin-only policy and actual resource-authorization history over existing audit tables."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.data_governance import GovernanceConflict


class GovernanceInput(BaseModel):
    """Only additive masks and the current policy revision are client writable."""

    model_config = ConfigDict(extra="forbid")
    mask_credentials: StrictBool
    mask_bank: StrictBool
    revision: int = Field(ge=0, strict=True)


def create_governance_router(governance, principal_dependency):
    """Return bounded, tenant-scoped audit metadata without any document or secret bodies."""
    router = APIRouter(
        prefix="/v1/workspace/admin/data/governance", tags=["data-governance"]
    )
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def inspect(principal: Caller):
        return governance.inspect(principal)

    @router.put("")
    def save(payload: GovernanceInput, principal: Caller):
        try:
            return governance.save(
                principal, payload.model_dump(exclude={"revision"}), payload.revision
            )
        except GovernanceConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.get("/access-events")
    def events(
        principal: Caller,
        # A 32-character UTC timestamp, a separator, and up to 256 ID characters.
        before: str | None = Query(default=None, max_length=32 + 1 + 256),
    ):
        governance.require_admin(principal)
        # Existing canonical UTC timestamps plus unique IDs form a stable cursor.
        clause, parameters = "", [principal.tenant_id]
        if before:
            parts = before.split("|", 1)
            if len(parts) != 2:
                raise HTTPException(400, "Invalid audit cursor")
            clause = " AND (created_at<? OR (created_at=? AND id<?))"
            parameters.extend([parts[0], parts[0], parts[1]])
        rows = governance.db.fetch_all(
            "SELECT id,kind,resource_id,actor_id,action,subject_id,role,inherit_from_source,created_at FROM resource_access_events WHERE tenant_id=?"
            + clause
            + " ORDER BY created_at DESC,id DESC LIMIT 101",
            tuple(parameters),
        )
        items = [dict(row) for row in rows[:100]]
        last = items[-1] if items else None
        return {
            "items": items,
            "next_cursor": f"{last['created_at']}|{last['id']}"
            if len(rows) > 100
            else None,
        }

    return router
