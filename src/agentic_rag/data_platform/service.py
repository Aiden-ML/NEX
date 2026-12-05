"""Application service for the first data middle platform processing loop."""

import hashlib
import logging
from collections.abc import Callable
from dataclasses import replace

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access import ResourceAccessControl
from agentic_rag.data_platform.access_contracts import AccessRole, ResourceKind
from agentic_rag.data_platform.catalog import DataCatalog
from agentic_rag.data_platform.collection_checkpoint import (
    CollectionCheckpoint,
    collection_document_key,
)
from agentic_rag.data_platform.contracts import (
    DataSource,
    DocumentStatus,
    DocumentVersion,
    JobStatus,
    LineageEvent,
    ProcessingJob,
    RawObject,
    SourceKind,
    new_id,
    require_tenant,
    utc_now,
)
from agentic_rag.data_platform.intake_dedup import (
    METADATA_FINGERPRINT,
    find_duplicate,
    find_reusable_snapshot,
    metadata_fingerprint,
    original_metadata_fingerprint,
)
from agentic_rag.data_platform.jobs import JobService
from agentic_rag.data_platform.lifecycle import DocumentLifecycle
from agentic_rag.data_platform.object_storage import ObjectStore
from agentic_rag.data_platform.original_contracts import OriginalUpload
from agentic_rag.data_platform.originals import OriginalRepository
from agentic_rag.data_platform.outbox import OutboxRelay
from agentic_rag.data_platform.outbox_contracts import OutboxBacklog, OutboxMessage
from agentic_rag.data_platform.parsing import DocumentParser, StandardDocumentParser
from agentic_rag.data_platform.processing import (
    IndexPublisher,
    StandardTextCleaner,
    TextChunker,
    TextCleaner,
)
from agentic_rag.data_platform.publication_contracts import IndexPublication
from agentic_rag.data_platform.queue import JobQueue
from agentic_rag.data_platform.store import DataPlatformStore

LOGGER = logging.getLogger(__name__)


class DataPlatformService:
    """Coordinate ingestion, processing, publication and deletion."""

    def __init__(
        self,
        store: DataPlatformStore,
        publisher: IndexPublisher,
        *,
        cleaner: TextCleaner | None = None,
        chunker: TextChunker | None = None,
        queue: JobQueue | None = None,
        parser: DocumentParser | None = None,
        lease_seconds: float = 120,
        original_store: ObjectStore | None = None,
        original_grace_seconds: float = 3600,
        original_recheck_seconds: float = 86400,
        is_grant_recipient: Callable[[Principal], bool] | None = None,
    ) -> None:
        self._store = store
        self.access = ResourceAccessControl(
            store, is_grant_recipient=is_grant_recipient
        )
        self.catalog = DataCatalog(store)
        self._publisher = publisher
        self._cleaner = cleaner or StandardTextCleaner()
        self._chunker = chunker or TextChunker()
        self._jobs = JobService(store)
        self._queue = queue
        self._outbox = OutboxRelay(store, queue) if queue is not None else None
        self._parser = parser or StandardDocumentParser()
        self._validate_input = getattr(
            self._parser, "validate_input", StandardDocumentParser().validate_input
        )
        self.originals = OriginalRepository(
            store,
            original_store,
            grace_seconds=original_grace_seconds,
            recheck_seconds=original_recheck_seconds,
        )
        self._lifecycle = DocumentLifecycle(
            store,
            publisher,
            self._jobs,
            self._parser,
            self._cleaner,
            self._chunker,
            lease_seconds=lease_seconds,
            outbox=self._outbox,
            access=self.access,
            originals=self.originals,
        )

    def preview_cleaning(self, text: str, *, principal: Principal | None = None):
        """Run the actual worker cleaner on bounded text without publishing or saving it."""
        if not isinstance(text, str) or not 1 <= len(text) <= 20000:
            raise ValueError("Cleaning preview requires 1..20000 characters")
        scope = getattr(type(self._cleaner), "for_principal", None)
        cleaner = (
            scope(self._cleaner, principal) if scope and principal else self._cleaner
        )
        return cleaner.clean(text)

    def register_source(
        self,
        principal: Principal,
        *,
        name: str,
        kind: SourceKind,
        endpoint: str | None = None,
        metadata: dict[str, object] | None = None,
    ) -> DataSource:
        """Register a tenant-owned source; business databases are read-only."""

        source = DataSource(
            id=new_id("source"),
            tenant_id=principal.tenant_id,
            name=name,
            kind=kind,
            endpoint=endpoint,
            read_only=True,
            metadata=metadata or {},
        )
        with self._store.document_transaction(principal.tenant_id, source.id):
            self._store.save_source(source)
            self.access.create(principal, source)
        return source

    def list_sources(self, principal: Principal) -> list[DataSource]:
        """Return visible sources without exposing configuration to enterprise-only readers."""
        return [source for source, _ in self.list_sources_with_roles(principal)]

    def list_sources_with_roles(
        self, principal: Principal
    ) -> list[tuple[DataSource, AccessRole]]:
        """List visible sources, hiding configuration from enterprise-only readers."""
        sources = []
        for source in self._store.list_sources(principal.tenant_id):
            role = self.access.role(principal, source)
            if role is None:
                continue
            if (
                role == AccessRole.READER
                and self._store.get_resource_grant(
                    principal.tenant_id,
                    ResourceKind.SOURCE,
                    source.id,
                    principal.user_id,
                )
                is None
            ):
                source = replace(source, endpoint=None, metadata={})
            sources.append((source, role))
        return sources

    def get_source(self, principal: Principal, source_id: str) -> DataSource:
        """Read a source using the same tenant boundary as ingestion."""
        source = self._store.get_source(principal.tenant_id, source_id)
        self.access.require(principal, source, AccessRole.READER)
        return source

    def get_version(self, principal: Principal, version_id: str) -> DocumentVersion:
        """Read version metadata; HTTP callers receive no document body."""
        return self.get_version_with_role(principal, version_id)[0]

    def get_version_with_role(
        self, principal: Principal, version_id: str
    ) -> tuple[DocumentVersion, AccessRole]:
        """Read a version together with the effective access granted to the caller."""
        version = self._store.get_version(principal.tenant_id, version_id)
        return version, self.access.require(principal, version, AccessRole.READER)

    def get_chat_reference(
        self, principal: Principal, version_id: str
    ) -> DocumentVersion:
        """Resolve a chat reference to its currently published, authorized version."""

        page = self.catalog.versions(principal, version_id, limit=1)
        if not page.items or page.items[0].id != version_id:
            raise KeyError(version_id)
        version = self.get_version(principal, version_id)
        if version.status != DocumentStatus.PUBLISHED:
            raise KeyError(version_id)
        return version

    def get_job(self, principal: Principal, job_id: str) -> ProcessingJob:
        """Read durable processing status without changing retry state."""
        job = self._store.get_job(principal.tenant_id, job_id)
        self.get_version(principal, job.resource_id)
        return job

    def published_chunks(self, principal: Principal, version_id: str):
        """Read current published chunks under the same ACL as a chat reference.

        Ranking clients must recheck the reference before returning excerpts;
        a newer revision or revoked grant makes an earlier ranking obsolete.
        """
        self.get_chat_reference(principal, version_id)
        chunks = self._store.list_chunks(principal.tenant_id, version_id)
        self.get_chat_reference(principal, version_id)
        return chunks

    def get_delivery(self, principal: Principal, job_id: str) -> OutboxMessage | None:
        """Inspect the latest recorded delivery with reader access to the job's document.

        Return None for manual work. Lease recovery can reuse an older queue
        delivery; its job_attempt identifies the intent's original attempt.
        This read never dispatches or returns execution tokens.
        """
        self.get_job(principal, job_id)
        return self._store.get_job_delivery(principal.tenant_id, job_id)

    def get_source_delivery_backlog(
        self, principal: Principal, source_id: str
    ) -> OutboxBacklog:
        """Read a source's pending delivery totals for an authorized manager."""
        source = self._store.get_source(principal.tenant_id, source_id)
        self.access.require(principal, source, AccessRole.MANAGER)
        return self._store.get_source_outbox_backlog(
            principal, source.id, now=utc_now()
        )

    def find_collection_checkpoint(
        self,
        principal: Principal,
        source_id: str,
        *,
        binding_fingerprint: str,
        name: str,
        content_type: str,
        metadata: dict[str, object],
        expected: CollectionCheckpoint | None = None,
    ) -> tuple[CollectionCheckpoint, tuple[DocumentVersion, str]] | None:
        """Recheck private HTTP state and ACL in the collection transaction.

        A superseded checkpoint, changed binding or unavailable local intake
        identity calls for a full fetch. Original bytes are never fetched from
        the remote object store for this check. An HTTP result may only reuse
        the still-current state that supplied its request validator.
        """
        tenant_id = principal.tenant_id
        with self._store.document_transaction(
            tenant_id, collection_document_key(source_id)
        ):
            source = self._store.get_source(tenant_id, source_id)
            self.access.require(principal, source, AccessRole.EDITOR)
            checkpoint = self._store.get_collection_checkpoint(tenant_id, source_id)
            if (
                checkpoint is None
                or checkpoint.etag is None
                or checkpoint.binding_fingerprint != binding_fingerprint
                or (expected is not None and checkpoint != expected)
            ):
                return None
            version = self._store.get_version(tenant_id, checkpoint.version_id)
            self.access.require(principal, version, AccessRole.EDITOR)
            candidate = replace(
                version, name=name, content_type=content_type, metadata=metadata
            )
            try:
                reusable = find_reusable_snapshot(
                    self._store,
                    candidate,
                    version,
                    sha256=checkpoint.sha256,
                    size_bytes=checkpoint.size_bytes,
                    backend=self.originals.backend,
                )
            except KeyError:
                return None
            return (checkpoint, reusable) if reusable is not None else None

    def save_collection_checkpoint(self, checkpoint: CollectionCheckpoint) -> None:
        """Record HTTP state after intake commits, if its version remains current."""
        with self._store.document_transaction(
            checkpoint.tenant_id,
            collection_document_key(checkpoint.source_id),
            require_outermost=True,
        ):
            self._store.save_collection_checkpoint(checkpoint)

    def get_lineage(self, principal: Principal, version_id: str) -> list[LineageEvent]:
        """Read the processing trail with reader access to the document version."""
        self.get_version(principal, version_id)
        return self._store.list_lineage(principal.tenant_id, version_id)

    def get_publication_status(
        self, principal: Principal, version_id: str
    ) -> IndexPublication | None:
        """Read the active publisher's receipt after verifying document access."""
        self.get_version(principal, version_id)
        store_id = getattr(self._publisher, "store_id", None)
        if store_id is None:
            return None
        return self._store.get_publication(principal.tenant_id, version_id, store_id)

    def ingest_text(
        self,
        principal: Principal,
        *,
        source_id: str,
        document_key: str,
        name: str,
        text: str,
        content_type: str = "text/plain",
        metadata: dict[str, object] | None = None,
        deduplicate: bool = False,
    ) -> tuple[DocumentVersion, str]:
        """Save UTF-8 raw text and return (version, initial process job id).

        deduplicate opts into the exact latest-intake reuse documented by
        ingest_file, including its ACL, metadata and original-reference checks.
        The default always creates a new revision and queued processing job.
        """

        source = self._store.get_source(principal.tenant_id, source_id)
        require_tenant(principal, source.tenant_id)
        self.access.require(principal, source, AccessRole.EDITOR)
        if not text.strip():
            raise ValueError("document text must not be empty")
        return self.ingest_file(
            principal,
            source_id=source_id,
            document_key=document_key,
            name=name,
            content=text.encode("utf-8"),
            content_type=content_type,
            metadata=metadata,
            deduplicate=deduplicate,
        )

    def ingest_file(
        self,
        principal: Principal,
        *,
        source_id: str,
        document_key: str,
        name: str,
        content: bytes,
        content_type: str,
        metadata: dict[str, object] | None = None,
        deduplicate: bool = False,
    ) -> tuple[DocumentVersion, str]:
        """Persist bounded original bytes and queue parsing, cleaning and indexing.

        Source ownership is checked before storage. Does not parse at intake;
        corrupt, scanned or encrypted PDFs remain as failed processing jobs.
        File names are metadata only, never filesystem paths. Type/size/name
        failures raise ValueError without creating a raw object or job.
        Intake owns the outermost transaction; nesting raises ValueError before
        persistence or queue dispatch, so no message can precede final commit.

        deduplicate=False preserves new-revision behavior. True reuses only the
        latest nondeleted revision with identical source/key/name/normalized MIME,
        original SHA256 and intake JSON metadata, after source and document EDITOR
        checks. Returns (version, original process job id) in its current state,
        without retry, raw/job/lineage writes or dispatch. Deleted latest revisions
        always create a new version; older matching revisions are never returned.
        Remote matching runs in the guarded reservation transaction, before PUT,
        and requires a COMMITTED reference matching the configured backend/key,
        SHA256 and size. No original is downloaded to match. On a miss, the usual
        reserve/PUT/commit sequence persists its new reference even if an inline
        or rebuild writer adds a matching version during PUT; no pending upload
        is discarded by a second match. Inline matching stays in its commit.
        """

        source = self._store.get_source(principal.tenant_id, source_id)
        require_tenant(principal, source.tenant_id)
        self.access.require(principal, source, AccessRole.EDITOR)
        if (
            not name.strip()
            or len(name) > 500
            or not document_key.strip()
            or len(document_key) > 500
        ):
            raise ValueError("File name and document key must be nonempty and bounded")
        content_type = self._validate_input(bytes(content), content_type)
        raw_content = bytes(content)
        raw_object = RawObject(
            id=new_id("raw"),
            tenant_id=principal.tenant_id,
            source_id=source.id,
            name=name,
            content_type=content_type,
            content=raw_content,
            sha256=hashlib.sha256(raw_content).hexdigest(),
        )
        version = DocumentVersion(
            id=new_id("docver"),
            tenant_id=principal.tenant_id,
            source_id=source.id,
            raw_object_id=raw_object.id,
            document_key=document_key,
            version=0,
            name=name,
            content_type=content_type,
            metadata=metadata or {},
        )
        return self.originals.ingest(
            principal,
            raw_object,
            version,
            authorize=lambda: self._check_intake(
                principal, version, require_source_edit=True
            ),
            find_existing=(
                lambda: find_duplicate(
                    self._store,
                    version,
                    raw_object,
                    self._store.get_intake_head(
                        principal.tenant_id, document_key, source_id
                    )[0],
                    backend=self.originals.backend,
                )
            )
            if deduplicate
            else None,
            commit=lambda raw, upload: self._save_intake(
                principal,
                version,
                raw=raw,
                event_type="ingested",
                input_ids=(source.id,),
                upload=upload,
                deduplicate=deduplicate,
            ),
        )

    def _check_intake(
        self,
        principal: Principal,
        version: DocumentVersion,
        *,
        require_source_edit: bool,
    ) -> DocumentVersion | None:
        """Recheck current permissions and source identity before reserve/commit."""
        source = self._store.get_source(principal.tenant_id, version.source_id)
        if require_source_edit:
            self.access.require(principal, source, AccessRole.EDITOR)
        latest, has_other_source = self._store.get_intake_head(
            principal.tenant_id, version.document_key, version.source_id
        )
        if latest is not None:
            self.access.require(principal, latest, AccessRole.EDITOR)
            if has_other_source:
                raise ValueError("Document key belongs to a different source")
        return latest

    def _save_intake(
        self,
        principal: Principal,
        version: DocumentVersion,
        *,
        raw: RawObject | None,
        event_type: str,
        input_ids: tuple[str, ...],
        upload: OriginalUpload | None = None,
        deduplicate: bool = False,
    ) -> tuple[DocumentVersion, str]:
        """Allocate max revision + 1 and persist one atomic intake/rebuild unit.

        Raw metadata/inline bytes, revision, job, lineage and queue intent commit
        together. Remote bytes precede this transaction; their COMMITTED ledger
        transition shares it, so failed metadata writes leave a pending upload.
        Queue I/O occurs after commit. Transport failure leaves the job QUEUED
        and the intent pending for automatic replay, without rejecting intake.
        """
        with self._store.document_transaction(
            principal.tenant_id, version.document_key, require_outermost=True
        ):
            latest = self._check_intake(
                principal, version, require_source_edit=raw is not None
            )
            if latest is None:
                self.access.create(principal, version)
            policy = self._store.get_resource_policy(
                principal.tenant_id, ResourceKind.DOCUMENT, version.document_key
            )
            if policy is None or policy.parent_source_id != version.source_id:
                raise PermissionError(
                    "Document permissions are not provisioned for this source"
                )
            # Remote misses must commit their pending upload, never return a
            # duplicate after PUT and strand the reservation as an orphan.
            if deduplicate and raw is not None and upload is None:
                duplicate = find_duplicate(self._store, version, raw, latest)
                if duplicate is not None:
                    return duplicate
            fingerprint = metadata_fingerprint(version.metadata)
            if raw is None:
                original = self._store.get_version(principal.tenant_id, input_ids[0])
                fingerprint = original_metadata_fingerprint(self._store, original)
            lineage_metadata = (
                {METADATA_FINGERPRINT: fingerprint} if fingerprint is not None else {}
            )
            if upload is not None:
                lineage_metadata["original"] = {
                    "store_id": upload.store_id,
                    "size_bytes": upload.size_bytes,
                    "sha256": upload.sha256,
                }
            version = replace(
                version, version=(latest.version + 1 if latest is not None else 1)
            )
            if raw is not None:
                self._store.save_raw_object(raw)
            self._store.save_version(version)
            job = self._jobs.create(principal.tenant_id, "process_document", version.id)
            intent = self._outbox.record(job) if self._outbox else None
            self._store.save_lineage(
                LineageEvent(
                    id=new_id("lineage"),
                    tenant_id=principal.tenant_id,
                    job_id=job.id,
                    event_type=event_type,
                    input_ids=input_ids,
                    output_ids=(raw.id, version.id)
                    if raw is not None
                    else (version.id,),
                    metadata=lineage_metadata,
                )
            )
            if upload is not None:
                self.originals.commit_reference(upload)
        if intent is not None:
            self._dispatch(intent)
        return version, job.id

    def process_document(
        self, principal: Principal, version_id: str, job_id: str
    ) -> DocumentVersion:
        """Run fenced processing; terminal duplicates are safe no-ops.

        JobBusy/LeaseLost mean the caller must retain its pending delivery.
        Processing failures persist a sanitized FAILED state for bounded retry.
        """
        return self._lifecycle.process(principal, version_id, job_id)

    def rebuild_document(
        self, principal: Principal, version_id: str
    ) -> tuple[DocumentVersion, str]:
        """Atomically allocate a new revision from immutable raw data.

        Queue dispatch occurs after commit. Like ingestion, this call must own
        the outer transaction and raises ValueError if nested inside one.
        """

        previous_version = self._store.get_version(principal.tenant_id, version_id)
        self.access.require(principal, previous_version, AccessRole.EDITOR)
        rebuilt = replace(
            previous_version,
            id=new_id("docver"),
            version=0,
            cleaned_text="",
            cleaning_report={},
            status=DocumentStatus.DRAFT,
            published_at=None,
            created_at=utc_now(),
        )
        return self._save_intake(
            principal,
            rebuilt,
            raw=None,
            event_type="rebuild_requested",
            input_ids=(previous_version.id, previous_version.raw_object_id),
        )

    def retry_job(self, principal: Principal, job_id: str) -> ProcessingJob:
        """Atomically queue a failed attempt and its durable delivery intent.

        Transport errors leave intent pending for replay. A successful return
        permits the worker to ACK the prior attempt even while Redis is down.
        Without a configured queue, this only persists a manual queued retry.
        """

        job = self._store.get_job(principal.tenant_id, job_id)
        version = self._store.get_version(principal.tenant_id, job.resource_id)
        with (
            self._store.document_guard(principal.tenant_id, version.document_key),
            self._store.document_transaction(principal.tenant_id, version.document_key),
        ):
            self.access.require(principal, version, AccessRole.EDITOR)
            job = self._store.get_job(principal.tenant_id, job_id)
            current = self._store.get_version(principal.tenant_id, version.id)
            if (
                current.status == DocumentStatus.DELETED
                and job.operation == "process_document"
            ):
                self._jobs.cancel_deleted(principal.tenant_id, job_id)
                return self._store.get_job(principal.tenant_id, job_id)
            retried = self._jobs.retry(principal.tenant_id, job_id)
            intent = self._outbox.record(retried) if self._outbox else None
        if intent is not None:
            self._dispatch(intent)
        return retried

    def recover_delivery(self, principal: Principal, job_id: str) -> OutboxMessage:
        """Recover a queued historical processing job without changing its attempt.

        Editors may create a missing intent for a draft. Existing intents retain
        their current state and transport backoff. The worker delivers the
        intent after commit. A configured queue and an outermost transaction
        are required.
        """
        tenant_id = principal.tenant_id
        job = self._store.get_job(tenant_id, job_id)
        version = self._store.get_version(tenant_id, job.resource_id)
        with (
            self._store.document_guard(tenant_id, version.document_key),
            self._store.document_transaction(
                tenant_id, version.document_key, require_outermost=True
            ),
        ):
            version = self._store.get_version(tenant_id, version.id)
            self.access.require(principal, version, AccessRole.EDITOR)
            job = self._store.get_job(tenant_id, job_id)
            if self._outbox is None:
                raise ValueError("Queue delivery is not configured")
            if (
                job.status != JobStatus.QUEUED
                or job.operation != "process_document"
                or version.status != DocumentStatus.DRAFT
            ):
                raise ValueError(
                    "Delivery recovery requires a queued draft processing job"
                )
            existing = self._store.get_job_delivery(tenant_id, job_id)
            if existing is not None and existing.job_attempt == job.attempt:
                return existing
            intent = self._outbox.record(job)
            self._store.save_lineage(
                LineageEvent(
                    id=new_id("lineage"),
                    tenant_id=tenant_id,
                    job_id=job_id,
                    event_type="delivery_recovery_requested",
                    input_ids=(version.id,),
                    output_ids=(intent.id,),
                    metadata={
                        "actor_user_id": principal.user_id,
                        "job_attempt": job.attempt,
                    },
                )
            )
        return intent

    def _dispatch(self, intent: OutboxMessage) -> None:
        """Attempt delivery after commit, retaining durable intent on uncertainty."""
        try:
            self._outbox.dispatch(intent.tenant_id, intent.id)
        except Exception as exc:  # noqa: BLE001 - committed intake keeps replayable intent
            # Intake already committed. A failed delivery marker must not turn
            # an accepted upload into a misleading HTTP error or lose intent.
            LOGGER.error(
                "outbox dispatch remains pending",
                extra={"job_id": intent.job_id, "error_type": type(exc).__name__},
            )

    def dispatch_pending(self, *, limit: int = 32) -> int:
        """Replay a bounded cross-tenant queue batch for the trusted worker only.

        This internal operation is deliberately absent from tenant HTTP APIs.
        No configured queue returns zero; listing/storage failures propagate.
        """
        return self._outbox.flush(limit=limit) if self._outbox else 0

    def collect_orphan_originals(self, *, limit: int = 1) -> int:
        """Reconcile a bounded due batch for trusted workers, never tenant HTTP callers."""
        return self.originals.collect(limit=limit)

    def get_original_upload(
        self, principal: Principal, raw_object_id: str
    ) -> OriginalUpload:
        """Inspect reservation state only for a manager of its owning source."""
        upload = self._store.get_original_upload(principal.tenant_id, raw_object_id)
        if upload is None:
            raise KeyError("Original upload was not found")
        source = self._store.get_source(principal.tenant_id, upload.source_id)
        self.access.require(principal, source, AccessRole.MANAGER)
        return upload

    def delete_version(
        self, principal: Principal, version_id: str, job_id: str | None = None
    ) -> None:
        """Tombstone and remove one index slice; originals remain retained."""
        self._lifecycle.delete(principal, version_id, job_id)
