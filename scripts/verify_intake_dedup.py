"""Verify concurrent opt-in intake against a disposable PostgreSQL database.

Read database_url as JSON on stdin. Use a test database. The script creates a
random tenant, then removes only that tenant's rows. It prints safe check names.
"""

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from threading import Barrier
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.postgres import PostgresDatabase, PostgresDataPlatformStore


def verify(url, checks):
    """Race independent connections, inspect persisted rows, then test reupload."""
    owner = Principal("dedup-acceptance-" + uuid4().hex, "synthetic-owner")
    with ExitStack() as cleanup:
        databases = []
        for _ in range(4):
            database = PostgresDatabase(url)
            cleanup.callback(database.close)
            databases.append(database)
        stores = [PostgresDataPlatformStore(database) for database in databases]
        services = [
            DataPlatformService(store, InMemoryIndexPublisher()) for store in stores
        ]
        primary = services[0]
        source = primary.register_source(
            owner, name="Dedup acceptance", kind=SourceKind.FILE
        )
        payload = {
            "source_id": source.id,
            "document_key": "dedup-report",
            "name": "report.txt",
            "text": "A bounded synthetic document for PostgreSQL deduplication.",
            "deduplicate": True,
        }
        start = Barrier(len(services), timeout=15)

        def ingest(service):
            start.wait()
            return service.ingest_text(owner, **payload)

        try:
            with ThreadPoolExecutor(max_workers=len(services)) as workers:
                results = list(workers.map(ingest, services))
            version, job_id = results[0]
            checks["four_connections_return_one_revision_and_job"] = all(
                item == results[0] for item in results
            )
            for table in (
                "raw_objects",
                "document_versions",
                "processing_jobs",
                "lineage_events",
            ):
                row = databases[0].fetch_one(
                    f"SELECT COUNT(*) AS total FROM {table} WHERE tenant_id = ?",
                    (owner.tenant_id,),
                )
                checks[f"one_{table}_row"] = row["total"] == 1
            primary.process_document(owner, version.id, job_id)
            same, same_job = services[1].ingest_text(owner, **payload)
            checks["published_revision_reused_by_another_connection"] = (
                same.id == version.id and same_job == job_id
            )
            primary.delete_version(owner, version.id)
            fresh, fresh_job = services[2].ingest_text(owner, **payload)
            checks["tombstone_forces_new_version_and_job"] = (
                fresh.version == 2 and fresh.id != version.id and fresh_job != job_id
            )
        finally:
            with stores[0].document_transaction(owner.tenant_id, "dedup-report"):
                for table in (
                    "index_publications",
                    "processing_outbox",
                    "processing_leases",
                    "index_records",
                    "chunks",
                    "lineage_events",
                    "processing_jobs",
                    "document_versions",
                    "raw_objects",
                    "resource_access_events",
                    "resource_grants",
                    "resource_policies",
                    "data_sources",
                ):
                    databases[0].execute(
                        f"DELETE FROM {table} WHERE tenant_id = ?", (owner.tenant_id,)
                    )
        checks["synthetic_tenant_cleaned"] = True


if __name__ == "__main__":
    checks = {}
    try:
        verify(json.loads(sys.stdin.read(16_384))["database_url"], checks)
    except Exception as error:  # noqa: BLE001 - diagnostics must not expose credentials
        print(
            json.dumps(
                {"passed": False, "checks": checks, "error_type": type(error).__name__}
            )
        )
        sys.exit(1)
    passed = bool(checks) and all(checks.values())
    print(json.dumps({"passed": passed, "checks": checks}))
    sys.exit(0 if passed else 1)
