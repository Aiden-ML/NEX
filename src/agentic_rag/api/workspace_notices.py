"""Current account's persistent notification inbox."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from agentic_rag.contracts import Principal
from agentic_rag.runtime.workspace_notices import WorkspaceNotices


def create_notices_router(
    service: WorkspaceNotices, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Read and acknowledge only authenticated personal receipts."""
    router = APIRouter(prefix="/v1/workspace/notices", tags=["notices"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def notices(principal: Caller):
        return service.list(principal)

    @router.post("/read-all", status_code=204)
    def read_all(principal: Caller):
        service.read(principal)
        return Response(status_code=204)

    @router.post("/{notice_id}/read", status_code=204)
    def read(notice_id: str, principal: Caller):
        service.read(principal, notice_id)
        return Response(status_code=204)

    return router
