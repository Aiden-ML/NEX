"""Authenticated resource grant APIs; owner identity is never client writable."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.service import DataPlatformService


class GrantRequest(BaseModel):
    """Only a grant role can be updated; reject mass-assigned ownership fields."""

    model_config = ConfigDict(extra="forbid")
    role: AccessRole


class InheritanceRequest(BaseModel):
    """Disable/enable dynamic parent inheritance without changing the owner."""

    model_config = ConfigDict(extra="forbid")
    inherit_from_source: StrictBool


def create_data_access_router(
    service: DataPlatformService, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Manage explicit resource grants using verified identity and current ACLs.

    Document URLs use a version ID; the permission rule covers its logical key
    across all versions. Only resource managers can inspect grants or modify
    them. Removing a direct grant does not remove access inherited from a source.
    """
    router = APIRouter(prefix="/v1/data", tags=["data-access"])

    def resource(principal, category, resource_id):
        if category == "sources":
            return service.get_source(principal, resource_id)
        return service.get_version(principal, resource_id)

    @router.get("/{resource_type}/{resource_id}/permissions")
    def inspect_permissions(
        resource_type: Literal["sources", "documents"],
        resource_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ):
        return service.access.inspect(
            principal, resource(principal, resource_type, resource_id)
        )

    @router.put("/{resource_type}/{resource_id}/permissions/{user_id}", status_code=204)
    def grant_permission(
        resource_type: Literal["sources", "documents"],
        resource_id: str,
        user_id: str,
        payload: GrantRequest,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ):
        service.access.grant(
            principal,
            resource(principal, resource_type, resource_id),
            user_id,
            payload.role,
        )

    @router.delete(
        "/{resource_type}/{resource_id}/permissions/{user_id}", status_code=204
    )
    def revoke_permission(
        resource_type: Literal["sources", "documents"],
        resource_id: str,
        user_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ):
        service.access.revoke(
            principal, resource(principal, resource_type, resource_id), user_id
        )

    @router.patch("/documents/{version_id}/permissions", status_code=204)
    def change_inheritance(
        version_id: str,
        payload: InheritanceRequest,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ):
        service.access.set_inheritance(
            principal,
            service.get_version(principal, version_id),
            payload.inherit_from_source,
        )

    return router
