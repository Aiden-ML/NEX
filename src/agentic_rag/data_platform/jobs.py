"""Processing job state machine and retry policy."""

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

from agentic_rag.data_platform.contracts import (
    ExecutionLease,
    JobStatus,
    ProcessingJob,
    new_id,
    utc_now,
)
from agentic_rag.data_platform.store import DataPlatformStore


class JobBusy(ValueError):
    """An active execution owns the job; delivery must remain pending."""


class LeaseLost(ValueError):
    """The caller's execution token is expired or superseded; do not publish."""


class JobExhausted(ValueError):
    """A durable failed job has exhausted its configured retry budget."""


class JobService:
    """Persist and validate data-processing state transitions."""

    def __init__(self, store: DataPlatformStore) -> None:
        self._store = store

    def create(self, tenant_id: str, operation: str, resource_id: str) -> ProcessingJob:
        job = ProcessingJob(
            id=new_id("job"),
            tenant_id=tenant_id,
            operation=operation,
            resource_id=resource_id,
        )
        self._store.save_job(job)
        return job

    def claim(
        self, tenant_id: str, job_id: str, *, seconds: float, now=None
    ) -> ExecutionLease | None:
        """Claim queued or expired work under the caller's document guard/transaction.

        Normal duplicate terminal delivery returns None. An unexpired execution
        raises JobBusy without mutation. Expired recovery consumes a retry and
        issues a fresh fencing token. Legacy RUNNING jobs without a lease become
        recoverable only after updated_at + the lease interval. No network I/O.
        """
        now = now or utc_now()
        job = self._store.get_job(tenant_id, job_id)
        if job.status in (JobStatus.SUCCEEDED, JobStatus.CANCELLED):
            return None
        if job.status == JobStatus.FAILED:
            if job.attempt >= job.max_attempts:
                return None
            raise ValueError("Retry the failed job before processing")
        previous = self._store.get_lease(tenant_id, job_id)
        if job.status == JobStatus.RUNNING:
            expires = (
                previous.expires_at
                if previous
                else job.updated_at + timedelta(seconds=seconds)
            )
            if expires > now:
                raise JobBusy("Job is owned by an active execution")
            if job.attempt >= job.max_attempts:
                self._store.save_job(
                    replace(
                        job,
                        status=JobStatus.FAILED,
                        error="Execution lease recovery limit reached",
                        updated_at=now,
                    )
                )
                self._store.delete_lease(tenant_id, job_id)
                return None
            job = replace(job, attempt=job.attempt + 1)
        lease = ExecutionLease(
            job_id, tenant_id, uuid4().hex, now + timedelta(seconds=seconds)
        )
        self._store.save_job(
            replace(job, status=JobStatus.RUNNING, error=None, updated_at=now)
        )
        self._store.save_lease(lease)
        return lease

    def assert_owner(
        self,
        tenant_id: str,
        job_id: str,
        token: str,
        *,
        now=None,
        check_expiry: bool = True,
    ) -> ProcessingJob:
        """Validate fencing under document_guard before side effects or state writes."""
        job = self._store.get_job(tenant_id, job_id)
        lease = self._store.get_lease(tenant_id, job_id)
        if (
            job.status != JobStatus.RUNNING
            or lease is None
            or lease.token != token
            or (check_expiry and lease.expires_at <= (now or utc_now()))
        ):
            raise LeaseLost("Execution lease has expired or been superseded")
        return job

    def finish(
        self,
        tenant_id: str,
        job_id: str,
        token: str,
        status: JobStatus,
        *,
        error: str | None = None,
    ) -> ProcessingJob:
        """Finalize the fenced owner while holding document_guard and a transaction.

        Expiry may pass during a guarded remote operation: a new claimant cannot
        acquire that same guard, so the unchanged owner token can finalize.
        """
        if status not in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
            raise ValueError("Execution may only finish in a terminal state")
        job = self.assert_owner(tenant_id, job_id, token, check_expiry=False)
        updated = replace(job, status=status, error=error, updated_at=utc_now())
        self._store.save_job(updated)
        self._store.delete_lease(tenant_id, job_id)
        return updated

    def cancel_deleted(self, tenant_id: str, job_id: str) -> None:
        """Cancel pending/in-flight processing for a tombstone under its guard."""
        job = self._store.get_job(tenant_id, job_id)
        if job.status not in (JobStatus.SUCCEEDED, JobStatus.CANCELLED):
            self._store.save_job(
                replace(
                    job, status=JobStatus.CANCELLED, error=None, updated_at=utc_now()
                )
            )
        self._store.delete_lease(tenant_id, job_id)

    def transition(
        self,
        tenant_id: str,
        job_id: str,
        status: JobStatus,
        *,
        error: str | None = None,
    ) -> ProcessingJob:
        job = self._store.get_job(tenant_id, job_id)
        allowed = {
            # Dispatch failures can happen after the durable job row is
            # created but before the queue accepts the message.
            JobStatus.QUEUED: {
                JobStatus.RUNNING,
                JobStatus.FAILED,
                JobStatus.CANCELLED,
            },
            JobStatus.RUNNING: {
                JobStatus.SUCCEEDED,
                JobStatus.FAILED,
                JobStatus.CANCELLED,
            },
            JobStatus.FAILED: {JobStatus.QUEUED},
            JobStatus.SUCCEEDED: set(),
            JobStatus.CANCELLED: set(),
        }
        if status not in allowed[job.status]:
            raise ValueError(f"invalid job transition: {job.status} -> {status}")
        updated = replace(job, status=status, error=error, updated_at=utc_now())
        self._store.save_job(updated)
        return updated

    def retry(self, tenant_id: str, job_id: str) -> ProcessingJob:
        job = self._store.get_job(tenant_id, job_id)
        if job.status != JobStatus.FAILED:
            raise ValueError("only failed jobs can be retried")
        if job.attempt >= job.max_attempts:
            raise ValueError("job retry limit reached")
        updated = replace(
            job,
            status=JobStatus.QUEUED,
            attempt=job.attempt + 1,
            error=None,
            updated_at=utc_now(),
        )
        self._store.save_job(updated)
        return updated
