"""Remote-original reservation, materialization and repeatable orphan cleanup.

Database reservation precedes any PUT. Catalog records and COMMITTED transition
share one transaction. Remote I/O holds a crash-released document guard, never a
SQL transaction. This is not a distributed transaction: failed/unacknowledged
uploads remain tracked until cleanup, and retired deletion intents are retained
for repeated reconciliation of late writes.
"""

import hashlib
import logging
import math
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import DocumentVersion, RawObject, utc_now
from agentic_rag.data_platform.object_storage import (
    ObjectIntegrityError,
    ObjectStore,
    ObjectStoreError,
)
from agentic_rag.data_platform.original_contracts import OriginalStatus, OriginalUpload
from agentic_rag.data_platform.parsing import ParseLimits
from agentic_rag.data_platform.store import DataPlatformStore

LOGGER = logging.getLogger(__name__)


class OriginalUploadError(ObjectStoreError):
    """Safe failed-intake response carrying only the opaque reservation id."""

    def __init__(self, upload_id: str) -> None:
        super().__init__("Original upload did not complete")
        self.upload_id = upload_id


class OriginalRepository:
    """Keep byte transport separate from catalog transactions and authorization.

    The service supplies authorization callbacks and the atomic catalog commit.
    A missing configured backend never falls back to an empty inline original.
    Committed/deleted document originals are retained; cleanup only targets
    unreferenced reservation identities, not documents selected by an end user.
    """

    def __init__(
        self,
        store: DataPlatformStore,
        backend: ObjectStore | None = None,
        *,
        grace_seconds: float = 3600,
        recheck_seconds: float = 86400,
    ) -> None:
        for duration in (grace_seconds, recheck_seconds):
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError(
                    "Original cleanup intervals must be finite and positive"
                )
        self.store, self.backend = store, backend
        self.grace_seconds, self.recheck_seconds = grace_seconds, recheck_seconds

    def ingest(
        self,
        principal: Principal,
        raw: RawObject,
        version: DocumentVersion,
        *,
        authorize: Callable[[], None],
        commit: Callable,
        find_existing: Callable[[], tuple[DocumentVersion, str] | None] | None = None,
    ) -> tuple[DocumentVersion, str]:
        """Reserve/PUT/commit one upload; only final commit permits a successful intake.

        No configured backend delegates to existing inline intake. For remote
        storage, commit receives an empty-byte RawObject and pending reservation.
        Interruption propagates; durable pending state still supports cleanup.
        SDK errors become OriginalUploadError with an id for manager inspection.

        Optional find_existing runs after authorize under the document guard and
        initial short transaction. A match returns before reservation or PUT,
        without invoking commit. It must only read metadata and return an owned,
        readable latest version and its initial process job id. Inline storage
        ignores this callback: its commit performs matching and creation in one
        transaction. Remote commit must persist the supplied pending reference,
        even if another writer created a matching version during PUT.
        """
        if self.backend is None:
            return commit(raw, None)
        now = utc_now()
        upload = OriginalUpload(
            raw.id,
            raw.tenant_id,
            raw.source_id,
            version.document_key,
            principal.user_id,
            self.backend.store_id,
            self.backend.key_for(raw.tenant_id, raw.id),
            len(raw.content),
            raw.sha256,
            now + timedelta(seconds=self.grace_seconds),
            created_at=now,
            updated_at=now,
        )
        with self.store.document_guard(principal.tenant_id, version.document_key):
            with self.store.document_transaction(
                principal.tenant_id, version.document_key, require_outermost=True
            ):
                authorize()
                if find_existing is not None:
                    existing = find_existing()
                    if existing is not None:
                        return existing
                self.store.save_original_upload(upload)
            try:
                stored = self.backend.put(
                    raw.tenant_id, raw.id, raw.content, raw.content_type
                )
                if (stored.store_id, stored.key, stored.size_bytes, stored.sha256) != (
                    upload.store_id,
                    upload.object_key,
                    upload.size_bytes,
                    upload.sha256,
                ):
                    raise ObjectIntegrityError(
                        "Uploaded original reference does not match reservation"
                    )
                return commit(replace(raw, content=b""), upload)
            except Exception as exc:
                self._record_failure(upload, type(exc).__name__)
                if isinstance(exc, ObjectStoreError):
                    raise OriginalUploadError(raw.id) from None
                raise

    def commit_reference(self, upload: OriginalUpload) -> None:
        """Mark the still-pending reservation committed inside the catalog transaction."""
        current = self.store.get_original_upload(upload.tenant_id, upload.raw_object_id)
        if current is None or current.status != OriginalStatus.PENDING:
            raise ValueError("Original reservation is no longer pending")
        self.store.save_original_upload(
            replace(
                current,
                status=OriginalStatus.COMMITTED,
                last_error=None,
                updated_at=utc_now(),
            )
        )

    def resolve(self, tenant_id: str, raw_object_id: str) -> RawObject:
        """Materialize trusted bounded bytes, verifying location, length and SHA256.

        Legacy inline originals keep their previous read path. A referenced
        remote original requires its configured backend and matching key; no
        fallback or credential/provider details are exposed on failure.
        """
        raw = self.store.get_raw_object(tenant_id, raw_object_id)
        upload = self.store.get_original_upload(tenant_id, raw_object_id)
        if upload is None:
            if hashlib.sha256(raw.content).hexdigest() != raw.sha256:
                raise ObjectIntegrityError("Inline original SHA256 does not match")
            return raw
        if upload.status != OriginalStatus.COMMITTED or (
            upload.sha256 != raw.sha256
            or upload.source_id != raw.source_id
            or raw.content
        ):
            raise ObjectIntegrityError(
                "Original reference is inconsistent with catalog metadata"
            )
        self._require_backend(upload)
        if upload.size_bytes > ParseLimits().max_bytes:
            raise ObjectIntegrityError(
                "Original reference exceeds the processing limit"
            )
        content = self.backend.read(
            tenant_id,
            raw_object_id,
            max_bytes=upload.size_bytes,
            expected_sha256=raw.sha256,
        )
        if len(content) != upload.size_bytes:
            raise ObjectIntegrityError("Original length does not match reservation")
        return replace(raw, content=content)

    def collect(self, *, limit: int = 1, now: datetime | None = None) -> int:
        """Reconcile due orphan reservations for the trusted worker, across tenants.

        Return completed deletion attempts, including already absent objects.
        Every delete checks current references under the document guard. Retired
        records stay durable and receive a future cleanup_at even after success.
        Failures defer safely and stop this batch, limiting network probes.
        """
        if self.backend is None:
            return 0
        now, completed = now or utc_now(), 0
        for candidate in self.store.list_due_original_uploads(now=now, limit=limit):
            with self.store.document_guard(candidate.tenant_id, candidate.document_key):
                current = self.store.get_original_upload(
                    candidate.tenant_id, candidate.raw_object_id
                )
                if (
                    current is None
                    or current.status == OriginalStatus.COMMITTED
                    or current.cleanup_at > now
                ):
                    continue
                if self.store.has_raw_reference(
                    current.tenant_id, current.raw_object_id
                ):
                    self._defer(
                        current, now, "Referenced original retained", self.grace_seconds
                    )
                    continue
                try:
                    self._require_backend(current)
                    with self.store.document_transaction(
                        current.tenant_id, current.document_key
                    ):
                        current = replace(
                            current,
                            status=OriginalStatus.RETIRED,
                            cleanup_attempts=current.cleanup_attempts + 1,
                            updated_at=now,
                        )
                        self.store.save_original_upload(current)
                    self.backend.delete(current.tenant_id, current.raw_object_id)
                    with self.store.document_transaction(
                        current.tenant_id, current.document_key
                    ):
                        self.store.save_original_upload(
                            replace(
                                current,
                                cleaned_at=now,
                                cleanup_at=now
                                + timedelta(seconds=self.recheck_seconds),
                                last_error=None,
                                updated_at=now,
                            )
                        )
                    completed += 1
                except Exception as exc:  # noqa: BLE001 - uncertain cleanup stays durable
                    self._defer(
                        current,
                        now,
                        f"Original cleanup failed ({type(exc).__name__})",
                        60,
                    )
                    LOGGER.warning(
                        "original cleanup deferred",
                        extra={
                            "raw_object_id": current.raw_object_id,
                            "error_type": type(exc).__name__,
                        },
                    )
                    break
        return completed

    def _require_backend(self, upload: OriginalUpload) -> None:
        if (
            self.backend is None
            or self.backend.store_id != upload.store_id
            or self.backend.key_for(upload.tenant_id, upload.raw_object_id)
            != upload.object_key
        ):
            raise ObjectStoreError(
                "Original backend is not configured for this reference"
            )

    def _defer(self, upload, now, error, seconds):
        with self.store.document_transaction(upload.tenant_id, upload.document_key):
            self.store.save_original_upload(
                replace(
                    upload,
                    last_error=error,
                    updated_at=now,
                    cleanup_at=now + timedelta(seconds=seconds),
                )
            )

    def _record_failure(self, upload, error_type):
        try:
            with self.store.document_transaction(upload.tenant_id, upload.document_key):
                current = self.store.get_original_upload(
                    upload.tenant_id, upload.raw_object_id
                )
                if current is not None and current.status == OriginalStatus.PENDING:
                    self.store.save_original_upload(
                        replace(
                            current,
                            last_error=f"Original intake failed ({error_type})",
                            updated_at=utc_now(),
                        )
                    )
        except Exception as exc:  # noqa: BLE001 - reservation already committed before I/O
            LOGGER.warning(
                "original intake failure remains pending",
                extra={
                    "raw_object_id": upload.raw_object_id,
                    "error_type": type(exc).__name__,
                },
            )
