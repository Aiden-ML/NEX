"""Conservative, transaction-local matching of one logical document's latest intake."""

import hashlib
import json
from collections.abc import Mapping, Sequence

from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    DocumentVersion,
    LineageEvent,
    RawObject,
)
from agentic_rag.data_platform.object_storage import ObjectStore
from agentic_rag.data_platform.original_contracts import OriginalStatus
from agentic_rag.data_platform.store import DataPlatformStore

METADATA_FINGERPRINT = "intake_metadata_sha256"
_CREATION_EVENTS = {"ingested", "rebuild_requested"}


def metadata_fingerprint(metadata: Mapping[str, object]) -> str | None:
    """Hash JSON metadata with stable object ordering, preserving types and lists.

    Return None for unsupported/nonfinite values rather than changing legacy
    intake validation. Unknown metadata can never authorize duplicate reuse.
    """
    try:
        encoded = json.dumps(
            dict(metadata),
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        return None
    return hashlib.sha256(encoded).hexdigest()


def creation_event(
    events: Sequence[LineageEvent], version_id: str
) -> LineageEvent | None:
    """Return the unique creation edge, never a later processing/delete job."""
    matches = [
        event
        for event in events
        if event.event_type in _CREATION_EVENTS and version_id in event.output_ids
    ]
    return matches[0] if len(matches) == 1 else None


def original_metadata_fingerprint(
    store: DataPlatformStore, version: DocumentVersion
) -> str | None:
    """Recover intake metadata identity across processing and rebuilds.

    Older published versions and rebuilds without a snapshot fail closed because
    parsing can overwrite user metadata. An untouched original draft remains
    comparable when its intake edge is present.
    Reads join the caller's document transaction; no original bytes are fetched.
    """
    events = store.list_lineage(version.tenant_id, version.id)
    event = creation_event(events, version.id)
    if event is None:
        return None
    if METADATA_FINGERPRINT in event.metadata:
        fingerprint = event.metadata[METADATA_FINGERPRINT]
        return fingerprint if isinstance(fingerprint, str) else None
    if (
        event.event_type != "ingested"
        or version.status != DocumentStatus.DRAFT
        or any(item.event_type == "processed_and_published" for item in events)
    ):
        return None
    return metadata_fingerprint(version.metadata)


def find_duplicate(
    store: DataPlatformStore,
    candidate: DocumentVersion,
    raw: RawObject,
    latest: DocumentVersion | None,
    *,
    backend: ObjectStore | None = None,
) -> tuple[DocumentVersion, str] | None:
    """Match the latest revision and return its version and initial process job id.

    Caller must hold the allocation transaction and check source/document EDITOR
    and policy parent first. No writes, dispatch, retries or cross-key scans take
    place. A tombstone, changed metadata, missing/ambiguous initial edge or job
    prevents reuse. Storage and authorization errors propagate except a missing
    job, which makes the candidate ineligible.
    Remote originals require a COMMITTED reservation matching the configured
    backend/key, document, digest and input length; no remote HEAD/GET occurs.
    Without a backend, remote references are ineligible. Inline originals remain
    eligible with or without a configured backend.
    """
    if latest is None:
        return None
    return find_reusable_snapshot(
        store,
        candidate,
        latest,
        sha256=raw.sha256,
        size_bytes=len(raw.content),
        content=raw.content,
        backend=backend,
    )


def find_reusable_snapshot(
    store: DataPlatformStore,
    candidate: DocumentVersion,
    latest: DocumentVersion,
    *,
    sha256: str,
    size_bytes: int,
    content: bytes | None = None,
    backend: ObjectStore | None = None,
) -> tuple[DocumentVersion, str] | None:
    """Validate an authorized current revision against bytes or a private checkpoint.

    Call inside the logical document transaction after checking source and
    document permissions. A checkpoint supplies the previously accepted digest
    and length. Inline bytes are verified locally, while a remote original must
    still have the committed reservation on this configured store.
    """
    if latest.status == DocumentStatus.DELETED or (
        latest.tenant_id,
        latest.source_id,
        latest.document_key,
        latest.name,
        latest.content_type,
    ) != (
        candidate.tenant_id,
        candidate.source_id,
        candidate.document_key,
        candidate.name,
        candidate.content_type,
    ):
        return None
    fingerprint = metadata_fingerprint(candidate.metadata)
    if (
        fingerprint is None
        or original_metadata_fingerprint(store, latest) != fingerprint
    ):
        return None
    original = store.get_raw_object(candidate.tenant_id, latest.raw_object_id)
    upload = store.get_original_upload(candidate.tenant_id, original.id)
    if upload is not None:
        if (
            backend is None
            or original.content
            or (
                upload.status,
                upload.raw_object_id,
                upload.source_id,
                upload.document_key,
                upload.store_id,
                upload.object_key,
                upload.sha256,
                upload.size_bytes,
            )
            != (
                OriginalStatus.COMMITTED,
                original.id,
                candidate.source_id,
                candidate.document_key,
                backend.store_id,
                backend.key_for(candidate.tenant_id, original.id),
                sha256,
                size_bytes,
            )
        ):
            return None
    elif content is not None:
        if original.content != content:
            return None
    elif (
        len(original.content) != size_bytes
        or hashlib.sha256(original.content).hexdigest() != sha256
    ):
        return None
    if (original.source_id, original.name, original.content_type, original.sha256) != (
        candidate.source_id,
        candidate.name,
        candidate.content_type,
        sha256,
    ):
        return None
    event = creation_event(
        store.list_lineage(candidate.tenant_id, latest.id), latest.id
    )
    if event is None:
        return None
    try:
        job = store.get_job(candidate.tenant_id, event.job_id)
    except KeyError:
        return None
    if job.operation != "process_document" or job.resource_id != latest.id:
        return None
    return latest, job.id
