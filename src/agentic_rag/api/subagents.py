"""Authenticated Subagent management and real standalone invocation endpoints."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.subagents import SubagentConflict, Subagents


class SubagentInput(BaseModel):
    """Instructions and permitted assignment; identity is always server-derived."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    role_key: str = Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")
    description: str = Field(min_length=1, max_length=1000)
    instructions: str = Field(min_length=1, max_length=12000)
    model_connection_id: (
        Annotated[str, Field(pattern=r"^(model_[a-f0-9]{32}|deployment)$")] | None
    ) = None
    scope: Literal["personal", "enterprise"] = "personal"
    enabled: StrictBool = True
    recipients: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=500
    )
    timeout_seconds: int = Field(default=120, ge=10, le=180, strict=True)


class SubagentEdit(SubagentInput):
    """An edit includes its last observed revision."""

    revision: int = Field(ge=1, strict=True)


class SubagentTask(BaseModel):
    """A complete bounded task for a standalone, current-account invocation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    task: str = Field(min_length=1, max_length=20000)


def create_subagents_router(
    service: Subagents, principal_dependency: Callable[..., Principal]
):
    """Expose visible definitions, manager-only writes and caller-owned results."""
    router = APIRouter(prefix="/v1/workspace/subagents", tags=["subagents"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def list_subagents(principal: Caller):
        return service.list(principal)

    @router.post("", status_code=201)
    def create(payload: SubagentInput, principal: Caller):
        return service.save(principal, payload.model_dump())

    @router.get("/{subagent_id}")
    def get(subagent_id: str, principal: Caller):
        return service.get(principal, subagent_id)

    @router.put("/{subagent_id}")
    def edit(subagent_id: str, payload: SubagentEdit, principal: Caller):
        try:
            return service.save(
                principal,
                payload.model_dump(exclude={"revision"}),
                subagent_id=subagent_id,
                revision=payload.revision,
            )
        except SubagentConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.get("/{subagent_id}/runs")
    def runs(
        subagent_id: str,
        principal: Caller,
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ):
        return service.runs(principal, subagent_id, offset=offset, limit=limit)

    @router.post("/{subagent_id}/runs", status_code=201)
    async def run(subagent_id: str, payload: SubagentTask, principal: Caller):
        try:
            return await service.run(principal, subagent_id, payload.task)
        except SubagentConflict as error:
            raise HTTPException(409, str(error)) from error

    return router
