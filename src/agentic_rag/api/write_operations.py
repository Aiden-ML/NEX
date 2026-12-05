"""Authenticated decisions apply exact retained Agent write requests, never new arguments."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.long_horizon.contracts import Reference

OperationId = Annotated[str, Field(pattern=r"^operation_[a-f0-9]{32}$")]


class WriteDecision(BaseModel):
    """A decision only; operation arguments remain the immutable server-side request."""

    model_config = ConfigDict(extra="forbid")
    approve: StrictBool


def create_write_operations_router(operations, principal_dependency):
    """Keep pending operations and approval receipts scoped to the authenticated chat owner."""
    router = APIRouter(
        prefix="/v1/workspace/chats/{chat_id}/operations", tags=["workspace"]
    )
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def list_operations(chat_id: Reference, principal: Caller):
        return operations.list(principal, chat_id)

    @router.post("/{operation_id}/decision")
    async def decide(
        chat_id: Reference,
        operation_id: OperationId,
        payload: WriteDecision,
        principal: Caller,
    ):
        return await operations.decide(
            principal, chat_id, operation_id, payload.approve
        )

    return router
