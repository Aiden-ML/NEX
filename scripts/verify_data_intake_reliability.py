"""Exercise real PostgreSQL intake, session recovery and Redis delivery.

Read JSON database_url and redis_url on stdin; never prints credentials. Creates
unique synthetic tenant/stream records, then deletes only those test records.
Requires disposable test services, not a production database. Calls no models,
does not create Docker resources and does not test RUNNING worker lease recovery.
"""

import asyncio
import json
import secrets
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
import redis
from psycopg import sql

from agentic_rag.api.app import create_app
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.queue import ProcessingTask, RedisJobQueue
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.postgres import PostgresDatabase, PostgresDataPlatformStore
from agentic_rag.runtime.config import AppSettings

TABLES = (
    "original_uploads",
    "raw_objects",
    "document_versions",
    "processing_jobs",
    "lineage_events",
    "resource_policies",
    "resource_grants",
    "resource_access_events",
)


def verify_database(url: str) -> dict:
    """Use four real connections, concurrent intake/rebuild and a DB fault rollback."""
    databases = []
    tenant = f"intake-acceptance-{uuid4().hex}"
    principal = Principal(tenant, "synthetic-owner")
    try:
        for _ in range(4):
            databases.append(
                PostgresDatabase(
                    url, connect_retries=2, connect_retry_delay_seconds=0.2
                )
            )
        stores = [PostgresDataPlatformStore(db) for db in databases]
        services = [
            DataPlatformService(store, InMemoryIndexPublisher()) for store in stores
        ]
        source = services[0].register_source(
            principal, name="Synthetic intake test", kind=SourceKind.FILE
        )

        def ingest(service, key="same-document"):
            return service.ingest_text(
                principal,
                source_id=source.id,
                document_key=key,
                name="fixture.txt",
                text="Synthetic transaction acceptance text",
            )

        first, _ = ingest(services[0])

        def allocate(index):
            service = services[index % len(services)]
            if index % 3 == 0:
                return service.rebuild_document(principal, first.id)
            return ingest(service)

        with ThreadPoolExecutor(max_workers=8) as executor:
            results = list(executor.map(allocate, range(32)))
        versions = stores[0].list_versions(tenant, "same-document")

        def counts():
            return {
                table: databases[0].fetch_one(
                    f"SELECT COUNT(*) AS total FROM {table} WHERE tenant_id = ?",
                    (tenant,),
                )["total"]
                for table in TABLES
            }

        baseline = counts()
        nested_rejected = False
        with databases[0].document_transaction(tenant, "same-document"):
            try:
                ingest(services[0])
            except ValueError as exc:
                if "outermost" not in str(exc):
                    raise
                nested_rejected = True

        def save_then_db_error(event):
            PostgresDataPlatformStore.save_lineage(stores[0], event)
            databases[0].execute(
                "INSERT INTO document_versions SELECT * FROM document_versions WHERE id = ?",
                (first.id,),
            )

        rollback_observed = False
        with patch.object(stores[0], "save_lineage", side_effect=save_then_db_error):
            try:
                ingest(services[0], key="must-rollback")
            except Exception as exc:
                import psycopg

                if not isinstance(exc, psycopg.errors.UniqueViolation):
                    raise
                rollback_observed = True
        after_failure = counts()
        next_version, _ = ingest(services[1], key="must-rollback")
        duplicate_rejected = False
        try:
            stores[0].save_version(replace(first, id=f"conflict-{uuid4().hex}"))
        except Exception as exc:
            import psycopg

            if not isinstance(exc, psycopg.errors.UniqueViolation):
                raise
            duplicate_rejected = True
        checks = {
            "four_actual_connections": len(databases) == 4,
            "concurrent_versions_contiguous": [v.version for v in versions]
            == list(range(1, 34)),
            "no_revision_lost": len({v.id for v in versions}) == 33
            and len({v.id for v, _ in results}) == 32,
            "one_job_and_lineage_per_revision": baseline["processing_jobs"]
            == baseline["lineage_events"]
            == 33,
            "actual_db_error_rolled_back_all_tables": rollback_observed
            and baseline == after_failure,
            "nested_intake_rejected_before_dispatch": nested_rejected,
            "failed_intake_did_not_consume_revision": next_version.version == 1,
            "revision_conflict_keeps_original": duplicate_rejected
            and stores[1].get_version(tenant, first.id) == first,
        }
        return {
            "passed": all(checks.values()),
            "checks": checks,
            "allocated_revisions": len(versions),
        }
    finally:
        try:
            if databases:
                for table in (*reversed(TABLES), "data_sources"):
                    databases[0].execute(
                        f"DELETE FROM {table} WHERE tenant_id = ?", (tenant,)
                    )
        finally:
            for database in databases:
                database.close()


def verify_redis(url: str) -> dict:
    """Check actual Redis pending ownership and truly nonblocking empty reads."""
    client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=3)
    stream = f"intake-acceptance:{uuid4().hex}"
    retention_stream = stream + "-retention"
    options = {"stream": stream, "group": "acceptance", "reclaim_idle_ms": 60_000}
    try:
        original = RedisJobQueue(url, consumer="original", client=client, **options)
        receiver = RedisJobQueue(url, consumer="replacement", client=client, **options)
        ids = []
        for index in range(3):
            ids.append(
                original.enqueue(
                    ProcessingTask("synthetic", f"job-{index}", f"version-{index}")
                )
            )
            if original.receive(timeout_seconds=0).message_id != ids[-1]:
                raise RuntimeError("Unexpected new-message delivery")
        # Simulated crash/idle ages are written by Redis itself; no sleeps or fake client.
        client.xclaim(stream, "acceptance", "original", 0, ids[1:], idle=60_001)
        first = receiver.receive(timeout_seconds=0)
        pending = {
            row["message_id"]: row
            for row in client.xpending_range(stream, "acceptance", "-", "+", 10)
        }
        single_claim = pending[ids[2]]["consumer"] == "original"
        receiver.acknowledge(first)
        second = receiver.receive(timeout_seconds=0)
        receiver.acknowledge(second)
        # The first pending task stays active under its original consumer.
        client.xack(stream, "acceptance", ids[0])
        started = perf_counter()
        empty = receiver.receive(timeout_seconds=0)
        elapsed = perf_counter() - started
        checks = {
            "active_oldest_does_not_hide_stale": first.message_id == ids[1],
            "one_receive_claims_only_one": single_claim,
            "second_pending_delivered": second.message_id == ids[2],
            "all_deliveries_acknowledged": client.xpending(stream, "acceptance")[
                "pending"
            ]
            == 0,
            "empty_poll_returns_without_block_zero": empty is None and elapsed < 2,
            "default_ack_retains_stream_history": client.xlen(stream) == 3,
        }
        checks.update(verify_redis_retention(url, client, retention_stream))
        return {
            "passed": all(checks.values()),
            "checks": checks,
            "empty_poll_seconds": round(elapsed, 4),
        }
    finally:
        client.delete(stream)
        client.delete(retention_stream)
        client.close()


def verify_redis_retention(url, client, stream):
    """Prove opt-in ACK deletion preserves unseen, reclaimed and shared deliveries."""
    options = {
        "stream": stream,
        "group": "processing",
        "delete_after_ack": True,
        "client": client,
    }
    owner = RedisJobQueue(url, consumer="owner", **options)
    replacement = RedisJobQueue(url, consumer="replacement", **options)
    first = owner.enqueue(ProcessingTask("synthetic", "first-job", "first-version"))
    second = owner.enqueue(ProcessingTask("synthetic", "second-job", "second-version"))
    received = owner.receive(timeout_seconds=0)
    if received is None or received.message_id != first:
        raise RuntimeError("Unexpected retention fixture delivery")
    claimed = client.xclaim(
        stream, "processing", "replacement", 0, [first], justid=True
    )
    owner.acknowledge(received)
    pending = client.xpending_range(stream, "processing", first, first, 1)
    checks = {
        "stale_consumer_cannot_ack_or_delete_reclaimed_delivery": (
            claimed == [first]
            and len(pending) == 1
            and pending[0]["consumer"] == "replacement"
            and client.xlen(stream) == 2
        )
    }
    replacement.acknowledge(received)
    replacement.acknowledge(received)
    checks["owner_ack_prunes_only_consumed_entry_from_dedicated_stream"] = (
        not client.xrange(stream, first, first)
        and bool(client.xrange(stream, second, second))
        and client.xpending(stream, "processing")["pending"] == 0
    )
    client.xgroup_create(stream, "audit", id="0-0")
    delivered = owner.receive(timeout_seconds=0)
    if delivered is None or delivered.message_id != second:
        raise RuntimeError("Unexpected shared fixture delivery")
    owner.acknowledge(delivered)
    observer = RedisJobQueue(
        url, stream=stream, group="audit", consumer="observer", client=client
    )
    observed = observer.receive(timeout_seconds=0)
    checks["additional_group_can_read_entry_after_other_group_ack"] = (
        observed is not None
        and observed.message_id == second
        and bool(client.xrange(stream, second, second))
        and client.xpending(stream, "processing")["pending"] == 0
    )
    client.xgroup_destroy(stream, "audit")
    burst_size = 128
    for number in range(burst_size):
        owner.enqueue(
            ProcessingTask("synthetic", f"burst-{number}", f"version-{number}")
        )
    before = client.xlen(stream)
    for _ in range(burst_size):
        message = owner.receive(timeout_seconds=0)
        if message is None:
            raise RuntimeError("Unexpected missing retention burst delivery")
        owner.acknowledge(message)
    checks["opt_in_prunes_all_128_acknowledged_messages"] = (
        before == burst_size + 1
        and client.xlen(stream) == 1
        and bool(client.xrange(stream, second, second))
        and client.xpending(stream, "processing")["pending"] == 0
    )
    return checks


def _kill_fixture_session(control, database):
    process_id = database.fetch_one("SELECT pg_backend_pid() AS pid")["pid"]
    terminated = control.execute(
        "SELECT pg_terminate_backend(%s, 5000)", (process_id,)
    ).fetchone()[0]
    if not terminated:
        raise RuntimeError("PostgreSQL test session was not terminated")
    return process_id


def _verify_transaction_pinning(control, database):
    name = sql.Identifier("session_recovery_" + uuid4().hex).as_string(control)
    create = f"CREATE TABLE {name} (label TEXT NOT NULL PRIMARY KEY)"
    insert = f"INSERT INTO {name} (label) VALUES (?)"
    query = f"SELECT label FROM {name} ORDER BY label"
    control.execute(create)
    try:
        database.execute(insert, ("previously-committed",))
        transaction_failed = False
        try:
            with database.document_transaction("fixture", "transaction"):
                database.execute(insert, ("uncommitted",))
                failed_transaction_pid = _kill_fixture_session(control, database)
                database.execute(insert, ("after-transaction-loss",))
        except psycopg.OperationalError:
            transaction_failed = True
        transaction_recovered = (
            database.fetch_one("SELECT pg_backend_pid() AS pid")["pid"]
            != failed_transaction_pid
        )
        guard_failed = False
        try:
            with database.document_guard("fixture", "guard"):
                failed_guard_pid = _kill_fixture_session(control, database)
                try:
                    database.fetch_one("SELECT 1 AS alive")
                except psycopg.OperationalError:
                    # The disconnected session is now known to be closed.
                    pass
                with database.document_transaction("fixture", "guard"):
                    database.execute(insert, ("after-guard-loss",))
        except psycopg.OperationalError:
            guard_failed = True
        guard_recovered = (
            database.fetch_one("SELECT pg_backend_pid() AS pid")["pid"]
            != failed_guard_pid
        )
        return {
            "transaction_loss_surfaces_and_reopens_between_operations": transaction_failed
            and transaction_recovered,
            "guard_loss_surfaces_and_reopens_between_operations": guard_failed
            and guard_recovered,
            "uncommitted_and_unpinned_writes_absent": database.fetch_all(query)
            == [{"label": "previously-committed"}],
        }
    finally:
        control.execute(f"DROP TABLE {name}")


async def verify_session_recovery(url: str) -> dict:
    """Prove an active API can recover without replacing a pinned SQL session."""
    settings = AppSettings(
        environment="production",
        database_url=url,
        auth_mode="bearer",
        auth_secret=secrets.token_hex(32),
        cors_origins=("https://acceptance.invalid",),
        docs_enabled=False,
    )
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
    ):
        database = app.state.platform.database
        with psycopg.connect(url, autocommit=True, connect_timeout=5) as control:
            checks = {
                "readiness_before_disconnect": (
                    await client.get("/health/ready")
                ).status_code
                == 200
            }
            failed_pid = _kill_fixture_session(control, database)
            checks["readiness_surfaces_the_first_session_loss"] = (
                await client.get("/health/ready")
            ).status_code == 503
            checks["same_api_recovers_with_new_backend_pid"] = (
                await client.get("/health/ready")
            ).status_code == 200 and database.fetch_one(
                "SELECT pg_backend_pid() AS pid"
            )["pid"] != failed_pid
            checks.update(_verify_transaction_pinning(control, database))
    return {"passed": all(checks.values()), "checks": checks}


if __name__ == "__main__":
    try:
        config = json.loads(sys.stdin.readline())
        database = verify_database(config["database_url"])
        queue = verify_redis(config["redis_url"])
        recovery = asyncio.run(verify_session_recovery(config["database_url"]))
        report = {
            "scope": "real_postgresql_and_redis_intake_reliability",
            "database": database,
            "queue": queue,
            "recovery": recovery,
            "passed": database["passed"] and queue["passed"] and recovery["passed"],
        }
    except Exception as exc:  # noqa: BLE001 - credentials and provider exceptions stay private
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
