"""Fenced document execution and tombstones across processing and index deletion.

Parsing happens outside the publication guard. All index writes/deletes use the
same guard, then short database transactions persist outcomes. External indexes
remain at-least-once side effects: crash recovery replaces a version's slice.
This is not a distributed transaction between the database and a remote index.
"""

import math
from dataclasses import replace
from uuid import NAMESPACE_URL, uuid5

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access import ResourceAccessControl
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.cleaning import CleaningError
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    DocumentVersion,
    JobStatus,
    LineageEvent,
    new_id,
    utc_now,
)
from agentic_rag.data_platform.jobs import JobBusy, JobExhausted, JobService, LeaseLost
from agentic_rag.data_platform.originals import OriginalRepository
from agentic_rag.data_platform.outbox import OutboxRelay
from agentic_rag.data_platform.parsing import DocumentParser
from agentic_rag.data_platform.preparation import prepare_document
from agentic_rag.data_platform.processing import (
    IndexPublisher,
    TextChunker,
    TextCleaner,
)
from agentic_rag.data_platform.store import DataPlatformStore


class DocumentLifecycle:
    """Process one version under a bounded execution lease and ownership fence.

    Long parsing can outlive a lease; its old owner then abstains from publishing.
    A guarded remote write may cross its expiry, but no replacement can claim
    while that guard remains owned. Use per-request publisher timeouts as well.
    """

    def __init__(
        self,
        store: DataPlatformStore,
        publisher: IndexPublisher,
        jobs: JobService,
        parser: DocumentParser,
        cleaner: TextCleaner,
        chunker: TextChunker,
        *,
        lease_seconds: float = 120,
        outbox: OutboxRelay | None = None,
        access: ResourceAccessControl | None = None,
        originals: OriginalRepository | None = None,
    ) -> None:
        if not math.isfinite(lease_seconds) or lease_seconds <= 0:
            raise ValueError("Execution lease duration must be finite and positive")
        self.store, self.publisher, self.jobs = store, publisher, jobs
        self.parser, self.cleaner, self.chunker = parser, cleaner, chunker
        self.lease_seconds = lease_seconds
        self.outbox = outbox
        self.access = access or ResourceAccessControl(store)
        self.originals = originals or OriginalRepository(store)

    def _require_job_for_version(
        self, version: DocumentVersion, job_id: str, operation: str
    ) -> None:
        """Validate the job for an already authorized document version."""
        job = self.store.get_job(version.tenant_id, job_id)
        if job.resource_id != version.id or job.operation != operation:
            raise ValueError("Job does not belong to the requested document operation")

    def _terminal(self, principal, job_id, version):
        job = self.store.get_job(principal.tenant_id, job_id)
        if job.status == JobStatus.FAILED:
            raise JobExhausted("Execution retry budget is exhausted")
        return version

    def process(
        self, principal: Principal, version_id: str, job_id: str
    ) -> DocumentVersion:
        """Claim, prepare, verify owner, publish and atomically persist one outcome.

        Duplicate success/cancellation is a no-op. Busy/lost ownership raises a
        safe exception and must leave the stream delivery pending. A tombstone
        cancels processing permanently; use rebuild for a new document version.
        """
        version = self.store.get_version(principal.tenant_id, version_id)
        with self.store.document_guard(principal.tenant_id, version.document_key):
            with self.store.document_transaction(
                principal.tenant_id, version.document_key
            ):
                version = self.store.get_version(principal.tenant_id, version_id)
                self.access.require(principal, version, AccessRole.EDITOR)
                self._require_job_for_version(version, job_id, "process_document")
                if version.status == DocumentStatus.DELETED:
                    self.jobs.cancel_deleted(principal.tenant_id, job_id)
                    return version
                lease = self.jobs.claim(
                    principal.tenant_id, job_id, seconds=self.lease_seconds
                )
            if lease is None:
                return self._terminal(principal, job_id, version)
        try:
            raw = self.originals.resolve(principal.tenant_id, version.raw_object_id)
            scope = getattr(type(self.cleaner), "for_principal", None)
            cleaner = scope(self.cleaner, principal) if scope else self.cleaner
            processed, chunks = prepare_document(
                version, raw, self.parser, cleaner, self.chunker
            )
            # Stable version/ordinal point keys prevent duplicate rows after a
            # crash between remote index publication and database completion.
            chunks = [
                replace(
                    chunk,
                    id="chunk_"
                    + uuid5(
                        NAMESPACE_URL,
                        f"{principal.tenant_id}:{version.id}:{chunk.ordinal}",
                    ).hex,
                )
                for chunk in chunks
            ]
            with self.store.document_guard(principal.tenant_id, version.document_key):
                current = self.store.get_version(principal.tenant_id, version_id)
                self.access.require(principal, current, AccessRole.EDITOR)
                if current.status == DocumentStatus.DELETED:
                    with self.store.document_transaction(
                        principal.tenant_id, version.document_key
                    ):
                        self.jobs.cancel_deleted(principal.tenant_id, job_id)
                    return current
                self.jobs.assert_owner(principal.tenant_id, job_id, lease.token)
                self.publisher.publish(principal.tenant_id, processed, chunks)
                with self.store.document_transaction(
                    principal.tenant_id, version.document_key
                ):
                    self.jobs.assert_owner(
                        principal.tenant_id, job_id, lease.token, check_expiry=False
                    )
                    self.store.replace_chunks(principal.tenant_id, version.id, chunks)
                    published = replace(
                        processed,
                        status=DocumentStatus.PUBLISHED,
                        published_at=utc_now(),
                    )
                    self.store.save_version(published)
                    self.jobs.finish(
                        principal.tenant_id, job_id, lease.token, JobStatus.SUCCEEDED
                    )
                    self.store.save_lineage(
                        LineageEvent(
                            id=new_id("lineage"),
                            tenant_id=principal.tenant_id,
                            job_id=job_id,
                            event_type="processed_and_published",
                            input_ids=(raw.id, version.id),
                            output_ids=tuple(chunk.id for chunk in chunks),
                            metadata={
                                "chunk_count": len(chunks),
                                "cleaning_report": dict(processed.cleaning_report),
                                "parsing": dict(processed.metadata["parsing"]),
                            },
                        )
                    )
                return published
        except (JobBusy, LeaseLost):
            raise
        except Exception as exc:
            self._fail(
                principal,
                version,
                job_id,
                lease.token,
                type(exc).__name__,
                cleaning_error=exc if isinstance(exc, CleaningError) else None,
            )
            raise

    def _fail(
        self, principal, version, job_id, token, error_type, *, cleaning_error=None
    ):
        """Persist the fenced failure and safe quality evidence in one transaction.

        Tombstones, superseding executions and earlier published results retain
        their version reports. A stale execution fails ownership before writing
        either a report or lineage; all evidence rolls back with job finalization.
        """
        with (
            self.store.document_guard(principal.tenant_id, version.document_key),
            self.store.document_transaction(principal.tenant_id, version.document_key),
        ):
            current = self.store.get_version(principal.tenant_id, version.id)
            if current.status == DocumentStatus.DELETED:
                job = self.store.get_job(principal.tenant_id, job_id)
                if job.operation == "process_document":
                    self.jobs.cancel_deleted(principal.tenant_id, job_id)
                    return
            self.jobs.finish(
                principal.tenant_id,
                job_id,
                token,
                JobStatus.FAILED,
                error=f"Document execution failed ({error_type})",
            )
            if cleaning_error is not None:
                report = cleaning_error.document_report
                if report is None and cleaning_error.report is not None:
                    report = cleaning_error.report.as_dict()
                if report is not None:
                    can_update = (
                        current.status != DocumentStatus.PUBLISHED
                        and current.published_at is None
                    )
                    if can_update:
                        self.store.save_version(
                            replace(current, cleaning_report=report)
                        )
                    self.store.save_lineage(
                        LineageEvent(
                            id=new_id("lineage"),
                            tenant_id=principal.tenant_id,
                            job_id=job_id,
                            event_type="cleaning_rejected",
                            input_ids=(current.raw_object_id, current.id),
                            output_ids=(),
                            metadata={
                                "cleaning_report": report,
                                "version_report_updated": can_update,
                            },
                        )
                    )

    def delete(
        self, principal: Principal, version_id: str, job_id: str | None = None
    ) -> None:
        """Persist a tombstone before removing the remote index slice.

        A failed cleanup retains DELETED and a retryable delete job. The same
        guard prevents an older parsing task from publishing after deletion.
        Duplicate completed delete jobs are no-ops. Raw originals are retained.
        """
        version = self.store.get_version(principal.tenant_id, version_id)
        with self.store.document_guard(principal.tenant_id, version.document_key):
            with self.store.document_transaction(
                principal.tenant_id, version.document_key
            ):
                self.access.require(principal, version, AccessRole.EDITOR)
                if job_id is None:
                    job = self.jobs.create(
                        principal.tenant_id, "delete_document", version.id
                    )
                    job_id = job.id
                    if self.outbox is not None:
                        self.outbox.record(job)
                current = self.store.get_version(principal.tenant_id, version_id)
                self._require_job_for_version(current, job_id, "delete_document")
                lease = self.jobs.claim(
                    principal.tenant_id, job_id, seconds=self.lease_seconds
                )
                if lease is not None:
                    self.store.save_version(
                        replace(current, status=DocumentStatus.DELETED)
                    )
            if lease is None:
                self._terminal(principal, job_id, current)
                return
            try:
                self.publisher.delete(principal.tenant_id, current)
                with self.store.document_transaction(
                    principal.tenant_id, version.document_key
                ):
                    self.store.replace_chunks(principal.tenant_id, version_id, [])
                    self.jobs.finish(
                        principal.tenant_id, job_id, lease.token, JobStatus.SUCCEEDED
                    )
                    self.store.save_lineage(
                        LineageEvent(
                            id=new_id("lineage"),
                            tenant_id=principal.tenant_id,
                            job_id=job_id,
                            event_type="deleted_from_index",
                            input_ids=(version_id,),
                            output_ids=(),
                        )
                    )
            except Exception as exc:
                with self.store.document_transaction(
                    principal.tenant_id, version.document_key
                ):
                    self.jobs.finish(
                        principal.tenant_id,
                        job_id,
                        lease.token,
                        JobStatus.FAILED,
                        error=f"Document deletion failed ({type(exc).__name__})",
                    )
                raise
