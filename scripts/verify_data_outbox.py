"""Require empty disposable PG/Redis, never production; no Docker or models.

Read JSON database_url/redis_url on stdin; secrets use only memory/child stdin.
Remove our private schema/tenant/stream, including on failure. The v2 fixture
removes later DDL there. Output booleans/counts; child emits only job/version IDs.
The test Redis server is paused for 500 ms to verify in-process network recovery;
this affects the entire server, so both supplied services must be disposable.
"""

import json
import logging
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import timedelta
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Timer
from unittest.mock import patch
from uuid import uuid4

import psycopg
import redis
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from redis.backoff import NoBackoff
from redis.retry import Retry

# Make direct execution and the killed child use this checkout, without env vars.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    SourceKind,
    utc_now,
)
from agentic_rag.data_platform.jobs import JobService
from agentic_rag.data_platform.outbox import OutboxRelay
from agentic_rag.data_platform.outbox_contracts import DispatchStatus
from agentic_rag.data_platform.queue import RedisJobQueue
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.persistence.postgres import (
    _SCHEMA_VERSION,
    PostgresDatabase,
    PostgresDataPlatformStore,
    PostgresIndexPublisher,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

TABLES = (
    "processing_outbox",
    "processing_leases",
    "index_records",
    "chunks",
    "lineage_events",
    "processing_jobs",
    "document_versions",
    "raw_objects",
    "original_uploads",
    "data_sources",
)
TEXT = "Synthetic outbox acceptance text. No external providers are required."
GROUP = "outbox-acceptance"
PG_TIMEOUTS = "-cstatement_timeout=8000 -clock_timeout=5000"


def open_queue(config, client=None):
    """Open only this run's stream; injected Redis clients own their deadlines."""
    return RedisJobQueue(
        config["redis_url"], stream=config["stream"], group=GROUP, client=client
    )


def ingest(service, config, key):
    """Persist one small synthetic document through the normal intake API."""
    return service.ingest_text(
        Principal(config["tenant"], "synthetic-owner"),
        source_id=config["source_id"],
        document_key=key,
        name="fixture.txt",
        text=TEXT,
    )


def child(config):
    """Pause at post-commit _dispatch; exit within 20 seconds if parent disappears."""
    database = PostgresDatabase(config["database_url"], connect_retries=0)
    queue = open_queue(config)
    try:
        service = DataPlatformService(
            PostgresDataPlatformStore(database),
            PostgresIndexPublisher(database),
            queue=queue,
        )

        def pause(intent):
            print(
                json.dumps({"job_id": intent.job_id, "version_id": intent.version_id}),
                flush=True,
            )
            Event().wait(20)
            raise SystemExit(2)

        with patch.object(service, "_dispatch", side_effect=pause):
            ingest(service, config, "killed-after-commit")
    finally:
        queue.close()
        database.close()


def kill_at_dispatch(config):
    """Wait at most 15 seconds for safe IDs, then kill/reap the real child."""
    command = [sys.executable, "-B", str(Path(__file__).resolve()), "--child"]
    with (
        subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as process,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        try:
            process.stdin.write(json.dumps(config) + "\n")
            process.stdin.flush()
            notice = json.loads(
                executor.submit(process.stdout.readline).result(timeout=15)
            )
            if set(notice) != {"job_id", "version_id"} or process.poll() is not None:
                raise AssertionError("Child did not reach dispatch barrier")
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
    return notice


def scalar(database, query, parameters=()):
    """Read the sole value from a PostgreSQL count/version query."""
    return next(iter(database.fetch_one(query, parameters).values()))


def exercise(config, connect, client, temporary, checks, counts):
    """Exercise committed crash recovery, duplicates, relay races and rollback."""
    tenant, stream = config["tenant"], config["stream"]
    database = connect()
    store = PostgresDataPlatformStore(database)
    service = DataPlatformService(store, PostgresIndexPublisher(database))
    # Reconstruct the exact additive v2 layout, preserving real rows.
    jobs = JobService(store)
    legacy = jobs.create(tenant, "process_document", "legacy-version")
    with store.document_transaction(tenant, "legacy-version"):
        lease = jobs.claim(tenant, legacy.id, seconds=300)
    legacy = store.get_job(tenant, legacy.id)
    with database.connection.transaction():
        for table in (
            "collection_schedules",
            "collection_checkpoints",
            "index_publications",
            "processing_outbox_archive",
            "original_uploads",
            "resource_access_events",
            "resource_grants",
            "resource_policies",
        ):
            database.execute(f"DROP TABLE {table}")
        database.execute("DROP TABLE processing_outbox")
        database.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        database.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        database.execute("DELETE FROM schema_migrations WHERE version >= 3")
    migrated = connect()
    migrated_store = PostgresDataPlatformStore(migrated)
    checks["v2_to_current_preserves_job_and_lease"] = (
        migrated_store.get_job(tenant, legacy.id) == legacy
        and migrated_store.get_lease(tenant, legacy.id) == lease
        and scalar(migrated, "SELECT MAX(version) FROM schema_migrations")
        == _SCHEMA_VERSION
        and scalar(migrated, "SELECT COUNT(*) FROM processing_outbox") == 0
    )
    config["source_id"] = service.register_source(
        Principal(tenant, "synthetic-owner"),
        name="Synthetic outbox",
        kind=SourceKind.FILE,
    ).id
    notice = kill_at_dispatch(config)
    # A fresh connection observes the child's commit and drives normal Worker recovery.
    database = connect()
    store = PostgresDataPlatformStore(database)
    queue = open_queue(config, client)
    service = DataPlatformService(store, PostgresIndexPublisher(database), queue=queue)
    worker = DataPlatformWorker(
        service,
        queue,
        consumer="acceptance",
        heartbeat_path=str(Path(temporary) / "heartbeat"),
    )

    def intent(job_id):
        return store.get_job_delivery(tenant, job_id)

    def table_counts():
        return {
            table: scalar(
                database, f"SELECT COUNT(*) FROM {table} WHERE tenant_id = ?", (tenant,)
            )
            for table in TABLES
        }

    def result(job_id):
        job = store.get_job(tenant, job_id)
        events = store.list_lineage(tenant, job.resource_id)
        chunks = store.list_chunks(tenant, job.resource_id)
        indexed = database.fetch_all(
            "SELECT * FROM index_records WHERE tenant_id = ? AND document_version_id = ? ORDER BY ordinal",
            (tenant, job.resource_id),
        )
        return (
            job.status == JobStatus.SUCCEEDED
            and job.attempt == 0
            and store.get_lease(tenant, job_id) is None
            and intent(job_id).status == DispatchStatus.DELIVERED
            and store.get_version(tenant, job.resource_id).status
            == DocumentStatus.PUBLISHED
            and len(chunks) == len(indexed) > 0
            and sum(event.event_type == "processed_and_published" for event in events)
            == 1
        )

    def drain(expected):
        received = sum(worker.run_once(timeout_seconds=0) for _ in range(expected + 1))
        return (
            received == expected
            and client.xpending(stream, GROUP)["pending"] == 0
            and client.xinfo_groups(stream)[0]["lag"] == 0
        )

    version = store.get_version(tenant, notice["version_id"])
    checks["kill_after_commit_before_enqueue"] = (
        store.get_raw_object(tenant, version.raw_object_id).content == TEXT.encode()
        and store.get_job(tenant, notice["job_id"]).status == JobStatus.QUEUED
        and intent(notice["job_id"]).status == DispatchStatus.PENDING
        and client.xlen(stream) == 0
    )
    checks["crash_worker_replays_and_acks"] = drain(1) and result(notice["job_id"])

    original_save = store.save_outbox

    def fail_save(message, delivered_only=False):
        original_save(message)
        if not delivered_only or message.status == DispatchStatus.DELIVERED:
            database.execute(
                "UPDATE processing_outbox SET delivery_attempts = -1 WHERE id = ?",
                (message.id,),
            )

    before = client.xlen(stream)
    with patch.object(
        store, "save_outbox", side_effect=partial(fail_save, delivered_only=True)
    ):
        _, duplicate_job = ingest(service, config, "uncommitted-delivery-marker")
    checks["native_enqueue_marker_rollback"] = (
        client.xlen(stream) == before + 1
        and intent(duplicate_job).status == DispatchStatus.PENDING
    )
    checks["duplicate_once_and_acked"] = (
        drain(2) and result(duplicate_job) and client.xlen(stream) == before + 2
    )

    with patch.object(service, "_dispatch"):
        _, parallel_job = ingest(service, config, "parallel-relays")
    barrier = Barrier(2, timeout=10)
    peers = [connect(), connect()]

    def dispatch(peer):
        relay = OutboxRelay(PostgresDataPlatformStore(peer), queue)
        barrier.wait()
        return relay.dispatch(tenant, intent(parallel_job).id)

    before = client.xlen(stream)
    with ThreadPoolExecutor(max_workers=2) as executor:
        accepted = list(executor.map(dispatch, peers))
    counts["parallel_dispatches"] = sum(accepted)
    checks["two_pg_connections_one_dispatch"] = (
        sum(accepted) == 1 and client.xlen(stream) == before + 1
    )
    checks["parallel_dispatch_processed_and_acked"] = drain(1) and result(parallel_job)

    before = client.xlen(stream)
    with patch.object(
        queue, "enqueue", side_effect=redis.ConnectionError("controlled enqueue outage")
    ) as fault:
        _, outage_job = ingest(service, config, "controlled-enqueue-outage")
        pending = intent(outage_job)
        queued = store.get_job(tenant, outage_job)
        checks["controlled_queue_fault_backoff"] = (
            pending.status == DispatchStatus.PENDING
            and pending.delivery_attempts == 1
            and pending.available_at > pending.created_at
            and queued.status == JobStatus.QUEUED
            and queued.attempt == 0
            and queued.error is None
            and client.xlen(stream) == before
        )
        checks["backoff_skips_probe_without_job_retry"] = (
            service._outbox.flush(now=pending.created_at) == 0
            and fault.call_count == 1
            and store.get_job(tenant, outage_job) == queued
        )
    # Advance only this intent's due time; Worker itself remains unpatched.
    store.save_outbox(replace(pending, available_at=utc_now() - timedelta(seconds=1)))
    checks["real_redis_restored_worker_replays"] = drain(1) and result(outage_job)

    # A native Redis stall triggers real socket deadlines. Keep the same worker,
    # queue and endpoint throughout recovery; only test shutdown is instrumented.
    fast_client = redis.Redis.from_url(
        config["redis_url"],
        decode_responses=True,
        socket_connect_timeout=0.1,
        socket_timeout=0.1,
        retry=Retry(NoBackoff(), 0),
    )
    fast_queue = open_queue(config, fast_client)
    loop_service = DataPlatformService(
        store, PostgresIndexPublisher(database), queue=fast_queue
    )
    loop_worker = DataPlatformWorker(
        loop_service,
        fast_queue,
        consumer="acceptance",
        heartbeat_path=str(Path(temporary) / "loop-heartbeat"),
    )
    stopped, errors = Event(), []
    original_run, original_ack = loop_worker.run_once, fast_queue.acknowledge

    def observe_network_errors():
        try:
            return original_run()
        except (redis.ConnectionError, redis.TimeoutError):
            errors.append(1)
            raise

    def ack_and_stop(message):
        original_ack(message)
        stopped.set()

    deadline = Timer(8, stopped.set)
    try:
        with patch.object(loop_service, "_dispatch"):
            _, loop_job = ingest(loop_service, config, "native-redis-pause")
        client.execute_command("CLIENT", "PAUSE", 500, "ALL")
        deadline.start()
        with (
            patch.object(loop_worker, "run_once", side_effect=observe_network_errors),
            patch.object(fast_queue, "acknowledge", side_effect=ack_and_stop),
        ):
            loop_worker.run_forever(stop_event=stopped, error_delay_seconds=0.05)
        checks["same_worker_recovers_after_native_redis_pause"] = (
            len(errors) > 0
            and intent(loop_job).delivery_attempts >= 2
            and result(loop_job)
            and client.xpending(stream, GROUP)["pending"] == 0
        )
        counts["redis_loop_network_errors"] = len(errors)
    finally:
        deadline.cancel()
        if deadline.ident is not None:
            deadline.join(timeout=1)
        fast_queue.close()

    baseline, before = table_counts(), client.xlen(stream)

    rollback = False
    with patch.object(store, "save_outbox", side_effect=fail_save):
        try:
            ingest(service, config, "rollback-outbox-write")
        except psycopg.errors.CheckViolation:
            rollback = True
    checks["outbox_database_error_rolls_back_entire_intake"] = (
        rollback and table_counts() == baseline and client.xlen(stream) == before
    )
    historical = DataPlatformService(store, PostgresIndexPublisher(database))
    version, historical_id = ingest(historical, config, "missing-historical-delivery")
    checks["historical_queued_job_had_no_intent"] = (
        intent(historical_id) is None
        and store.get_job(tenant, historical_id).status == JobStatus.QUEUED
    )
    secret = uuid4().hex
    auth = HmacBearerAuthenticator(secret)
    settings = AppSettings(
        database_url=config["database_url"],
        auth_mode="bearer",
        auth_secret=secret,
        queue_url=config["redis_url"],
        queue_stream=stream,
        queue_group=GROUP,
    )
    app = create_app(settings, business_runtime=BusinessRuntime(CapabilityExecutor([])))
    owner = {
        "Authorization": "Bearer "
        + auth.create_token(Principal(tenant, "synthetic-owner"))
    }
    reader = {
        "Authorization": "Bearer "
        + auth.create_token(Principal(tenant, "synthetic-reader"))
    }
    endpoint = f"/v1/data/jobs/{historical_id}/delivery"
    with TestClient(app) as http:
        grant = http.put(
            f"/v1/data/documents/{version.id}/permissions/synthetic-reader",
            headers=owner,
            json={"role": "reader"},
        )
        checks["reader_cannot_create_historical_intent"] = (
            grant.status_code == 204
            and http.get(endpoint, headers=reader).status_code == 200
            and http.post(endpoint, headers=reader).status_code == 403
            and intent(historical_id) is None
        )
        recovered = http.post(endpoint, headers=owner)
        replay = http.post(endpoint, headers=owner)
        checks["authorized_recovery_is_idempotent_before_worker_delivery"] = (
            recovered.status_code == replay.status_code == 202
            and recovered.json() == replay.json()
            and intent(historical_id).status == DispatchStatus.PENDING
            and client.xlen(stream) == before
            and sum(
                event.event_type == "delivery_recovery_requested"
                for event in store.list_lineage(tenant, version.id)
            )
            == 1
        )
        verify_source_backlog(
            http, config, auth, owner, version, store, intent(historical_id), checks
        )
        checks["worker_publishes_historical_job_without_incrementing_attempt"] = (
            drain(1) and result(historical_id) and client.xlen(stream) == before + 1
        )
        checks["terminal_job_cannot_create_new_delivery"] = (
            http.post(endpoint, headers=owner).status_code == 400
            and client.xlen(stream) == before + 1
        )
        source_backlog = http.get(
            f"/v1/data/sources/{config['source_id']}/delivery-backlog", headers=owner
        )
        checks["worker_completion_clears_source_backlog"] = (
            source_backlog.status_code == 200
            and source_backlog.json()
            == {
                "pending": 0,
                "ready": 0,
                "retrying": 0,
                "oldest_created_at": None,
                "next_available_at": None,
            }
        )
    counts.update(table_counts())


def verify_source_backlog(http, config, auth, owner, version, store, intent, checks):
    """Prove aggregate transport state respects both source and document ACL."""
    source = f"/v1/data/sources/{config['source_id']}"
    monitor = source + "/delivery-backlog"
    document_permission = f"/v1/data/documents/{version.id}/permissions"
    delegate = {
        "Authorization": "Bearer "
        + auth.create_token(Principal(config["tenant"], "synthetic-delegate"))
    }
    owner_visible = http.get(monitor, headers=owner)
    checks["authorized_backlog_contains_due_intent_and_timestamps"] = (
        owner_visible.status_code == 200
        and owner_visible.json()["pending"] == owner_visible.json()["ready"] == 1
        and owner_visible.json()["retrying"] == 0
        and isinstance(owner_visible.json()["oldest_created_at"], str)
        and isinstance(owner_visible.json()["next_available_at"], str)
    )
    deferred = replace(
        intent, available_at=utc_now() + timedelta(seconds=60), delivery_attempts=1
    )
    store.save_outbox(deferred)
    waiting = http.get(monitor, headers=owner)
    checks["backlog_distinguishes_future_retry_from_due_intent"] = (
        waiting.status_code == 200
        and (
            waiting.json()["pending"],
            waiting.json()["ready"],
            waiting.json()["retrying"],
        )
        == (1, 0, 1)
    )
    store.save_outbox(replace(deferred, available_at=utc_now()))
    grant_path = source + "/permissions/synthetic-delegate"
    reader = http.put(grant_path, headers=owner, json={"role": "reader"})
    checks["source_reader_cannot_read_delivery_monitor"] = (
        reader.status_code == 204
        and http.get(monitor, headers=delegate).status_code == 403
    )
    manager = http.put(grant_path, headers=owner, json={"role": "manager"})
    inherited = http.get(monitor, headers=delegate)
    disable = http.patch(
        document_permission, headers=owner, json={"inherit_from_source": False}
    )
    hidden = http.get(monitor, headers=delegate)
    grant_reader = http.put(
        document_permission + "/synthetic-delegate",
        headers=owner,
        json={"role": "reader"},
    )
    granted = http.get(monitor, headers=delegate)
    checks["aggregate_hides_private_document_until_explicit_read_grant"] = (
        manager.status_code == disable.status_code == grant_reader.status_code == 204
        and inherited.status_code == hidden.status_code == granted.status_code == 200
        and inherited.json()["pending"] == granted.json()["pending"] == 1
        and hidden.json()["pending"] == 0
        and hidden.json()["next_available_at"] is None
    )


def verify(config):
    """Require empty disposable PG with CREATE SCHEMA; fail on cleanup errors."""
    config = dict(config)
    identity = uuid4().hex
    schema = f"outbox_acceptance_{identity}"
    config.update(tenant=f"outbox-{identity}", stream=f"outbox:{identity}")
    checks = {"requires_isolated_disposable_database": True}
    counts = {}
    with ExitStack() as resources:
        admin_dsn = make_conninfo(
            config["database_url"], connect_timeout=5, options=PG_TIMEOUTS
        )
        admin = resources.enter_context(psycopg.connect(admin_dsn, autocommit=True))
        existing = admin.execute(
            "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN "
            "('pg_catalog', 'information_schema') AND schemaname NOT LIKE 'pg_toast%'"
        ).fetchone()[0]
        if existing:
            raise ValueError("Requires an empty disposable database")
        client = resources.enter_context(
            redis.Redis.from_url(
                config["redis_url"],
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=3,
                retry=Retry(NoBackoff(), 0),
            )
        )
        if client.exists(config["stream"]):
            raise ValueError("Acceptance stream already exists")
        temporary = resources.enter_context(
            TemporaryDirectory(prefix="outbox-acceptance-")
        )
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        resources.callback(
            admin.execute,
            sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)),
        )
        resources.callback(client.delete, config["stream"])
        config["database_url"] = make_conninfo(
            admin_dsn, options=f"-csearch_path={schema} {PG_TIMEOUTS}"
        )

        def connect():
            database = PostgresDatabase(config["database_url"], connect_retries=0)
            resources.callback(database.close)
            return database

        exercise(config, connect, client, temporary, checks, counts)
    checks["cleanup_completed"] = True
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "counts_before_cleanup": counts,
    }


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        configuration = json.loads(sys.stdin.readline())
        if sys.argv[1:] == ["--child"]:
            child(configuration)
            sys.exit(0)
        if sys.argv[1:]:
            raise ValueError("Configuration must be provided on stdin")
        report = verify(configuration)
    except Exception as error:  # noqa: BLE001 - never print credential-bearing exceptions
        if sys.argv[1:] == ["--child"]:
            sys.exit(1)
        report = {"passed": False, "error_counts": {type(error).__name__: 1}}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
