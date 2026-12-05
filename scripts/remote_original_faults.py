"""Spawn one real crash after S3 PUT, before the catalog transaction.

The parent sends all credentials through stdin, never argv or environment.
No provider is mocked: the subclass calls the native conditional-write gate
and PUT before os._exit. This is a process-crash boundary, not a machine or
network-partition simulation. The child emits neither credentials nor errors.
"""

import json
import logging
import os
import subprocess
import sys
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

import psycopg

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.object_storage import ObjectNotFoundError
from agentic_rag.data_platform.original_contracts import OriginalStatus
from agentic_rag.persistence.postgres import PostgresDataPlatformStore

CRASH_EXIT_CODE = 86
CONTENT = (
    b"Synthetic remote original for native acceptance. "
    b"The catalog must retain its provenance while processing restores bytes "
    b"from the real external store. Rebuild reuses this immutable original.\n"
    b"Contact synthetic.reader@example.invalid and normalize  repeated spaces."
)


def crash_after_put(configuration: dict) -> bool:
    """Send an in-memory configuration to a bounded, fresh Python process.

    Return True only for the deliberate post-PUT exit code. Timeout kills and
    reaps this child. Its output is discarded, including interpreter diagnostics.
    The caller owns reservations and remote cleanup after every outcome.
    """
    result = subprocess.run(
        [sys.executable, "-B", str(Path(__file__).resolve())],
        input=json.dumps(configuration).encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.returncode == CRASH_EXIT_CODE


def run_child(configuration: dict) -> None:
    """Open fresh PG/S3 clients and interrupt only after a successful real PUT."""
    from agentic_rag.contracts import Principal
    from agentic_rag.data_platform.object_storage import S3ObjectStore
    from agentic_rag.data_platform.service import DataPlatformService
    from agentic_rag.persistence.postgres import (
        PostgresDatabase,
        PostgresDataPlatformStore,
        PostgresIndexPublisher,
    )

    class CrashAfterPutStore(S3ObjectStore):
        """Preserve every SDK/gate operation, then simulate abrupt process death."""

        def put(self, tenant_id, object_id, content, content_type):
            super().put(tenant_id, object_id, content, content_type)
            os._exit(CRASH_EXIT_CODE)

    backend = CrashAfterPutStore(**configuration["s3"])
    database = None
    try:
        backend.verify_conditional_writes()
        database = PostgresDatabase(configuration["database_url"], connect_retries=0)
        service = DataPlatformService(
            PostgresDataPlatformStore(database),
            PostgresIndexPublisher(database),
            original_store=backend,
        )
        service.ingest_file(
            Principal(configuration["tenant_id"], "owner"),
            source_id=configuration["source_id"],
            document_key=configuration["document_key"],
            name="crash.txt",
            content=CONTENT,
            content_type="text/plain",
        )
    finally:
        # Intentionally not reached on os._exit; the OS releases the PG guard.
        if database is not None:
            database.close()
        backend.close()


CORE_TABLES = (
    "raw_objects",
    "document_versions",
    "processing_jobs",
    "processing_outbox",
    "lineage_events",
    "resource_policies",
    "resource_grants",
    "resource_access_events",
)


def require(condition):
    """Enforce acceptance even with -O, without including resource/error values."""
    if not condition:
        raise AssertionError("Remote-original acceptance condition failed")


def snapshot(db):
    """Capture every catalog/ACL intake side effect for real rollback comparison."""
    return {
        table: db.fetch_all(f"SELECT * FROM {table} ORDER BY 1, 2")
        for table in CORE_TABLES
    }


def read_original(backend, tenant, upload):
    """Verify real returned bytes against the ledger's trusted size and digest."""
    return backend.read(
        tenant,
        upload.raw_object_id,
        max_bytes=upload.size_bytes,
        expected_sha256=upload.sha256,
    )


def require_absent(backend, tenant, upload):
    """Only a real scoped NotFound proves removal; an outage is a failure."""
    try:
        read_original(backend, tenant, upload)
    except ObjectNotFoundError:
        return
    raise AssertionError("Original still exists")


def exercise_faults(state, tenant, source_id, settings, checks, counts):
    """Real post-PUT rollback/crash, durable pending and repeated S3 orphan deletion."""
    db, service = state.database, state.data_service
    store, backend = PostgresDataPlatformStore(db), service.originals.backend
    before = snapshot(db)
    checks["native_pg_check_failure_after_put"] = False
    db.execute(
        "ALTER TABLE lineage_events ADD CONSTRAINT remote_original_intake_fault "
        "CHECK (event_type <> 'ingested') NOT VALID"
    )
    try:
        try:
            service.ingest_file(
                Principal(tenant, "owner"),
                source_id=source_id,
                document_key="check-fault",
                name="fault.txt",
                content=CONTENT,
                content_type="text/plain",
            )
        except psycopg.errors.CheckViolation as error:
            require(error.diag.constraint_name == "remote_original_intake_fault")
            counts["native_check_violations"] = 1
        else:
            raise AssertionError("Native CHECK did not reject intake")
    finally:
        db.execute(
            "ALTER TABLE lineage_events DROP CONSTRAINT remote_original_intake_fault"
        )
    require(snapshot(db) == before)
    row = db.fetch_one(
        "SELECT raw_object_id FROM original_uploads WHERE document_key = ?",
        ("check-fault",),
    )
    failed = store.get_original_upload(tenant, row["raw_object_id"])
    require(
        failed.status == OriginalStatus.PENDING
        and not store.has_raw_reference(tenant, failed.raw_object_id)
    )
    require(read_original(backend, tenant, failed) == CONTENT)
    checks["native_pg_check_failure_after_put"] = True
    before = snapshot(db)
    checks["spawned_put_crash_durable_pending"] = False
    require(
        crash_after_put(
            {
                "database_url": settings.database_url,
                "s3": asdict(settings.original_s3),
                "tenant_id": tenant,
                "source_id": source_id,
                "document_key": "crash-fault",
            }
        )
    )
    require(snapshot(db) == before)
    row = db.fetch_one(
        "SELECT raw_object_id FROM original_uploads WHERE document_key = ?",
        ("crash-fault",),
    )
    crashed = store.get_original_upload(tenant, row["raw_object_id"])
    require(
        crashed.status == OriginalStatus.PENDING
        and not store.has_raw_reference(tenant, crashed.raw_object_id)
    )
    require(read_original(backend, tenant, crashed) == CONTENT)
    counts["spawned_post_put_crashes"] = 1
    checks["spawned_put_crash_durable_pending"] = True
    now = max(failed.cleanup_at, crashed.cleanup_at) + timedelta(seconds=1)
    require(service.originals.collect(limit=10, now=now) == 2)
    for upload in (failed, crashed):
        current = store.get_original_upload(tenant, upload.raw_object_id)
        require(
            current.status == OriginalStatus.RETIRED and current.cleaned_at is not None
        )
        require_absent(backend, tenant, current)
    counts["orphan_deletion_attempts"] = 2
    checks["pending_orphans_retired_and_really_deleted"] = True
    backend.put(tenant, crashed.raw_object_id, CONTENT, "text/plain")
    require(read_original(backend, tenant, crashed) == CONTENT)
    retired = store.get_original_upload(tenant, crashed.raw_object_id)
    require(
        service.originals.collect(
            limit=10, now=retired.cleanup_at + timedelta(seconds=1)
        )
        == 2
    )
    current = store.get_original_upload(tenant, crashed.raw_object_id)
    require(
        current.status == OriginalStatus.RETIRED
        and current.cleanup_attempts == 2
        and current.cleaned_at > retired.cleaned_at
    )
    require_absent(backend, tenant, current)
    counts["orphan_deletion_attempts"] += 2
    checks["late_put_repeated_recheck_really_deletes"] = True


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        if len(sys.argv) != 1:
            raise ValueError("Arguments are not accepted")
        run_child(json.loads(sys.stdin.readline(131073)))
    except Exception:  # noqa: BLE001 - no provider or credential diagnostics
        sys.exit(1)
    sys.exit(1)  # A normal return never proves the required crash boundary.
