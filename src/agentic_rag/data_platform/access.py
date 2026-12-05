"""Default-deny resource authorization and atomic, audited grant management.

Document keys identify policies across revisions. Source grants are inherited
dynamically unless disabled, so parent revocation affects later checks. Internal
workers have an explicit server-only principal flag; names or headers cannot
confer this privilege. Tenant isolation is checked even for internal workers.
"""

from collections.abc import Callable
from dataclasses import asdict, replace

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import (
    AccessAuditEvent,
    AccessRole,
    ResourceGrant,
    ResourceKind,
    ResourcePolicy,
)
from agentic_rag.data_platform.contracts import (
    DataSource,
    DocumentVersion,
    new_id,
    require_tenant,
)
from agentic_rag.data_platform.store import DataPlatformStore

_RANK = {None: 0, AccessRole.READER: 1, AccessRole.EDITOR: 2, AccessRole.MANAGER: 3}
Resource = DataSource | DocumentVersion


def resource_identity(resource: Resource) -> tuple[ResourceKind, str]:
    """Map a stored resource to its stable tenant-local policy key."""
    if isinstance(resource, DocumentVersion):
        return ResourceKind.DOCUMENT, resource.document_key
    return ResourceKind.SOURCE, resource.id


class ResourceAccessControl:
    """Authorize current state and keep permission mutation/audit in one transaction."""

    def __init__(
        self,
        store: DataPlatformStore,
        *,
        is_grant_recipient: Callable[[Principal], bool] | None = None,
    ) -> None:
        self.store = store
        self._is_grant_recipient = is_grant_recipient

    def role(self, principal: Principal, resource: Resource) -> AccessRole | None:
        """Return effective cumulative role; missing policy is denied, never claimed."""
        require_tenant(principal, resource.tenant_id)
        if principal.is_system:
            return AccessRole.MANAGER
        kind, resource_id = resource_identity(resource)
        policy = self.store.get_resource_policy(principal.tenant_id, kind, resource_id)
        if policy is None:
            return None
        if (
            isinstance(resource, DocumentVersion)
            and policy.parent_source_id != resource.source_id
        ):
            raise PermissionError("Document permissions have a different parent source")
        direct = AccessRole.MANAGER if policy.owner_id == principal.user_id else None
        grant = self.store.get_resource_grant(
            principal.tenant_id, kind, resource_id, principal.user_id
        )
        if grant is not None and _RANK[grant.role] > _RANK[direct]:
            direct = grant.role
        if (
            kind == ResourceKind.SOURCE
            and direct is None
            and self.store.has_enterprise_source_access(
                principal.tenant_id, resource_id, principal.user_id
            )
        ):
            return AccessRole.READER
        if isinstance(resource, DocumentVersion) and policy.inherit_from_source:
            source = self.store.get_source(principal.tenant_id, resource.source_id)
            inherited = self.role(principal, source)
            if _RANK[inherited] > _RANK[direct]:
                direct = inherited
        return direct

    def require(
        self, principal: Principal, resource: Resource, role: AccessRole
    ) -> AccessRole:
        """Return the effective role or reject access before any side effects."""
        effective = self.role(principal, resource)
        if effective is None or _RANK[effective] < _RANK[role]:
            raise PermissionError("Resource permission denied")
        return effective

    def create(
        self,
        principal: Principal,
        resource: Resource,
        *,
        legacy: bool = False,
        owner_id: str | None = None,
    ) -> ResourcePolicy:
        """Create a policy inside resource creation or an explicit offline bootstrap.

        Callers own the outer transaction and resource existence validation.
        Never use this method to claim an existing unowned resource over HTTP.
        """
        require_tenant(principal, resource.tenant_id)
        kind, resource_id = resource_identity(resource)
        existing = self.store.get_resource_policy(
            principal.tenant_id, kind, resource_id
        )
        if existing is not None:
            raise ValueError("Resource permissions already exist")
        is_document = isinstance(resource, DocumentVersion)
        if owner_id is not None and not legacy:
            raise ValueError("Owner override is restricted to offline bootstrap")
        owner_id = owner_id or principal.user_id
        if is_document and not legacy:
            parent = self.store.get_resource_policy(
                principal.tenant_id, ResourceKind.SOURCE, resource.source_id
            )
            if parent is None:
                raise PermissionError("Source permissions must be provisioned first")
            owner_id = parent.owner_id
        policy = ResourcePolicy(
            principal.tenant_id,
            kind,
            resource_id,
            owner_id,
            parent_source_id=resource.source_id if is_document else None,
            inherit_from_source=is_document,
        )
        self.store.save_resource_policy(policy)
        self._audit(
            principal,
            resource,
            "bootstrap" if legacy else "created",
            subject_id=owner_id,
        )
        return policy

    def inspect(self, principal: Principal, resource: Resource) -> dict:
        """Return policy, grants and recent audit only to a resource manager."""
        self.require(principal, resource, AccessRole.MANAGER)
        kind, resource_id = resource_identity(resource)
        policy = self.store.get_resource_policy(principal.tenant_id, kind, resource_id)
        if policy is None:
            raise KeyError("Resource permissions are not provisioned")
        return {
            "policy": asdict(policy),
            "grants": [
                asdict(grant)
                for grant in self.store.list_resource_grants(
                    principal.tenant_id, kind, resource_id
                )
            ],
            "audit": [
                asdict(event)
                for event in self.store.list_access_events(
                    principal.tenant_id, kind, resource_id
                )
            ],
        }

    def grant(
        self, principal: Principal, resource: Resource, user_id: str, role: AccessRole
    ) -> None:
        """Upsert and audit a grant for an eligible recipient without changing ownership."""
        kind, resource_id = resource_identity(resource)
        with (
            self.store.document_guard(principal.tenant_id, resource_id),
            self.store.document_transaction(principal.tenant_id, resource_id),
        ):
            self.require(principal, resource, AccessRole.MANAGER)
            if self._is_grant_recipient is not None and not self._is_grant_recipient(
                Principal(principal.tenant_id, user_id)
            ):
                raise KeyError("organization member not found")
            self.store.save_resource_grant(
                ResourceGrant(principal.tenant_id, kind, resource_id, user_id, role)
            )
            self._audit(principal, resource, "grant", subject_id=user_id, role=role)

    def revoke(self, principal: Principal, resource: Resource, user_id: str) -> None:
        """Remove an explicit grant; a separate inherited grant can still authorize."""
        kind, resource_id = resource_identity(resource)
        with (
            self.store.document_guard(principal.tenant_id, resource_id),
            self.store.document_transaction(principal.tenant_id, resource_id),
        ):
            self.require(principal, resource, AccessRole.MANAGER)
            self.store.delete_resource_grant(
                principal.tenant_id, kind, resource_id, user_id
            )
            self._audit(principal, resource, "revoke", subject_id=user_id)

    def set_inheritance(
        self, principal: Principal, resource: DocumentVersion, enabled: bool
    ) -> None:
        """Update document inheritance only; preserve immutable owner and parent."""
        with (
            self.store.document_guard(principal.tenant_id, resource.document_key),
            self.store.document_transaction(principal.tenant_id, resource.document_key),
        ):
            self.require(principal, resource, AccessRole.MANAGER)
            policy = self.store.get_resource_policy(
                principal.tenant_id, ResourceKind.DOCUMENT, resource.document_key
            )
            if policy is None:
                raise KeyError("Resource permissions are not provisioned")
            self.store.save_resource_policy(
                replace(policy, inherit_from_source=enabled)
            )
            self._audit(principal, resource, "inheritance", inherit_from_source=enabled)

    def _audit(self, principal, resource, action, **details):
        kind, resource_id = resource_identity(resource)
        self.store.save_access_event(
            AccessAuditEvent(
                new_id("access"),
                principal.tenant_id,
                kind,
                resource_id,
                principal.user_id,
                action,
                **details,
            )
        )
