"""Approval and role management over explicitly shared tenant data sources."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import ResourceKind
from agentic_rag.data_platform.contracts import SourceKind, new_id, utc_now
from agentic_rag.data_platform.store import DataPlatformStore
from agentic_rag.persistence.enterprise_access import EnterpriseAccessStore

Decision = Literal["approved", "partial", "rejected"]
ServiceKind = Literal["model", "mcp", "subagent", "search_engine"]


@dataclass(frozen=True, slots=True)
class ServiceRef:
    """An organization-scoped service identity, excluding its configuration."""

    kind: ServiceKind
    id: str


@dataclass(frozen=True, slots=True)
class EnterpriseService:
    """Safe administrator inventory for assigning enterprise service use."""

    kind: ServiceKind
    id: str
    name: str
    enabled: bool


@dataclass(frozen=True, slots=True)
class MemberServiceOverride:
    """One personal service exception; inherit removes the stored exception."""

    kind: ServiceKind
    id: str
    mode: Literal["allow", "deny", "inherit"]


class AccessRequestDecided(ValueError):
    """A request already has a different terminal decision."""


@dataclass(frozen=True, slots=True)
class EnterpriseSource:
    """A source choice safe to show before the applicant has access to its data."""

    id: str
    name: str
    category: Literal["knowledge", "databases"]


@dataclass(frozen=True, slots=True)
class RoleRule:
    """A tenant-local named rule allowing read access to the selected sources."""

    id: str
    name: str
    source_ids: tuple[str, ...]
    service_refs: tuple[ServiceRef, ...] = ()


@dataclass(frozen=True, slots=True)
class MemberRole:
    """A role assignment for a deployment-managed identity in this tenant."""

    user_id: str
    role_id: str | None
    id: str = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "id", self.user_id)


@dataclass(frozen=True, slots=True)
class MemberSourceOverride:
    """An enterprise readership exception; inheritance means no stored override."""

    source_id: str
    mode: Literal["allow", "deny", "inherit"]


@dataclass(frozen=True, slots=True)
class AccessRequest:
    """One durable application and its decision, including historical grant scope."""

    id: str
    applicant_id: str
    source_ids: tuple[str, ...]
    reason: str
    status: Literal["pending", "approved", "partial", "rejected"]
    created_at: datetime
    reviewer_id: str | None
    decided_at: datetime | None
    note: str | None
    granted_source_ids: tuple[str, ...]
    active_granted_source_ids: tuple[str, ...] = ()
    applicant_name: str | None = None
    reviewer_name: str | None = None


def _request(row, active=(), applicant_name=None, reviewer_name=None) -> AccessRequest:
    return AccessRequest(
        row["id"],
        row["applicant_id"],
        tuple(json.loads(row["source_ids"])),
        row["reason"],
        row["status"],
        datetime.fromisoformat(row["created_at"]),
        row["reviewer_id"],
        datetime.fromisoformat(row["decided_at"]) if row["decided_at"] else None,
        row["note"],
        tuple(json.loads(row["granted_source_ids"])),
        active,
        applicant_name,
        reviewer_name,
    )


class EnterpriseAccessService:
    """Use signed tenant identities for applications, rules and ownership consent."""

    def __init__(
        self,
        store: EnterpriseAccessStore,
        data: DataPlatformStore,
        admins: frozenset[tuple[str, str]],
        managed_admin: Callable[[Principal], bool] | None = None,
        managed_identity: Callable[[Principal], str | None] | None = None,
    ) -> None:
        self.store = store
        self.data = data
        self.admins = admins
        self._managed_admin = managed_admin
        self._managed_identity = managed_identity
        self.service_inventory: Callable[[Principal], list[EnterpriseService]] = (
            lambda _principal: []
        )

    def services(self, principal: Principal) -> list[EnterpriseService]:
        """List only enterprise service identities for the authenticated admin."""
        self.require_admin(principal)
        return self.service_inventory(principal)

    def _require_services(self, principal, refs) -> None:
        allowed = {(item.kind, item.id) for item in self.services(principal)}
        if any((item.kind, item.id) not in allowed for item in refs):
            raise KeyError("an enterprise service was not found")

    def allows_service(self, principal, kind, resource_id, legacy_allowed=False):
        """Resolve live employee use; callers still enforce ownership and enabled state."""
        return self.store.service_access(
            principal.tenant_id, principal.user_id, kind, resource_id, legacy_allowed
        )

    def service_overrides(self, principal, user_id) -> list[MemberServiceOverride]:
        """Read explicit service exceptions for a verified same-organization member."""
        self.require_admin(principal)
        self._require_member(principal, user_id)
        return [
            MemberServiceOverride(row["kind"], row["resource_id"], row["mode"])
            for row in self.store.service_overrides(principal.tenant_id, user_id)
        ]

    def set_service_overrides(self, principal, user_id, overrides):
        """Patch supplied service exceptions atomically; omissions retain their values."""
        self.require_admin(principal)
        self._require_member(principal, user_id)
        if len({(item.kind, item.id) for item in overrides}) != len(overrides):
            raise ValueError("duplicate service overrides")
        with self.store.transaction(principal.tenant_id):
            self._require_services(principal, overrides)
            for item in overrides:
                if item.mode not in {"inherit", "allow", "deny"}:
                    raise ValueError("invalid service override mode")
                self.store.set_service_override(
                    principal.tenant_id, user_id, item.kind, item.id, item.mode
                )
        return self.service_overrides(principal, user_id)

    def clear_service_deny(self, principal, user_id, kind, resource_id):
        """Clear only a deny during an existing authenticated approval transaction."""
        self.require_admin(principal)
        self._require_member(principal, user_id)
        self.store.database.execute(
            "DELETE FROM enterprise_member_service_overrides WHERE tenant_id=? AND user_id=? AND kind=? AND resource_id=? AND mode='deny'",
            (principal.tenant_id, user_id, kind, resource_id),
        )

    def forget_service(self, principal, kind, resource_id):
        """Remove obsolete grants during permanent service removal, not temporary disable."""
        self.require_admin(principal)
        self.store.database.execute(
            "DELETE FROM enterprise_role_services WHERE tenant_id=? AND kind=? AND resource_id=?",
            (principal.tenant_id, kind, resource_id),
        )
        self.store.database.execute(
            "DELETE FROM enterprise_member_service_overrides WHERE tenant_id=? AND kind=? AND resource_id=?",
            (principal.tenant_id, kind, resource_id),
        )

    def _request(self, row) -> AccessRequest:
        tenant_id = row["tenant_id"]
        name = lambda user_id: (
            self._managed_identity(Principal(tenant_id, user_id))
            if self._managed_identity and user_id
            else None
        )
        return _request(
            row,
            self.store.active_approval_sources(tenant_id, row["id"]),
            name(row["applicant_id"]),
            name(row["reviewer_id"]),
        )

    def _require_member(self, principal: Principal, user_id: str) -> None:
        if (
            self._managed_identity
            and self._managed_identity(Principal(principal.tenant_id, user_id)) is None
        ):
            raise KeyError("organization member not found")

    def is_admin(self, principal: Principal) -> bool:
        """Check trusted deployment identities and persisted organization administrators."""
        return (principal.tenant_id, principal.user_id) in self.admins or (
            self._managed_admin is not None and self._managed_admin(principal)
        )

    def require_admin(self, principal: Principal) -> None:
        """Reject role changes and approvals from ordinary tenant members."""
        if not self.is_admin(principal):
            raise PermissionError("workspace administrator access is required")

    def set_source(self, principal: Principal, source_id: str, *, listed: bool) -> None:
        """Only the source owner can enroll it; the owner or an admin can delist it."""
        tenant_id = principal.tenant_id
        with self.store.transaction(tenant_id):
            policy = self.data.get_resource_policy(
                tenant_id, ResourceKind.SOURCE, source_id
            )
            if policy is None:
                raise KeyError(source_id)
            if policy.owner_id != principal.user_id and (
                listed or not self.is_admin(principal)
            ):
                raise PermissionError("source owner consent is required")
            self.data.get_source(tenant_id, source_id)
            self.store.set_source(tenant_id, source_id, listed=listed)

    def sources(
        self, principal: Principal, limit: int, offset: int
    ) -> list[EnterpriseSource]:
        """List the tenant's application choices without contents or connection settings."""
        return [
            EnterpriseSource(
                row["id"],
                row["name"],
                "databases" if row["kind"] == SourceKind.DATABASE else "knowledge",
            )
            for row in self.store.sources(principal.tenant_id, limit, offset)
        ]

    def source_ids(self, principal: Principal) -> frozenset[str]:
        """Identify enterprise enrollment when projecting already-authorized sources."""
        return self.store.source_ids(principal.tenant_id)

    def roles(self, principal: Principal, limit: int, offset: int) -> list[RoleRule]:
        """Return role rules for the tenant administrator's settings page."""
        self.require_admin(principal)
        names = {}
        selections: dict[str, list[str]] = {}
        for row in self.store.roles(principal.tenant_id, limit, offset):
            role_id = row["id"]
            names[role_id] = row["name"]
            selected = selections.setdefault(role_id, [])
            if row["source_id"] is not None:
                selected.append(row["source_id"])
        return [
            RoleRule(
                role_id,
                name,
                tuple(selections[role_id]),
                tuple(
                    ServiceRef(row["kind"], row["resource_id"])
                    for row in self.store.role_services(principal.tenant_id, role_id)
                ),
            )
            for role_id, name in names.items()
        ]

    def save_role(
        self,
        principal: Principal,
        name: str,
        source_ids: tuple[str, ...],
        role_id: str | None = None,
        service_refs: tuple[ServiceRef, ...] | None = None,
    ) -> RoleRule:
        """Create or replace a named reader rule using enrolled sources only."""
        self.require_admin(principal)
        tenant_id = principal.tenant_id
        source_ids = tuple(sorted(set(source_ids)))
        create = role_id is None
        resolved_id = role_id if role_id is not None else new_id("role")
        with self.store.transaction(tenant_id):
            self.store.require_sources(tenant_id, source_ids)
            if service_refs is not None:
                self._require_services(principal, service_refs)
            self.store.save_role(
                tenant_id, resolved_id, name, source_ids, create=create
            )
            if service_refs is not None:
                self.store.save_role_services(
                    tenant_id,
                    resolved_id,
                    sorted({(item.kind, item.id) for item in service_refs}),
                )
            refs = tuple(
                ServiceRef(row["kind"], row["resource_id"])
                for row in self.store.role_services(tenant_id, resolved_id)
            )
        return RoleRule(resolved_id, name, source_ids, refs)

    def delete_role(self, principal: Principal, role_id: str) -> None:
        """Remove the rule and revoke the access derived from its assignments."""
        self.require_admin(principal)
        with self.store.transaction(principal.tenant_id):
            self.store.delete_role(principal.tenant_id, role_id)

    def members(
        self, principal: Principal, limit: int, offset: int
    ) -> list[MemberRole]:
        """List assignments for verified user IDs; identity profiles come from the deployment."""
        self.require_admin(principal)
        return [
            MemberRole(row["user_id"], row["role_id"])
            for row in self.store.members(principal.tenant_id, limit, offset)
        ]

    def assign_role(
        self, principal: Principal, user_id: str, role_id: str | None
    ) -> MemberRole:
        """Replace or clear one member's assignment within the current tenant."""
        self.require_admin(principal)
        self._require_member(principal, user_id)
        with self.store.transaction(principal.tenant_id):
            self.store.assign_role(principal.tenant_id, user_id, role_id)
        return MemberRole(user_id, role_id)

    def overrides(
        self, principal: Principal, user_id: str
    ) -> list[MemberSourceOverride]:
        """Read a member's custom enterprise-source permissions for administrators."""
        self.require_admin(principal)
        self._require_member(principal, user_id)
        return [
            MemberSourceOverride(row["source_id"], row["mode"])
            for row in self.store.overrides(principal.tenant_id, user_id)
        ]

    def set_overrides(
        self,
        principal: Principal,
        user_id: str,
        changes: tuple[MemberSourceOverride, ...],
    ) -> list[MemberSourceOverride]:
        """Apply custom readership exceptions without changing the member's role.

        These exceptions control role and approval-derived source readership;
        ownership and separate direct resource/file grants retain their existing
        semantics. A later approved request supersedes an older denial.
        """
        self.require_admin(principal)
        self._require_member(principal, user_id)
        source_ids = tuple(change.source_id for change in changes)
        if len(set(source_ids)) != len(source_ids):
            raise ValueError("duplicate source overrides are not allowed")
        if any(change.mode not in {"allow", "deny", "inherit"} for change in changes):
            raise ValueError("invalid override mode")
        with self.store.transaction(principal.tenant_id):
            self.store.require_sources(principal.tenant_id, source_ids)
            for change in changes:
                self.store.set_override(
                    principal.tenant_id, user_id, change.source_id, change.mode
                )
        return self.overrides(principal, user_id)

    def submit(
        self, principal: Principal, source_ids: tuple[str, ...], reason: str
    ) -> AccessRequest:
        """Record an application in the caller's own name for named enterprise sources."""
        tenant_id = principal.tenant_id
        source_ids = tuple(sorted(set(source_ids)))
        request_id = new_id("access")
        with self.store.transaction(tenant_id):
            self.store.require_sources(tenant_id, source_ids)
            self.store.create_request(
                tenant_id,
                request_id,
                principal.user_id,
                source_ids,
                reason,
                utc_now().isoformat(),
            )
            return self._request(self.store.request(tenant_id, request_id))

    def requests(
        self, principal: Principal, limit: int, offset: int, *, inbox: bool
    ) -> list[AccessRequest]:
        """List the caller's applications or the administrator's tenant inbox."""
        if inbox:
            self.require_admin(principal)
        return [
            self._request(row)
            for row in self.store.requests(
                principal.tenant_id, None if inbox else principal.user_id, limit, offset
            )
        ]

    def request(self, principal: Principal, request_id: str) -> AccessRequest:
        """Load a request for its applicant or a tenant administrator."""
        record = self._request(self.store.request(principal.tenant_id, request_id))
        if record.applicant_id != principal.user_id and not self.is_admin(principal):
            raise KeyError(request_id)
        return record

    def decide(
        self,
        principal: Principal,
        request_id: str,
        status: Decision,
        selected: tuple[str, ...],
        note: str,
    ) -> AccessRequest:
        """Apply a decision and its reader grants together; identical retries are safe."""
        self.require_admin(principal)
        tenant_id = principal.tenant_id
        with self.store.transaction(tenant_id):
            record = self._request(self.store.request(tenant_id, request_id))
            if record.applicant_id == principal.user_id:
                raise PermissionError("applicants cannot review their own request")
            granted = _granted_sources(record.source_ids, status, selected, note)
            if record.status != "pending":
                if (
                    record.status,
                    record.granted_source_ids,
                    record.note,
                    record.reviewer_id,
                ) == (status, granted, note, principal.user_id):
                    return record
                raise AccessRequestDecided("an access decision already exists")
            self.store.require_sources(tenant_id, granted)
            self.store.decide(
                tenant_id,
                request_id,
                record.applicant_id,
                principal.user_id,
                status,
                granted,
                note,
                utc_now().isoformat(),
            )
            return self._request(self.store.request(tenant_id, request_id))

    def revoke_approval(
        self, principal: Principal, source_id: str, user_id: str
    ) -> None:
        """Remove the user's active approval grant while retaining the decision history."""
        self.require_admin(principal)
        with self.store.transaction(principal.tenant_id):
            self.store.revoke_approval(principal.tenant_id, source_id, user_id)


def _granted_sources(
    requested: tuple[str, ...], status: Decision, selected: tuple[str, ...], note: str
) -> tuple[str, ...]:
    if status in ("partial", "rejected") and not note:
        raise ValueError("a decision note is required")
    chosen = set(selected)
    if not chosen.issubset(requested):
        raise ValueError("granted sources must be in the request")
    if status == "partial":
        if not chosen or len(chosen) == len(requested):
            raise ValueError("partial approval requires a proper subset of sources")
        return tuple(sorted(chosen))
    if status == "approved":
        if chosen and chosen != set(requested):
            raise ValueError("full approval covers all requested sources")
        return requested
    if chosen:
        raise ValueError("rejected requests cannot grant sources")
    return ()
