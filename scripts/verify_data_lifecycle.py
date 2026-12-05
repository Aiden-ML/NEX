"""Verify leases, migration and worker recovery against disposable real services.

Read database_url, redis_url, qdrant_url and embedding configuration on stdin.
The embedding object contains endpoint/model/dimension/api_key, kept in memory.
Uses synthetic text and a unique collection/tenant/stream; removes them on exit.
Requires an isolated test database: migration verification deliberately restores
its v1 layout. Never run against production. No Docker resources are created.
"""

import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Event
from uuid import uuid4

import httpx
import redis

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    SourceKind,
    utc_now,
)
from agentic_rag.data_platform.jobs import JobService, LeaseLost
from agentic_rag.data_platform.parsing import StandardDocumentParser
from agentic_rag.data_platform.qdrant import HttpEmbeddingProvider, QdrantIndexPublisher
from agentic_rag.data_platform.queue import ProcessingTask, RedisJobQueue
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.persistence.postgres import PostgresDatabase, PostgresDataPlatformStore


class PausedParser(StandardDocumentParser):
    """Pause real parsing before a controlled competing recovery/deletion."""

    def __init__(self):
        super().__init__()
        self.started, self.release = Event(), Event()

    def parse(self, raw):
        self.started.set()
        if not self.release.wait(15):
            raise TimeoutError("Acceptance parser release timed out")
        return super().parse(raw)


def expire(store, principal, version, job_id):
    """Persist expiry in the real database instead of sleeping for a lease TTL."""
    with (
        store.document_guard(principal.tenant_id, version.document_key),
        store.document_transaction(principal.tenant_id, version.document_key),
    ):
        lease = store.get_lease(principal.tenant_id, job_id)
        store.save_lease(replace(lease, expires_at=utc_now() - timedelta(seconds=1)))


def verify(config):
    """Run bounded real-service checks; return sanitized booleans and counts."""
    tenant = f"lifecycle-{uuid4().hex}"
    principal = Principal(tenant, "synthetic-owner")
    collection, stream = f"lifecycle_{uuid4().hex}", f"lifecycle:{uuid4().hex}"
    databases, publisher = [], None
    client = redis.Redis.from_url(config["redis_url"], decode_responses=True)
    checks = {}
    with httpx.Client(base_url=config["qdrant_url"], timeout=10) as vector_client:
        try:
            database = PostgresDatabase(config["database_url"])
            databases.append(database)
            store = PostgresDataPlatformStore(database)
            # Existing v1 job columns/rows are untouched by migration v2. Restore
            # the exact earlier layout in this disposable DB, then reopen it.
            legacy = JobService(store).create(tenant, "process_document", "legacy")
            legacy = replace(legacy, status=JobStatus.RUNNING)
            store.save_job(legacy)
            database.execute("DROP TABLE processing_leases")
            database.execute("DROP TABLE processing_outbox")
            for table in (
                "original_uploads",
                "resource_access_events",
                "resource_grants",
                "resource_policies",
            ):
                database.execute(f"DROP TABLE {table}")
            database.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
            database.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
            database.execute("DELETE FROM schema_migrations WHERE version >= 2")
            database.close()
            databases.clear()
            for _ in range(2):
                databases.append(PostgresDatabase(config["database_url"]))
            stores = [PostgresDataPlatformStore(db) for db in databases]
            checks["v1_to_current_preserves_running_job"] = (
                stores[0].get_job(tenant, legacy.id) == legacy
                and stores[0].get_lease(tenant, legacy.id) is None
                and databases[0].fetch_one(
                    "SELECT MAX(version) AS version FROM schema_migrations"
                )["version"]
                == 6
            )
            embedding = config["embedding"]
            publisher = QdrantIndexPublisher(
                config["qdrant_url"],
                collection,
                HttpEmbeddingProvider(
                    embedding["endpoint"],
                    embedding["model"],
                    dimension=embedding["dimension"],
                    api_key=embedding["api_key"],
                ),
                dimension=embedding["dimension"],
            )
            queue = RedisJobQueue(
                config["redis_url"],
                client=client,
                stream=stream,
                group="acceptance",
                consumer="replacement",
                reclaim_idle_ms=60_000,
            )
            services = [
                DataPlatformService(stores[0], publisher),
                DataPlatformService(stores[1], publisher, queue=queue),
            ]
            source = services[0].register_source(
                principal, name="Synthetic lifecycle acceptance", kind=SourceKind.FILE
            )

            def ingest(key):
                return services[0].ingest_text(
                    principal,
                    source_id=source.id,
                    document_key=key,
                    name="fixture.txt",
                    text="Synthetic enterprise document lifecycle acceptance.",
                )

            def count(version_id):
                response = vector_client.post(
                    f"/collections/{collection}/points/count",
                    json={
                        "exact": True,
                        "filter": {
                            "must": [
                                {"key": "tenant_id", "match": {"value": tenant}},
                                {
                                    "key": "document_version_id",
                                    "match": {"value": version_id},
                                },
                            ]
                        },
                    },
                )
                response.raise_for_status()
                return response.json()["result"]["count"]

            version, job_id = ingest("crashed-worker")
            with (
                stores[0].document_guard(tenant, version.document_key),
                stores[0].document_transaction(tenant, version.document_key),
            ):
                JobService(stores[0]).claim(tenant, job_id, seconds=120)
            task = ProcessingTask(tenant, job_id, version.id)
            message_id = queue.enqueue(task)
            with tempfile.TemporaryDirectory() as temporary:
                worker = DataPlatformWorker(
                    services[1],
                    queue,
                    consumer="replacement",
                    heartbeat_path=str(Path(temporary) / "heartbeat"),
                )
                worker.run_once(timeout_seconds=0)
                checks["active_execution_delivery_stays_pending"] = (
                    client.xpending(stream, "acceptance")["pending"] == 1
                    and services[0].get_job(principal, job_id).attempt == 0
                    and count(version.id) == 0
                )
                expire(stores[0], principal, version, job_id)
                # Native Redis controls idle age, without a fake queue or clock.
                client.xclaim(
                    stream, "acceptance", "replacement", 0, [message_id], idle=60_001
                )
                worker.run_once(timeout_seconds=0)
                chunks = stores[0].list_chunks(tenant, version.id)
                checks["expired_running_recovers_and_acks"] = (
                    client.xpending(stream, "acceptance")["pending"] == 0
                    and services[0].get_job(principal, job_id).status
                    == JobStatus.SUCCEEDED
                    and services[0].get_job(principal, job_id).attempt == 1
                    and count(version.id) == len(chunks) > 0
                )
                queue.enqueue(task)
                worker.run_once(timeout_seconds=0)
                checks["duplicate_success_does_not_duplicate_index_or_chunks"] = (
                    stores[0].list_chunks(tenant, version.id) == chunks
                    and len(chunks) > 0
                    and services[0].get_job(principal, job_id).status
                    == JobStatus.SUCCEEDED
                    and count(version.id) == len(chunks)
                    and client.xpending(stream, "acceptance")["pending"] == 0
                )
                services[0].delete_version(principal, version.id)
                queue.enqueue(task)
                worker.run_once(timeout_seconds=0)
                checks["deleted_document_old_delivery_cannot_republish"] = (
                    services[0].get_version(principal, version.id).status
                    == DocumentStatus.DELETED
                    and count(version.id) == 0
                    and stores[0].list_chunks(tenant, version.id) == []
                    and client.xpending(stream, "acceptance")["pending"] == 0
                    and stores[0].get_raw_object(tenant, version.raw_object_id).content
                    == b"Synthetic enterprise document lifecycle acceptance."
                )

            # Two native PG connections compete while the original parser is
            # paused outside its guard; the stale owner must never publish.
            version, job_id = ingest("stale-owner")
            parser = PausedParser()
            stale_service = DataPlatformService(stores[0], publisher, parser=parser)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(
                    stale_service.process_document, principal, version.id, job_id
                )
                try:
                    if not parser.started.wait(5):
                        raise TimeoutError("Acceptance parsing did not start")
                    expire(stores[1], principal, version, job_id)
                    services[1].process_document(principal, version.id, job_id)
                finally:
                    parser.release.set()
                try:
                    future.result(timeout=5)
                    fenced = False
                except LeaseLost:
                    fenced = True
            checks["two_pg_connections_fence_stale_parser"] = (
                fenced
                and services[1].get_job(principal, job_id).status == JobStatus.SUCCEEDED
                and count(version.id)
                == len(stores[1].list_chunks(tenant, version.id))
                > 0
            )
            services[1].delete_version(principal, version.id)

            version, job_id = ingest("delete-during-parse")
            parser = PausedParser()
            stale_service = DataPlatformService(stores[0], publisher, parser=parser)
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(
                    stale_service.process_document, principal, version.id, job_id
                )
                try:
                    if not parser.started.wait(5):
                        raise TimeoutError("Acceptance parsing did not start")
                    services[1].delete_version(principal, version.id)
                finally:
                    parser.release.set()
                result = future.result(timeout=5)
            checks["pg_tombstone_during_parse_cancels_processing"] = (
                result.status == DocumentStatus.DELETED
                and services[1].get_job(principal, job_id).status == JobStatus.CANCELLED
                and count(version.id) == 0
            )
            return {
                "passed": all(checks.values()),
                "checks": checks,
                "embedding_dimension": embedding["dimension"],
            }
        except httpx.HTTPStatusError as exc:
            print(
                json.dumps(
                    {
                        "completed_checks": checks,
                        "http_status": exc.response.status_code,
                        "service": "qdrant"
                        if str(exc.request.url).startswith(config["qdrant_url"])
                        else "embedding",
                    }
                ),
                file=sys.stderr,
            )
            raise
        finally:
            if publisher is not None:
                publisher.close()
                vector_client.delete(f"/collections/{collection}").raise_for_status()
            client.delete(stream)
            client.close()
            try:
                if databases:
                    for table in (
                        "resource_access_events",
                        "resource_grants",
                        "resource_policies",
                        "processing_outbox",
                        "processing_leases",
                        "lineage_events",
                        "chunks",
                        "processing_jobs",
                        "document_versions",
                        "raw_objects",
                        "original_uploads",
                        "data_sources",
                    ):
                        databases[0].execute(
                            f"DELETE FROM {table} WHERE tenant_id = ?", (tenant,)
                        )
            finally:
                for database in databases:
                    database.close()


if __name__ == "__main__":
    try:
        report = verify(json.loads(sys.stdin.readline()))
    except Exception as exc:  # noqa: BLE001 - never expose credentials/provider error bodies
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
