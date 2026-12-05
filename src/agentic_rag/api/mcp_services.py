"""Authenticated import, discovery and invocation of saved MCP services."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.mcp_services import (
    McpConflict,
    McpConnectionError,
    McpServices,
)


class McpInput(BaseModel):
    """Import fields, with ownership and identity exclusively server-derived."""

    model_config = ConfigDict(extra="forbid")
    document: str = Field(min_length=1, max_length=131072)
    scope: Literal["personal", "enterprise"] = "personal"
    enabled: StrictBool = True
    recipients: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=500
    )


class McpEdit(McpInput):
    """Edit an owned/managed service against a positive expected configuration revision."""

    revision: int = Field(ge=1, strict=True)


class McpCall(BaseModel):
    """Invoke a selected tool with JSON arguments; writes require explicit permission."""

    model_config = ConfigDict(extra="forbid")
    arguments: dict[str, Any] = Field(default_factory=dict)
    allow_write: StrictBool = False


class _McpRoute(APIRoute):
    """Avoid echoing secret-containing JSON in validation or transport errors."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid MCP configuration fields") from None
            except McpConflict as error:
                raise HTTPException(409, str(error)) from None
            except McpConnectionError as error:
                raise HTTPException(502, str(error)) from None

        return handle


def create_mcp_router(
    service: McpServices, principal_dependency: Callable[..., Principal]
):
    """Expose real MCP operations under the current authenticated resource grant."""
    router = APIRouter(prefix="/v1/workspace/mcp", tags=["mcp"], route_class=_McpRoute)
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def list_services(principal: Caller):
        return service.list(principal)

    @router.post("/import", status_code=201)
    def import_document(payload: McpInput, principal: Caller):
        return service.save_document(principal, **payload.model_dump())

    @router.get("/{service_id}")
    def get(service_id: str, principal: Caller):
        return service.get(principal, service_id)

    @router.put("/{service_id}")
    def edit(service_id: str, payload: McpEdit, principal: Caller):
        return service.save_document(
            principal, service_id=service_id, **payload.model_dump()
        )[0]

    @router.post("/{service_id}/connect")
    async def connect(service_id: str, principal: Caller):
        return await service.discover(principal, service_id)

    @router.post("/{service_id}/tools/{tool_name}/call")
    async def call(
        service_id: str, tool_name: str, payload: McpCall, principal: Caller
    ):
        return await service.invoke(
            principal, service_id, tool_name, **payload.model_dump()
        )

    return router
