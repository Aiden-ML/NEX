"""Resource identity and durable access rules, independent of HTTP and identity providers."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from agentic_rag.data_platform.contracts import utc_now


class ResourceKind(StrEnum):
    """A document policy addresses its logical key across all versions."""

    SOURCE = "source"
    DOCUMENT = "document"


class AccessRole(StrEnum):
    """Cumulative resource privileges; ownership additionally stays immutable."""

    READER = "reader"
    EDITOR = "editor"
    MANAGER = "manager"


@dataclass(frozen=True, slots=True)
class ResourcePolicy:
    """Owner and optional dynamic source inheritance for one tenant resource.

    Source policies have no parent and do not inherit. Document policy IDs are
    tenant-scoped logical document keys; parent_source_id binds their source.
    The owner, identity and parent never change through a policy update.
    """

    tenant_id: str
    kind: ResourceKind
    resource_id: str
    owner_id: str
    parent_source_id: str | None = None
    inherit_from_source: bool = False
    created_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class ResourceGrant:
    """An explicit user grant; absence can still inherit a parent source grant."""

    tenant_id: str
    kind: ResourceKind
    resource_id: str
    user_id: str
    role: AccessRole


@dataclass(frozen=True, slots=True)
class AccessAuditEvent:
    """Append-only permission decision/change record, committed with the change."""

    id: str
    tenant_id: str
    kind: ResourceKind
    resource_id: str
    actor_id: str
    action: str
    subject_id: str | None = None
    role: AccessRole | None = None
    inherit_from_source: bool | None = None
    created_at: datetime = field(default_factory=utc_now)
