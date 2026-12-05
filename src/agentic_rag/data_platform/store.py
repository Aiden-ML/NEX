"""Storage boundary for the data middle platform.

The in-memory implementation makes the first processing loop executable and
testable. Production storage can implement the same methods with a database,
blob store and queue without changing the processing services.
"""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from threading import RLock
from typing import Protocol

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import (
    AccessAuditEvent,
    AccessRole,
    ResourceGrant,
    ResourceKind,
    ResourcePolicy,
)
from agentic_rag.data_platform.catalog_contracts import CatalogEntry, CatalogQuery
from agentic_rag.data_platform.catalog_memory import MemoryCatalogMixin
from agentic_rag.data_platform.collection_checkpoint import (
    CollectionCheckpoint,
    collection_document_key,
)
from agentic_rag.data_platform.contracts import (
    Chunk,
    DataSource,
    DocumentStatus,
    DocumentVersion,
    ExecutionLease,
    JobStatus,
    LineageEvent,
    ProcessingJob,
    RawObject,
    require_tenant,
)
from agentic_rag.data_platform.original_contracts import OriginalUpload
from agentic_rag.data_platform.original_storage import MemoryOriginalsMixin
from agentic_rag.data_platform.outbox_contracts import (
    DispatchStatus,
    OutboxBacklog,
    OutboxMessage,
)
from agentic_rag.data_platform.publication_contracts import IndexPublication
from agentic_rag.data_platform.publication_storage import MemoryPublicationMixin


class DataPlatformStore(Protocol):
    """Persistence contract used by data platform services."""

    def save_publication(self, publication: IndexPublication) -> None:
        """Persist an owned version intent or one-way transition, without HTTP.

        Version/source/key and provisioned document owner must match. Immutable
        target, payload and chunk order cannot change; native ids bind once.
        Invalid writes raise ValueError, missing versions KeyError, owner or
        tenant mismatch PermissionError. Writes join the intake transaction.
        """
        ...

    def get_publication(
        self, tenant_id: str, version_id: str, store_id: str
    ) -> IndexPublication | None:
        """Return only this tenant's version/target intent, otherwise None."""
        ...

    def get_record_publication(
        self, tenant_id: str, record_id: str, store_id: str
    ) -> IndexPublication | None:
        """Resolve a native record inside its tenant and target, otherwise None."""
        ...

    def save_resource_policy(self, policy: ResourcePolicy) -> None:
        """Create explicit ownership or update only inherit_from_source.

        Identity is (tenant_id, kind, resource_id). Owner, parent and created_at
        are immutable. Sources cannot inherit or have parents; documents require
        a parent. Invalid input/updates raise ValueError. Resource existence and
        authorization belong to the caller; reads never create policies.
        """
        ...

    def get_resource_policy(
        self, tenant_id: str, kind: ResourceKind, resource_id: str
    ) -> ResourcePolicy | None:
        """Return only the exact tenant/kind/id policy, or None, without mutation."""
        ...

    def save_resource_grant(self, grant: ResourceGrant) -> None:
        """Upsert a user's explicit role under an existing tenant policy.

        Missing policy raises KeyError; granting the owner raises PermissionError.
        Invalid roles or blank/overlong user IDs (maximum 256) raise ValueError.
        Writes share the caller's transaction and roll back with intake records.
        """
        ...

    def list_resource_grants(
        self, tenant_id: str, kind: ResourceKind, resource_id: str
    ) -> list[ResourceGrant]:
        """Return only this identity's grants ordered by user_id, or []."""
        ...

    def has_enterprise_source_access(
        self, tenant_id: str, source_id: str, user_id: str
    ) -> bool: ...

    def get_resource_grant(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, user_id: str
    ) -> ResourceGrant | None:
        """Read one scoped grant for authorization without enumerating members."""
        ...

    def delete_resource_grant(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, user_id: str
    ) -> None:
        """Delete a grant, with missing grants/policies a no-op.

        The policy owner always raises PermissionError, even without a grant.
        Invalid user IDs raise ValueError. Never infer ownership from a caller.
        """
        ...

    def save_access_event(self, event: AccessAuditEvent) -> None:
        """Append an audit event in the permission change's transaction.

        Missing tenant policy raises KeyError, duplicate event IDs and invalid
        input raise ValueError. Existing events are never replaced, even by an
        identical retry. Authorization and action semantics belong to the caller.
        """
        ...

    def list_access_events(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, *, limit: int = 100
    ) -> list[AccessAuditEvent]:
        """Read this identity's events by created_at/id descending, without writes.

        limit must be an integer in 1..1000, otherwise ValueError. Missing or
        foreign policies return []; no first-access provisioning takes place.
        """
        ...

    def document_guard(
        self, tenant_id: str, document_key: str
    ) -> AbstractContextManager[None]:
        """Serialize document operations including external I/O without a SQL txn.

        Enter before claim/publish/delete, outside any existing transaction
        (otherwise ValueError). Short document_transaction units may commit
        independently inside the guard. Exceptions release the guard.
        """
        ...

    def document_transaction(
        self, tenant_id: str, document_key: str, *, require_outermost: bool = False
    ) -> AbstractContextManager[None]:
        """Serialize version allocation and commit its related records atomically.

        All writers allocating a revision must use this boundary. Exceptions,
        including process cancellation, roll back the database writes. Network
        dispatch and parsing must occur outside this short transaction.
        When require_outermost is true, nested entry raises ValueError before
        yielding or changing stored records; ordinary nested units remain valid.
        """
        ...

    def save_source(self, source: DataSource) -> None: ...

    def get_source(self, tenant_id: str, source_id: str) -> DataSource: ...

    def list_sources(self, tenant_id: str) -> list[DataSource]: ...

    def save_raw_object(self, raw_object: RawObject) -> None: ...

    def get_raw_object(self, tenant_id: str, raw_object_id: str) -> RawObject: ...

    def save_original_upload(self, upload: OriginalUpload) -> None:
        """Save a sourced reservation with immutable identity and one-way state.

        Missing sources raise KeyError, foreign sources/IDs PermissionError,
        invalid bounded input/identity/state ValueError. COMMITTED requires owned
        matching raw metadata with content=b'' and a matching document version.
        First retirement rejects any global raw/version reference; retired
        updates remain valid after late references. Shares the intake transaction.
        """
        ...

    def get_original_upload(
        self, tenant_id: str, raw_object_id: str
    ) -> OriginalUpload | None:
        """Return only an owned reservation; missing/foreign IDs return None."""
        ...

    def list_due_original_uploads(
        self, *, now: datetime, limit: int = 1
    ) -> list[OriginalUpload]:
        """Scan global PENDING/RETIRED rows with cleanup_at <= aware now.

        Ordered by cleanup_at/raw_object_id, including cleaned tombstones.
        limit must be an integer in 1..1000. Invalid input raises ValueError.
        Trusted cleanup callers must check references again before deleting.
        """
        ...

    def has_raw_reference(self, tenant_id: str, raw_id: str) -> bool:
        """Protect any global raw/version reference regardless of tenant/status.

        Query errors propagate; a foreign global-ID collision also returns True.
        """
        ...

    def save_version(self, version: DocumentVersion) -> None: ...

    def get_catalog_entry(
        self, principal: Principal, version_id: str
    ) -> CatalogEntry | None:
        """Read a body-free anchor; absent/foreign/hidden IDs return None."""
        ...

    def get_version(self, tenant_id: str, version_id: str) -> DocumentVersion: ...

    def list_versions(
        self, tenant_id: str, document_key: str
    ) -> list[DocumentVersion]: ...

    def get_intake_head(
        self, tenant_id: str, document_key: str, source_id: str
    ) -> tuple[DocumentVersion | None, bool]:
        """Read the latest revision and flag any revision owned by another source."""
        ...

    def list_document_catalog(
        self, principal: Principal, query: CatalogQuery
    ) -> list[CatalogEntry]:
        """Return limit+1 body-free latest revisions after effective ACL filtering.

        Used by the catalog service, not unrestricted storage inspection. Ordering
        is binary document_key ascending. Hidden resources never affect a page.
        """
        ...

    def list_version_catalog(
        self,
        principal: Principal,
        document_key: str,
        *,
        before_version: int | None = None,
        limit: int = 50,
    ) -> list[CatalogEntry]:
        """Return limit+1 authorized revisions descending, including tombstones."""
        ...

    def save_chunk(self, chunk: Chunk) -> None: ...

    def list_chunks(self, tenant_id: str, version_id: str) -> list[Chunk]: ...

    def replace_chunks(
        self, tenant_id: str, version_id: str, chunks: list[Chunk]
    ) -> None:
        """Atomically replace a version's chunks, including replacement by [].

        The version must exist and belong to tenant_id. Reject mismatched
        chunks or IDs owned by another version with ValueError before commit.
        """
        ...

    def get_lease(self, tenant_id: str, job_id: str) -> ExecutionLease | None:
        """Return this tenant's lease, or None when no matching lease exists."""
        ...

    def save_lease(self, lease: ExecutionLease) -> None:
        """Upsert a lease for an existing job owned by this tenant.

        Missing job raises KeyError; foreign job raises PermissionError.
        Caller holds the document guard across lease decisions and external I/O.
        Persistence uses a short transaction, nested safely when already in one.
        """
        ...

    def delete_lease(self, tenant_id: str, job_id: str) -> None:
        """Delete only this tenant's lease; missing leases are a no-op."""
        ...

    def save_job(self, job: ProcessingJob) -> None: ...

    def get_job(self, tenant_id: str, job_id: str) -> ProcessingJob: ...

    def save_outbox(self, message: OutboxMessage) -> None:
        """Save an owned job's dispatch intent within the intake transaction.

        Missing jobs raise KeyError; foreign jobs or IDs raise PermissionError.
        Job resource/operation must match version_id/operation. Identity fields
        (tenant, version, job, operation, job_attempt, created_at) cannot change;
        only transport state may update. Attempts must be nonnegative and each
        job_id/job_attempt pair unique. Invalid records raise ValueError (SQL
        constraints may also reject concurrent conflicts). Nested saves share
        the outer transaction and roll back with all other intake records.
        Old job_attempt values remain writable after the job advances attempts.
        """
        ...

    def get_outbox(self, tenant_id: str, message_id: str) -> OutboxMessage:
        """Read one intent; raise KeyError if missing, PermissionError if foreign."""
        ...

    def get_job_delivery(self, tenant_id: str, job_id: str) -> OutboxMessage | None:
        """Return the job's latest recorded delivery, or None for manual work.

        Verify job ownership before querying. Lease recovery can increment its
        execution attempt without a new queue message; return the last intent
        rather than incorrectly classifying that recovered job as manual.
        """
        ...

    def list_pending_outbox(
        self, *, now: datetime, limit: int = 32
    ) -> list[OutboxMessage]:
        """Scan globally for the trusted internal relay, never an HTTP caller.

        Return only PENDING messages with available_at <= now, ordered by
        available_at, created_at, id. limit must be an integer in 1..1000,
        otherwise ValueError. This reads delivery candidates without claiming
        them or changing state; the relay handles duplicate delivery.
        """
        ...

    def get_source_outbox_backlog(
        self, principal: Principal, source_id: str, *, now: datetime
    ) -> OutboxBacklog:
        """Aggregate active pending intents for visible versions in one source.

        The caller must authorize source access. The store filters by current
        document visibility and job attempt without returning messages or bodies.
        """
        ...

    def get_collection_checkpoint(
        self, tenant_id: str, source_id: str
    ) -> CollectionCheckpoint | None:
        """Read private state only while its collected version remains current."""
        ...

    def save_collection_checkpoint(self, checkpoint: CollectionCheckpoint) -> None:
        """Attach private state to the current version in its document transaction."""
        ...

    def save_lineage(self, event: LineageEvent) -> None: ...

    def list_lineage(self, tenant_id: str, resource_id: str) -> list[LineageEvent]: ...


class InMemoryDataPlatformStore(
    MemoryCatalogMixin, MemoryOriginalsMixin, MemoryPublicationMixin
):
    """Tenant-scoped reference store for local development and tests."""

    def __init__(self) -> None:
        self.sources: dict[str, DataSource] = {}
        self.raw_objects: dict[str, RawObject] = {}
        self.original_uploads: dict[str, OriginalUpload] = {}
        self.collection_checkpoints: dict[tuple[str, str], CollectionCheckpoint] = {}
        self.publications: dict[tuple[str, str], IndexPublication] = {}
        self.versions: dict[str, DocumentVersion] = {}
        self.chunks: dict[str, Chunk] = {}
        self.jobs: dict[str, ProcessingJob] = {}
        self.leases: dict[str, ExecutionLease] = {}
        self.outbox: dict[str, OutboxMessage] = {}
        self.lineage: dict[str, LineageEvent] = {}
        self.resource_policies: dict[tuple[str, ResourceKind, str], ResourcePolicy] = {}
        self.resource_grants: dict[
            tuple[str, ResourceKind, str, str], ResourceGrant
        ] = {}
        self.access_events: dict[str, AccessAuditEvent] = {}
        self._lock = RLock()
        self._transaction_depth = 0

    @contextmanager
    def document_guard(self, tenant_id: str, document_key: str) -> Iterator[None]:
        """Hold the shared reentrant lock without opening a rollback unit."""
        with self._lock:
            if self._transaction_depth:
                raise ValueError("Document guard must enter outside a transaction")
            yield

    @contextmanager
    def document_transaction(
        self, tenant_id: str, document_key: str, *, require_outermost: bool = False
    ) -> Iterator[None]:
        """Isolate store calls and roll back dictionary changes on any exception.

        Nested units restore only their own snapshot. require_outermost rejects
        nested entry with ValueError before any writes, allowing callers to keep
        dispatch outside the final commit. The shared lock protects depth across
        threads and is reentrant for store calls made by the transaction owner.
        """
        with self._lock:
            if require_outermost and self._transaction_depth:
                raise ValueError("Intake must own the outermost transaction")
            tables = (
                self.sources,
                self.raw_objects,
                self.original_uploads,
                self.collection_checkpoints,
                self.publications,
                self.versions,
                self.chunks,
                self.jobs,
                self.leases,
                self.outbox,
                self.lineage,
                self.resource_policies,
                self.resource_grants,
                self.access_events,
            )
            snapshots = [dict(table) for table in tables]
            self._transaction_depth += 1
            try:
                yield
            except BaseException:
                for table, snapshot in zip(tables, snapshots, strict=True):
                    table.clear()
                    table.update(snapshot)
                raise
            finally:
                self._transaction_depth -= 1

    def save_resource_policy(self, policy: ResourcePolicy) -> None:
        """Validate explicit ownership and preserve immutable policy fields."""
        with self._lock:
            key = (policy.tenant_id, policy.kind, policy.resource_id)
            _validate_resource_policy(policy, self.resource_policies.get(key))
            self.resource_policies[key] = policy

    def get_resource_policy(
        self, tenant_id: str, kind: ResourceKind, resource_id: str
    ) -> ResourcePolicy | None:
        """Read only the requested composite identity under the shared lock."""
        with self._lock:
            return self.resource_policies.get((tenant_id, kind, resource_id))

    def save_resource_grant(self, grant: ResourceGrant) -> None:
        """Upsert a valid non-owner grant without changing ownership."""
        with self._lock:
            policy = self.get_resource_policy(
                grant.tenant_id, grant.kind, grant.resource_id
            )
            _validate_resource_grant(grant, policy)
            self.resource_grants[
                (grant.tenant_id, grant.kind, grant.resource_id, grant.user_id)
            ] = grant

    def list_resource_grants(
        self, tenant_id: str, kind: ResourceKind, resource_id: str
    ) -> list[ResourceGrant]:
        """Return a stable tenant-scoped grant snapshot."""
        with self._lock:
            return sorted(
                (
                    grant
                    for key, grant in self.resource_grants.items()
                    if key[:3] == (tenant_id, kind, resource_id)
                ),
                key=lambda grant: grant.user_id,
            )

    def delete_resource_grant(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, user_id: str
    ) -> None:
        """Remove an explicit grant while rejecting every owner deletion."""
        with self._lock:
            _validate_access_text(user_id, "user_id")
            policy = self.get_resource_policy(tenant_id, kind, resource_id)
            _reject_owner_grant(policy, user_id)
            self.resource_grants.pop((tenant_id, kind, resource_id, user_id), None)

    def save_access_event(self, event: AccessAuditEvent) -> None:
        """Append once and participate in the current rollback snapshot."""
        with self._lock:
            _validate_access_event(event)
            if (
                self.get_resource_policy(event.tenant_id, event.kind, event.resource_id)
                is None
            ):
                raise KeyError("Resource policy was not found")
            if event.id in self.access_events:
                raise ValueError("Access event already exists")
            self.access_events[event.id] = event

    def has_enterprise_source_access(
        self, tenant_id: str, source_id: str, user_id: str
    ) -> bool:
        """The in-memory adapter has no persistent enterprise authorization."""
        return False

    def get_resource_grant(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, user_id: str
    ) -> ResourceGrant | None:
        with self._lock:
            return self.resource_grants.get((tenant_id, kind, resource_id, user_id))

    def list_access_events(
        self, tenant_id: str, kind: ResourceKind, resource_id: str, *, limit: int = 100
    ) -> list[AccessAuditEvent]:
        """Return the newest tenant-scoped events under the transaction lock."""
        _validate_access_limit(limit)
        with self._lock:
            return sorted(
                (
                    event
                    for event in self.access_events.values()
                    if (event.tenant_id, event.kind, event.resource_id)
                    == (tenant_id, kind, resource_id)
                ),
                key=lambda event: (event.created_at, event.id),
                reverse=True,
            )[:limit]

    def save_source(self, source: DataSource) -> None:
        with self._lock:
            self.sources[source.id] = source

    def get_source(self, tenant_id: str, source_id: str) -> DataSource:
        with self._lock:
            source = self.sources[source_id]
            require_tenant(_principal_for_store(tenant_id), source.tenant_id)
            return source

    def list_sources(self, tenant_id: str) -> list[DataSource]:
        with self._lock:
            return sorted(
                (
                    source
                    for source in self.sources.values()
                    if source.tenant_id == tenant_id
                ),
                key=lambda source: source.created_at,
            )

    def save_raw_object(self, raw_object: RawObject) -> None:
        with self._lock:
            self.raw_objects[raw_object.id] = raw_object

    def get_raw_object(self, tenant_id: str, raw_object_id: str) -> RawObject:
        with self._lock:
            raw_object = self.raw_objects[raw_object_id]
            _require_owner(tenant_id, raw_object.tenant_id)
            return raw_object

    def save_version(self, version: DocumentVersion) -> None:
        with self._lock:
            existing = self.versions.get(version.id)
            if existing and any(
                getattr(existing, key) != getattr(version, key)
                for key in (
                    "tenant_id",
                    "source_id",
                    "raw_object_id",
                    "document_key",
                    "version",
                )
            ):
                raise ValueError("Document revision identity cannot change")
            if any(
                item.id != version.id
                and item.tenant_id == version.tenant_id
                and item.document_key == version.document_key
                and item.version == version.version
                for item in self.versions.values()
            ):
                raise ValueError("Document revision already exists")
            self.versions[version.id] = version

    def get_version(self, tenant_id: str, version_id: str) -> DocumentVersion:
        with self._lock:
            version = self.versions[version_id]
            _require_owner(tenant_id, version.tenant_id)
            return version

    def list_versions(self, tenant_id: str, document_key: str) -> list[DocumentVersion]:
        with self._lock:
            return sorted(
                (
                    version
                    for version in self.versions.values()
                    if version.tenant_id == tenant_id
                    and version.document_key == document_key
                ),
                key=lambda version: version.version,
            )

    def get_intake_head(
        self, tenant_id: str, document_key: str, source_id: str
    ) -> tuple[DocumentVersion | None, bool]:
        """Find the latest revision and check the source across the full history."""
        with self._lock:
            latest = None
            has_other_source = False
            for version in self.versions.values():
                if (version.tenant_id, version.document_key) != (
                    tenant_id,
                    document_key,
                ):
                    continue
                has_other_source |= version.source_id != source_id
                if latest is None or version.version > latest.version:
                    latest = version
            return latest, has_other_source

    def save_chunk(self, chunk: Chunk) -> None:
        with self._lock:
            self.chunks[chunk.id] = chunk

    def list_chunks(self, tenant_id: str, version_id: str) -> list[Chunk]:
        with self._lock:
            return sorted(
                (
                    chunk
                    for chunk in self.chunks.values()
                    if chunk.tenant_id == tenant_id
                    and chunk.document_version_id == version_id
                ),
                key=lambda chunk: chunk.ordinal,
            )

    def save_job(self, job: ProcessingJob) -> None:
        with self._lock:
            self.jobs[job.id] = job

    def get_job(self, tenant_id: str, job_id: str) -> ProcessingJob:
        with self._lock:
            job = self.jobs[job_id]
            _require_owner(tenant_id, job.tenant_id)
            return job

    def save_outbox(self, message: OutboxMessage) -> None:
        """Validate identity and uniqueness before changing the locked snapshot."""
        with self._lock:
            job = self.get_job(message.tenant_id, message.job_id)
            _validate_outbox(message, job, self.outbox.get(message.id))
            if any(
                existing.id != message.id
                and (existing.job_id, existing.job_attempt)
                == (message.job_id, message.job_attempt)
                for existing in self.outbox.values()
            ):
                raise ValueError("Outbox job attempt already exists")
            self.outbox[message.id] = message

    def get_outbox(self, tenant_id: str, message_id: str) -> OutboxMessage:
        """Read an owned intent while sharing the transaction lock."""
        with self._lock:
            message = self.outbox[message_id]
            _require_owner(tenant_id, message.tenant_id)
            return message

    def list_pending_outbox(
        self, *, now: datetime, limit: int = 32
    ) -> list[OutboxMessage]:
        """Read bounded global delivery candidates under the transaction lock."""
        _validate_outbox_limit(limit)
        with self._lock:
            return sorted(
                (
                    message
                    for message in self.outbox.values()
                    if message.status == DispatchStatus.PENDING
                    and message.available_at <= now
                ),
                key=lambda message: (
                    message.available_at,
                    message.created_at,
                    message.id,
                ),
            )[:limit]

    def get_job_delivery(self, tenant_id: str, job_id: str) -> OutboxMessage | None:
        with self._lock:
            self.get_job(tenant_id, job_id)
            return max(
                (
                    message
                    for message in self.outbox.values()
                    if message.tenant_id == tenant_id and message.job_id == job_id
                ),
                key=lambda message: message.job_attempt,
                default=None,
            )

    def get_source_outbox_backlog(
        self, principal: Principal, source_id: str, *, now: datetime
    ) -> OutboxBacklog:
        """Read pending delivery counts with the same ACL as document inspection."""
        from agentic_rag.data_platform.access import ResourceAccessControl

        access = ResourceAccessControl(self)
        with self._lock:
            pending = ready = retrying = 0
            oldest = available = None
            for message in self.outbox.values():
                if (
                    message.tenant_id != principal.tenant_id
                    or message.status != DispatchStatus.PENDING
                ):
                    continue
                version = self.versions.get(message.version_id)
                job = self.jobs.get(message.job_id)
                if (
                    version is not None
                    and version.tenant_id == principal.tenant_id
                    and version.source_id == source_id
                    and (
                        version.status != DocumentStatus.DELETED
                        or message.operation != "process_document"
                    )
                    and job is not None
                    and job.tenant_id == principal.tenant_id
                    and job.resource_id == version.id
                    and job.operation == message.operation
                    and job.attempt == message.job_attempt
                    and job.status not in {JobStatus.SUCCEEDED, JobStatus.CANCELLED}
                    and (
                        job.status != JobStatus.FAILED or job.attempt < job.max_attempts
                    )
                    and access.role(principal, version) is not None
                ):
                    pending += 1
                    ready += message.available_at <= now
                    retrying += message.delivery_attempts > 0
                    oldest = (
                        message.created_at
                        if oldest is None
                        else min(oldest, message.created_at)
                    )
                    available = (
                        message.available_at
                        if available is None
                        else min(available, message.available_at)
                    )
            return OutboxBacklog(pending, ready, retrying, oldest, available)

    def get_collection_checkpoint(
        self, tenant_id: str, source_id: str
    ) -> CollectionCheckpoint | None:
        with self._lock:
            checkpoint = self.collection_checkpoints.get((tenant_id, source_id))
            if checkpoint is not None and self._is_current_collection(checkpoint):
                return checkpoint
            return None

    def save_collection_checkpoint(self, checkpoint: CollectionCheckpoint) -> None:
        with self._lock:
            if self._is_current_collection(checkpoint):
                self.collection_checkpoints[
                    checkpoint.tenant_id, checkpoint.source_id
                ] = checkpoint

    def _is_current_collection(self, checkpoint: CollectionCheckpoint) -> bool:
        version = self.versions.get(checkpoint.version_id)
        return (
            version is not None
            and version.tenant_id == checkpoint.tenant_id
            and version.source_id == checkpoint.source_id
            and version.document_key == collection_document_key(checkpoint.source_id)
            and version.status != DocumentStatus.DELETED
            and not any(
                item.tenant_id == version.tenant_id
                and item.document_key == version.document_key
                and item.version > version.version
                for item in self.versions.values()
            )
        )

    def get_lease(self, tenant_id: str, job_id: str) -> ExecutionLease | None:
        with self._lock:
            lease = self.leases.get(job_id)
            return lease if lease and lease.tenant_id == tenant_id else None

    def save_lease(self, lease: ExecutionLease) -> None:
        with self._lock:
            self.get_job(lease.tenant_id, lease.job_id)
            existing = self.leases.get(lease.job_id)
            if existing:
                _require_owner(lease.tenant_id, existing.tenant_id)
            self.leases[lease.job_id] = lease

    def delete_lease(self, tenant_id: str, job_id: str) -> None:
        with self._lock:
            if self.get_lease(tenant_id, job_id) is not None:
                del self.leases[job_id]

    def replace_chunks(
        self, tenant_id: str, version_id: str, chunks: list[Chunk]
    ) -> None:
        """Replace only the owned version's chunks under one rollback unit."""
        with self.document_transaction(tenant_id, version_id):
            self.get_version(tenant_id, version_id)
            for chunk in chunks:
                if (chunk.tenant_id, chunk.document_version_id) != (
                    tenant_id,
                    version_id,
                ):
                    raise ValueError("Replacement chunk belongs to another version")
                existing = self.chunks.get(chunk.id)
                if existing and (existing.tenant_id, existing.document_version_id) != (
                    tenant_id,
                    version_id,
                ):
                    raise ValueError("Replacement chunk ID belongs to another version")
            for chunk in self.list_chunks(tenant_id, version_id):
                del self.chunks[chunk.id]
            for chunk in chunks:
                self.save_chunk(chunk)

    def save_lineage(self, event: LineageEvent) -> None:
        with self._lock:
            self.lineage[event.id] = event

    def list_lineage(self, tenant_id: str, resource_id: str) -> list[LineageEvent]:
        with self._lock:
            return [
                event
                for event in self.lineage.values()
                if event.tenant_id == tenant_id
                and resource_id in (*event.input_ids, *event.output_ids)
            ]


def _validate_access_text(value: str, name: str, *, maximum: int = 256) -> None:
    """Reject unusable or unbounded identifiers without normalizing identity."""
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > maximum
        or "\x00" in value
    ):
        raise ValueError(
            f"{name} must be nonblank text of at most {maximum} characters"
        )


def _validate_resource_identity(
    tenant_id: str, kind: ResourceKind, resource_id: str
) -> None:
    """Apply portable identity bounds; logical document keys allow 500 characters."""
    _validate_access_text(tenant_id, "tenant_id")
    ResourceKind(kind)
    _validate_access_text(resource_id, "resource_id", maximum=500)


def _validate_access_timestamp(value: datetime) -> None:
    """Require aware datetimes so memory and SQL have identical time ordering."""
    if (
        not isinstance(value, datetime)
        or value.tzinfo is None
        or value.utcoffset() is None
    ):
        raise ValueError("Access timestamps must include a timezone")


def _validate_resource_policy(
    policy: ResourcePolicy, existing: ResourcePolicy | None
) -> None:
    """Enforce policy shape and immutable fields consistently in every backend."""
    _validate_resource_identity(policy.tenant_id, policy.kind, policy.resource_id)
    _validate_access_text(policy.owner_id, "owner_id")
    _validate_access_timestamp(policy.created_at)
    if type(policy.inherit_from_source) is not bool:
        raise ValueError("inherit_from_source must be a boolean")
    if policy.kind == ResourceKind.SOURCE:
        if policy.parent_source_id is not None or policy.inherit_from_source:
            raise ValueError("Source policy cannot have a parent or inherit")
    else:
        _validate_access_text(policy.parent_source_id, "parent_source_id", maximum=500)
    if existing is not None and any(
        getattr(existing, field) != getattr(policy, field)
        for field in (
            "tenant_id",
            "kind",
            "resource_id",
            "owner_id",
            "parent_source_id",
            "created_at",
        )
    ):
        raise ValueError("Resource policy identity cannot change")


def _reject_owner_grant(policy: ResourcePolicy | None, user_id: str) -> None:
    """Ownership is never represented or revoked through an explicit grant."""
    if policy is not None and policy.owner_id == user_id:
        raise PermissionError("Resource owner cannot have a grant")


def _validate_resource_grant(
    grant: ResourceGrant, policy: ResourcePolicy | None
) -> None:
    """Reject invalid, orphaned and owner grants before changing records."""
    _validate_resource_identity(grant.tenant_id, grant.kind, grant.resource_id)
    _validate_access_text(grant.user_id, "user_id")
    AccessRole(grant.role)
    if policy is None:
        raise KeyError("Resource policy was not found")
    _reject_owner_grant(policy, grant.user_id)


def _validate_access_event(event: AccessAuditEvent) -> None:
    """Validate bounded audit fields without making permission decisions."""
    _validate_resource_identity(event.tenant_id, event.kind, event.resource_id)
    _validate_access_text(event.id, "event_id")
    _validate_access_text(event.actor_id, "actor_id")
    _validate_access_text(event.action, "action", maximum=64)
    _validate_access_timestamp(event.created_at)
    if event.subject_id is not None:
        _validate_access_text(event.subject_id, "subject_id")
    if event.role is not None:
        AccessRole(event.role)
    if (
        event.inherit_from_source is not None
        and type(event.inherit_from_source) is not bool
    ):
        raise ValueError("inherit_from_source must be a boolean or None")


def _validate_access_limit(limit: int) -> None:
    """Bound audit scans before either SQL execution or memory sorting."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Access event limit must be an integer in 1..1000")


def _principal_for_store(tenant_id: str):
    """Create the minimal identity needed by the shared tenant assertion."""

    from agentic_rag.contracts import Principal

    return Principal(tenant_id=tenant_id, user_id="store")


def _require_owner(request_tenant: str, resource_tenant: str) -> None:
    if request_tenant != resource_tenant:
        raise PermissionError("resource belongs to another tenant")


def _validate_outbox(
    message: OutboxMessage, job: ProcessingJob, existing: OutboxMessage | None
) -> None:
    """Apply the same dispatch identity and counter rules in every backend."""
    if existing is not None:
        _require_owner(message.tenant_id, existing.tenant_id)
        if any(
            getattr(existing, key) != getattr(message, key)
            for key in (
                "version_id",
                "job_id",
                "operation",
                "job_attempt",
                "created_at",
            )
        ):
            raise ValueError("Outbox message identity cannot change")
    if (job.resource_id, job.operation) != (message.version_id, message.operation):
        raise ValueError("Outbox message must match the job resource and operation")
    if any(
        type(value) is not int or value < 0
        for value in (message.job_attempt, message.delivery_attempts)
    ):
        raise ValueError("Outbox attempts must be nonnegative integers")
    for value in (message.available_at, message.created_at, message.delivered_at):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("Outbox timestamps must include a timezone")
    DispatchStatus(message.status)


def _validate_outbox_limit(limit: int) -> None:
    """Reject invalid batch sizes before querying or slicing storage."""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise ValueError("Outbox limit must be an integer between 1 and 1000")
