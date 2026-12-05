"""Workbench API for enterprise source discovery, approvals and role assignment."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from agentic_rag.contracts import Principal
from agentic_rag.runtime.enterprise_access import (
    AccessRequest,
    Decision,
    EnterpriseAccessService,
    EnterpriseService,
    EnterpriseSource,
    MemberRole,
    MemberServiceOverride,
    MemberSourceOverride,
    RoleRule,
    ServiceKind,
    ServiceRef,
)

Identifier = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)
]
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2**31 - 1)]
RouteID = Annotated[str, Path(min_length=1, max_length=256)]


class ServiceRefInput(BaseModel):
    """A validated enterprise service identity, never connection configuration."""

    model_config = ConfigDict(extra="forbid")
    kind: ServiceKind
    id: Identifier


class ServiceOverrideInput(ServiceRefInput):
    """Set a service exception: inherit clears it; allow/deny override role-derived access."""

    mode: Literal["inherit", "allow", "deny"]


class ServiceOverridesInput(BaseModel):
    """Patch up to 100 named service exceptions; omitted services retain their rules."""

    model_config = ConfigDict(extra="forbid")
    overrides: tuple[ServiceOverrideInput, ...] = Field(max_length=100)


class RoleInput(BaseModel):
    """Set a named role's explicit source readership."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    source_ids: tuple[Identifier, ...] = Field(default=(), max_length=100)
    service_refs: tuple[ServiceRefInput, ...] | None = Field(
        default=None, max_length=100
    )


class AssignmentInput(BaseModel):
    """Assign an existing role or clear the assignment with null."""

    model_config = ConfigDict(extra="forbid")
    role_id: Identifier | None


class ApplicationInput(BaseModel):
    """Request reader access for the authenticated applicant."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=2000)
    source_ids: tuple[Identifier, ...] = Field(min_length=1, max_length=100)


class OverrideChange(BaseModel):
    """Adjust an enrolled source without modifying the shared job-role template."""

    model_config = ConfigDict(extra="forbid")
    source_id: Identifier
    mode: Literal["inherit", "allow", "deny"]


class OverrideInput(BaseModel):
    """Patch up to 100 source exceptions without editing the shared role template."""

    model_config = ConfigDict(extra="forbid")
    changes: tuple[OverrideChange, ...] = Field(max_length=100)


class DecisionInput(BaseModel):
    """Decide an application, selecting a proper subset for partial approval."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    status: Decision
    granted_source_ids: tuple[Identifier, ...] = Field(default=(), max_length=100)
    note: str = Field(default="", max_length=2000)


def create_enterprise_access_router(
    service: EnterpriseAccessService, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Expose tenant-scoped routes with the existing authentication dependency."""
    router = APIRouter(prefix="/v1/workspace/access", tags=["enterprise-access"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("/services")
    def list_services(principal: Caller) -> list[EnterpriseService]:
        """Return the full administrator-only enterprise service catalog without secrets."""
        return service.services(principal)

    @router.get("/members/{user_id}/service-overrides")
    def service_overrides(
        user_id: RouteID, principal: Caller
    ) -> list[MemberServiceOverride]:
        """Read explicit service exceptions without modifying inherited rules."""
        return service.service_overrides(principal, user_id)

    @router.put("/members/{user_id}/service-overrides")
    def set_service_overrides(
        user_id: RouteID, payload: ServiceOverridesInput, principal: Caller
    ) -> list[MemberServiceOverride]:
        """Patch supplied services; inherit removes the exception and omissions are retained."""
        return service.set_service_overrides(
            principal,
            user_id,
            tuple(
                MemberServiceOverride(item.kind, item.id, item.mode)
                for item in payload.overrides
            ),
        )

    @router.get("/sources")
    def list_sources(
        principal: Caller, limit: Limit = 50, offset: Offset = 0
    ) -> list[EnterpriseSource]:
        """List the source choices available to this tenant's applicants."""
        return service.sources(principal, limit, offset)

    @router.put("/sources/{source_id}", status_code=204)
    def enroll_source(source_id: RouteID, principal: Caller) -> None:
        """Enroll the caller's source for enterprise roles and approvals."""
        service.set_source(principal, source_id, listed=True)

    @router.delete("/sources/{source_id}", status_code=204)
    def delist_source(source_id: RouteID, principal: Caller) -> None:
        """Withdraw a source and revoke its derived enterprise access."""
        service.set_source(principal, source_id, listed=False)

    @router.delete("/sources/{source_id}/approvals/{user_id}", status_code=204)
    def revoke_approval(
        source_id: RouteID, user_id: RouteID, principal: Caller
    ) -> None:
        """Revoke a member's approval grant while retaining decision history."""
        service.revoke_approval(principal, source_id, user_id)

    @router.get("/roles")
    def list_roles(
        principal: Caller, limit: Limit = 50, offset: Offset = 0
    ) -> list[RoleRule]:
        """List tenant role rules for administrators."""
        return service.roles(principal, limit, offset)

    @router.post("/roles", status_code=201)
    def create_role(payload: RoleInput, principal: Caller) -> RoleRule:
        """Create a reader role for the selected enterprise sources."""
        return service.save_role(
            principal,
            payload.name,
            payload.source_ids,
            service_refs=tuple(
                ServiceRef(item.kind, item.id) for item in payload.service_refs
            )
            if payload.service_refs is not None
            else None,
        )

    @router.put("/roles/{role_id}")
    def update_role(
        role_id: RouteID, payload: RoleInput, principal: Caller
    ) -> RoleRule:
        """Replace the role's name and source selection for all assigned members."""
        return service.save_role(
            principal,
            payload.name,
            payload.source_ids,
            role_id,
            service_refs=tuple(
                ServiceRef(item.kind, item.id) for item in payload.service_refs
            )
            if payload.service_refs is not None
            else None,
        )

    @router.delete("/roles/{role_id}", status_code=204)
    def delete_role(role_id: RouteID, principal: Caller) -> None:
        """Remove the role and clear the corresponding member assignments."""
        service.delete_role(principal, role_id)

    @router.get("/members")
    def list_members(
        principal: Caller, limit: Limit = 50, offset: Offset = 0
    ) -> list[MemberRole]:
        """List user IDs with configured enterprise roles."""
        return service.members(principal, limit, offset)

    @router.put("/members/{user_id}/role")
    def assign_role(
        user_id: RouteID, payload: AssignmentInput, principal: Caller
    ) -> MemberRole:
        """Set or clear a user's role using the tenant administrator's identity."""
        return service.assign_role(principal, user_id, payload.role_id)

    @router.get("/members/{user_id}/overrides")
    def list_overrides(
        user_id: RouteID, principal: Caller
    ) -> list[MemberSourceOverride]:
        """Read the member's explicit enterprise readership exceptions."""
        return service.overrides(principal, user_id)

    @router.put("/members/{user_id}/overrides")
    def set_overrides(
        user_id: RouteID, payload: OverrideInput, principal: Caller
    ) -> list[MemberSourceOverride]:
        """Apply only the supplied changes; omitted sources remain unchanged."""
        return service.set_overrides(
            principal,
            user_id,
            tuple(
                MemberSourceOverride(change.source_id, change.mode)
                for change in payload.changes
            ),
        )

    @router.get("/requests")
    def list_requests(
        principal: Caller, limit: Limit = 50, offset: Offset = 0, inbox: bool = False
    ) -> list[AccessRequest]:
        """List personal applications or the administrator's tenant inbox."""
        return service.requests(principal, limit, offset, inbox=inbox)

    @router.post("/requests", status_code=201)
    def submit_request(payload: ApplicationInput, principal: Caller) -> AccessRequest:
        """Request reader access to the selected knowledge or database sources."""
        return service.submit(principal, payload.source_ids, payload.reason)

    @router.get("/requests/{request_id}")
    def get_request(request_id: RouteID, principal: Caller) -> AccessRequest:
        """Show request details and approval history to the applicant or an administrator."""
        return service.request(principal, request_id)

    @router.post("/requests/{request_id}/decision")
    def decide(
        request_id: RouteID, payload: DecisionInput, principal: Caller
    ) -> AccessRequest:
        """Apply a full approval, partial approval, or rejection and return the decision."""
        return service.decide(
            request_id=request_id,
            principal=principal,
            status=payload.status,
            selected=payload.granted_source_ids,
            note=payload.note,
        )

    return router
