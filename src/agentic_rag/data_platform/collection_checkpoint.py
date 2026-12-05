"""Private state linking a source validator to a committed collection version."""

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class CollectionCheckpoint:
    """Bind an HTTP representation, trusted configuration and intake identity."""

    tenant_id: str
    source_id: str
    binding_fingerprint: str = field(repr=False)
    version_id: str
    etag: str | None = field(repr=False)
    sha256: str
    size_bytes: int


def collection_document_key(source_id: str) -> str:
    """Return the stable logical document key used by source collection."""
    return "collection:" + source_id
