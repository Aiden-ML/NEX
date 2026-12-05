"""Shared publication validation/state machine without SQL or HTTP dependencies."""

import re
from dataclasses import fields
from datetime import datetime

from agentic_rag.data_platform.access_contracts import ResourceKind
from agentic_rag.data_platform.publication_contracts import (
    IndexPublication,
    PublicationStatus,
)

COLUMNS = tuple(field.name for field in fields(IndexPublication))
MUTABLE = ("status", "kb_id", "record_id", "content_rev", "last_error", "updated_at")
IDENTITY = tuple(name for name in COLUMNS if name not in MUTABLE)
TRANSITIONS = {
    PublicationStatus.PLANNED: {PublicationStatus.CREATING, PublicationStatus.DELETING},
    PublicationStatus.CREATING: {
        PublicationStatus.KB_READY,
        PublicationStatus.CREATE_REJECTED,
        PublicationStatus.DELETING,
    },
    PublicationStatus.CREATE_REJECTED: {
        PublicationStatus.CREATING,
        PublicationStatus.DELETING,
    },
    PublicationStatus.KB_READY: {PublicationStatus.PUSHING, PublicationStatus.DELETING},
    PublicationStatus.PUSHING: {
        PublicationStatus.SUBMITTED,
        PublicationStatus.DELETING,
    },
    PublicationStatus.SUBMITTED: {
        PublicationStatus.INDEXED,
        PublicationStatus.DELETING,
    },
    PublicationStatus.INDEXED: {PublicationStatus.DELETING},
    PublicationStatus.DELETING: {PublicationStatus.DELETED},
    PublicationStatus.DELETED: set(),
}


class PublicationStorageMixin:
    """Hosts supply locked read/write hooks sharing their intake transaction."""

    def save_publication(self, publication: IndexPublication) -> None:
        """Save an owned version intent or advance its one-way state in one unit.

        Missing/foreign versions raise KeyError/PermissionError; invalid identity
        or transitions raise ValueError. Parent and owner must match provisioned
        document policy. Remote record ids are globally unique within store_id.
        SQL errors propagate; no remote call occurs within this method.
        """
        validate(publication)
        with self.document_transaction(
            "", "publication:" + publication.store_id + ":" + publication.version_id
        ):
            version = self.get_version(publication.tenant_id, publication.version_id)
            if (version.source_id, version.document_key) != (
                publication.source_id,
                publication.document_key,
            ):
                raise ValueError("Publication must match its local version")
            policy = self.get_resource_policy(
                publication.tenant_id, ResourceKind.DOCUMENT, publication.document_key
            )
            if (
                policy is None
                or policy.parent_source_id != publication.source_id
                or policy.owner_id != publication.owner_id
            ):
                raise PermissionError(
                    "Publication must use the provisioned document owner"
                )
            previous = self._find_publication(
                publication.store_id, publication.version_id
            )
            if previous is None:
                if publication.status != PublicationStatus.PLANNED:
                    raise ValueError("Publication must be planned before remote I/O")
            else:
                if previous.tenant_id != publication.tenant_id:
                    raise PermissionError("Publication belongs to another tenant")
                if any(
                    getattr(previous, name) != getattr(publication, name)
                    for name in IDENTITY
                ):
                    raise ValueError("Publication identity cannot change")
                if (
                    publication.status != previous.status
                    and publication.status not in TRANSITIONS[previous.status]
                ):
                    raise ValueError("Publication cannot skip or reverse states")
                if publication.updated_at < previous.updated_at:
                    raise ValueError("Publication timestamp cannot move backwards")
                for name in ("kb_id", "record_id", "content_rev"):
                    if getattr(previous, name) is not None and getattr(
                        previous, name
                    ) != getattr(publication, name):
                        raise ValueError("Publication remote identity cannot change")
            if publication.record_id is not None:
                bound = self._find_record_publication(
                    publication.store_id, publication.record_id
                )
                if bound is not None and bound.version_id != publication.version_id:
                    raise ValueError(
                        "Upstream record already belongs to a local version"
                    )
            self._write_publication(publication)

    def get_publication(
        self, tenant_id: str, version_id: str, store_id: str
    ) -> IndexPublication | None:
        """Read only an owned intent; missing/foreign versions return None."""
        with self._publication_lock:
            value = self._find_publication(store_id, version_id)
            return value if value and value.tenant_id == tenant_id else None

    def get_record_publication(
        self, tenant_id: str, record_id: str, store_id: str
    ) -> IndexPublication | None:
        """Resolve a native record only inside its tenant and backend identity."""
        with self._publication_lock:
            value = self._find_record_publication(store_id, record_id)
            return value if value and value.tenant_id == tenant_id else None


class MemoryPublicationMixin(PublicationStorageMixin):
    """In-memory hooks; host snapshots publication rows on every nested transaction."""

    @property
    def _publication_lock(self):
        return self._lock

    def _find_publication(self, store_id, version_id):
        return self.publications.get((store_id, version_id))

    def _find_record_publication(self, store_id, record_id):
        return next(
            (
                item
                for item in self.publications.values()
                if item.store_id == store_id and item.record_id == record_id
            ),
            None,
        )

    def _write_publication(self, value):
        self.publications[(value.store_id, value.version_id)] = value


def validate(value: IndexPublication) -> None:
    """Bound persisted identities, states and ordered chunk references."""
    for name in IDENTITY:
        if name in {"chunk_ids", "created_at"}:
            continue
        text = getattr(value, name)
        bound = 500 if name == "document_key" else 256
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > bound
            or "\x00" in text
        ):
            raise ValueError("Invalid publication identity field")
    if not re.fullmatch(r"[0-9a-f]{64}", value.payload_sha256):
        raise ValueError("Publication payload digest must be SHA256")
    if type(value.chunk_ids) is not tuple or not 1 <= len(value.chunk_ids) <= 20_000:
        raise ValueError("Publication requires bounded unique ordered chunk ids")
    if any(
        not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", item)
        for item in value.chunk_ids
    ):
        raise ValueError("Invalid publication chunk id")
    if len(set(value.chunk_ids)) != len(value.chunk_ids):
        raise ValueError("Publication requires unique ordered chunk ids")
    if not isinstance(value.status, PublicationStatus):
        raise ValueError("Invalid publication state")  # noqa: TRY004 - stable validation contract
    for name in ("kb_id", "record_id"):
        item = getattr(value, name)
        if item is not None and (
            not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", item)
        ):
            raise ValueError("Invalid publication remote id")
    if value.content_rev is not None and (
        not isinstance(value.content_rev, str)
        or not re.fullmatch(r"[0-9a-f]{16}", value.content_rev)
    ):
        raise ValueError("Invalid publication content revision")
    if value.last_error is not None and (
        not isinstance(value.last_error, str)
        or not re.fullmatch(r"[A-Za-z0-9_ .:()-]{1,256}", value.last_error)
    ):
        raise ValueError("Publication errors must use bounded safe codes")
    for timestamp in (value.created_at, value.updated_at):
        if not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
            raise ValueError("Publication timestamps must be aware")
    if value.updated_at < value.created_at:
        raise ValueError("Publication update cannot precede creation")
    if value.status in {
        PublicationStatus.PLANNED,
        PublicationStatus.CREATING,
        PublicationStatus.CREATE_REJECTED,
    } and any(
        item is not None for item in (value.kb_id, value.record_id, value.content_rev)
    ):
        raise ValueError("Unconfirmed publication cannot bind remote identities")
    if value.status in {PublicationStatus.KB_READY, PublicationStatus.PUSHING} and (
        value.kb_id is None
        or value.record_id is not None
        or value.content_rev is not None
    ):
        raise ValueError("Publication workspace must be confirmed before pushing")
    if value.status in {PublicationStatus.SUBMITTED, PublicationStatus.INDEXED} and any(
        item is None for item in (value.kb_id, value.record_id, value.content_rev)
    ):
        raise ValueError("Submitted publication requires a complete native receipt")
