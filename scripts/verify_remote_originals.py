"""Native remote-original acceptance; SQL index, NOT PipesHub/rag_search E2E.

stdin JSON: database_url,redis_url,endpoint,bucket,access_key_id,secret_access_key,
region. Requires an EMPTY disposable PG database, Redis Streams and an existing
dedicated, unversioned S3 test bucket. No argv, environment credential injection,
Docker, downloads or provider mocks. Resolve agentic_rag normally; caller selects
the source tree or installed wheel. HTTP uses the actual ASGI app, not TCP/TLS.

Fresh app/worker compositions verify real S3/PG/Redis operations. Faults use a
native PG CHECK and a spawned os._exit after real PUT. GC receives explicit
future timestamps to exercise due/recheck paths without waiting a day. Finally
removes only the random schema, stream and this run's S3 prefix (including gate
probes); never drops the bucket/database. stdout values are bool/count only.
Pass --network-partition to cut TCP to loopback HTTP S3 and Redis fixtures and
restore S3 before Redis. Remote index/embedding, production load and host crashes
are outside this verifier.
"""

import asyncio
import json
import logging
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import psycopg
import redis
from acceptance_network import LocalTcpLink
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from redis.backoff import NoBackoff
from redis.retry import Retry
from remote_original_faults import CONTENT, exercise_faults, read_original, require

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import DocumentStatus, JobStatus, utc_now
from agentic_rag.data_platform.object_storage import (
    S3ObjectStore,
    S3ObjectStoreConfig,
)
from agentic_rag.data_platform.original_contracts import OriginalStatus
from agentic_rag.data_platform.outbox_contracts import DispatchStatus
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.persistence.postgres import (
    PostgresDataPlatformStore,
    PostgresIndexPublisher,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

PG_OPTIONS = "-cstatement_timeout=8000 -clock_timeout=5000"


@contextmanager
def api_session(settings):
    """Build the native configured S3 adapter/gate and close every owned resource."""
    app = create_app(settings, business_runtime=BusinessRuntime(CapabilityExecutor([])))
    with TestClient(app) as client:
        yield app.state.platform, client


def observe(backend):
    """Count actual SDK calls, without replacing the provider or adapter methods.

    Registered after startup's compatibility probe; rebuild must issue zero PUTs.
    Both normal app instances own separate SDK clients and run their own gate.
    """
    calls = {"put": 0, "get": 0}
    for operation, key in (("PutObject", "put"), ("GetObject", "get")):

        def record(key=key, **kwargs):
            calls[key] += 1

        backend._client.meta.events.register(f"before-call.s3.{operation}", record)
    return calls


def run_worker(state, temporary, consumer, intake, checks, counts):
    """Consume a real stream task, then inspect durable parsing/cleaning/SQL rows."""
    worker = DataPlatformWorker(
        state.data_service,
        state.queue,
        consumer=consumer,
        heartbeat_path=str(Path(temporary) / consumer),
    )
    require(worker.run_once(timeout_seconds=0))
    counts["worker_messages"] = counts.get("worker_messages", 0) + 1
    service, db = state.data_service, state.database
    owner = Principal(intake["version"]["tenant_id"], "owner")
    job = service.get_job(owner, intake["job_id"])
    version = service.get_version(owner, intake["version"]["id"])
    require(job.status == "succeeded" and version.status == "published")
    require(version.cleaning_report["status"] == "passed")
    require(
        "[REDACTED_EMAIL]" in version.cleaned_text
        and "synthetic.reader@example.invalid" not in version.cleaned_text
        and "  " not in version.cleaned_text
    )
    raw = PostgresDataPlatformStore(db).get_raw_object(
        owner.tenant_id, version.raw_object_id
    )
    require(
        raw.content == b""
        and version.metadata["parsing"]["source_sha256"] == raw.sha256
    )
    chunks = db.fetch_all(
        "SELECT id, text FROM chunks WHERE document_version_id = ? ORDER BY ordinal",
        (version.id,),
    )
    indexed = db.fetch_all(
        "SELECT chunk_id AS id, text FROM index_records "
        "WHERE document_version_id = ? ORDER BY ordinal",
        (version.id,),
    )
    require(chunks and chunks == indexed and chunks[0]["text"] == version.cleaned_text)
    require(
        any(
            item.event_type == "processed_and_published"
            for item in service.get_lineage(owner, version.id)
        )
    )
    counts["sql_index_chunks"] = counts.get("sql_index_chunks", 0) + len(indexed)
    checks[consumer + "_parsed_cleaned_sql_indexed"] = True


def exercise_api(settings, tenant, queue_client, temporary, checks, counts):
    """Upload bytes over authenticated HTTP, then restart both app and Worker."""
    signer = HmacBearerAuthenticator(settings.auth_secret)
    headers = {
        user: {
            "Authorization": "Bearer " + signer.create_token(Principal(tenant, user))
        }
        for user in ("owner", "peer", "reader", "editor", "manager")
    }
    headers["other"] = {
        "Authorization": "Bearer "
        + signer.create_token(Principal(tenant + "-other", "owner"))
    }

    def call(method, path, user="owner", expected=200, **kwargs):
        response = client.request(method, path, headers=headers[user], **kwargs)
        require(response.status_code == expected)
        counts["http_assertions"] = counts.get("http_assertions", 0) + 1
        return response.json() if response.content else None

    checks["native_app_startup_gate"] = False
    with api_session(settings) as (state, client):
        checks["native_app_startup_gate"] = True
        require(
            isinstance(state.data_service.originals.backend, S3ObjectStore)
            and isinstance(state.data_service._publisher, PostgresIndexPublisher)
        )
        calls = observe(state.data_service.originals.backend)
        source = call(
            "POST",
            "/v1/data/sources",
            expected=201,
            json={"name": "Remote acceptance", "kind": "file"},
        )
        # Use the byte endpoint, not the text JSON shortcut or service intake.
        response = client.post(
            "/v1/data/documents/file",
            params={
                "source_id": source["id"],
                "document_key": "native-file",
                "name": "fixture.txt",
            },
            content=CONTENT,
            headers={**headers["owner"], "Content-Type": "text/plain"},
        )
        require(response.status_code == 202)
        counts["http_assertions"] += 1
        intake = response.json()
        raw_id = intake["version"]["raw_object_id"]
        store = PostgresDataPlatformStore(state.database)
        upload = store.get_original_upload(tenant, raw_id)
        require(upload.status == OriginalStatus.COMMITTED and calls["put"] == 1)
        require(
            store.get_raw_object(tenant, raw_id).content == b""
            and read_original(state.data_service.originals.backend, tenant, upload)
            == CONTENT
        )
        checks["http_202_committed_remote_bytes_empty_pg_content"] = True
        path = f"/v1/data/uploads/{raw_id}"
        for user, role in (
            ("reader", "reader"),
            ("editor", "editor"),
            ("manager", "manager"),
        ):
            call(
                "PUT",
                f"/v1/data/sources/{source['id']}/permissions/{user}",
                expected=204,
                json={"role": role},
            )
        for user in ("peer", "reader", "editor"):
            call("GET", path, user, 403)
        call("GET", path, "other", 404)
        call("GET", "/v1/data/uploads/unknown", expected=404)
        for user in ("owner", "manager"):
            status = call("GET", path, user)
            require(
                status["status"] == "committed"
                and "object_key" not in status
                and upload.object_key not in json.dumps(status)
                and settings.original_s3.secret_access_key not in json.dumps(status)
            )
        checks["manager_only_upload_status_no_object_key"] = True
        previous_reads = calls["get"]
        run_worker(state, temporary, "first_worker", intake, checks, counts)
        require(calls["get"] > previous_reads and calls["put"] == 1)
        require(
            queue_client.xpending(settings.queue_stream, settings.queue_group)[
                "pending"
            ]
            == 0
        )
        checks["first_worker_read_real_s3_and_acknowledged"] = True

    restarted = replace(settings, queue_consumer="restart-worker")
    with api_session(restarted) as (state, client):
        backend, db = state.data_service.originals.backend, state.database
        calls = observe(backend)
        require(
            call("GET", f"/v1/data/documents/{intake['version']['id']}")["status"]
            == "published"
        )
        rebuilt = call(
            "POST",
            f"/v1/data/documents/{intake['version']['id']}/rebuild",
            expected=202,
        )
        require(
            rebuilt["version"]["raw_object_id"] == raw_id
            and rebuilt["version"]["version"] == intake["version"]["version"] + 1
        )
        run_worker(state, temporary, "restarted_worker", rebuilt, checks, counts)
        require(calls["put"] == 0 and calls["get"] >= 1)
        require(
            db.fetch_one("SELECT COUNT(*) AS total FROM raw_objects")["total"] == 1
            and db.fetch_one("SELECT COUNT(*) AS total FROM original_uploads")["total"]
            == 1
        )
        checks["restart_rebuild_same_raw_zero_real_puts"] = True
        for item in (intake, rebuilt):
            call("DELETE", f"/v1/data/documents/{item['version']['id']}", expected=204)
            require(
                call("GET", f"/v1/data/documents/{item['version']['id']}")["status"]
                == "deleted"
            )
        require(
            db.fetch_one("SELECT COUNT(*) AS total FROM index_records")["total"] == 0
        )
        require(
            state.data_service.originals.collect(
                now=upload.cleanup_at + timedelta(days=2), limit=10
            )
            == 0
        )
        require(read_original(backend, tenant, upload) == CONTENT)
        require(
            PostgresDataPlatformStore(db).get_original_upload(tenant, raw_id).status
            == OriginalStatus.COMMITTED
        )
        checks["soft_delete_retains_committed_original"] = True
        exercise_faults(state, tenant, source["id"], settings, checks, counts)
        # DELETE records also travel over the real stream; duplicate handling must ACK.
        worker = DataPlatformWorker(
            state.data_service,
            state.queue,
            consumer="drain",
            heartbeat_path=str(Path(temporary) / "drain"),
        )
        for _ in range(8):
            if not worker.run_once(timeout_seconds=0):
                break
            counts["worker_messages"] += 1
        require(
            queue_client.xpending(settings.queue_stream, settings.queue_group)[
                "pending"
            ]
            == 0
        )
        require(queue_client.xinfo_groups(settings.queue_stream)[0]["lag"] == 0)
        checks["real_stream_drained_after_restart"] = True


async def exercise_network_partition(
    settings, tenant, temporary, queue_client, checks, counts
):
    """Cut both links and prove publication waits for the persisted queue intent."""
    s3_link = LocalTcpLink(settings.original_s3.endpoint)
    queue_link = LocalTcpLink(settings.queue_url)
    require(s3_link.target.scheme == "http" and queue_link.target.scheme == "redis")
    auth = HmacBearerAuthenticator(settings.auth_secret)
    owner = Principal(tenant, "owner")
    headers = {"Authorization": "Bearer " + auth.create_token(owner)}
    initial_stream_length = queue_client.xlen(settings.queue_stream)
    async with s3_link, queue_link:
        configured = replace(
            settings,
            original_s3=replace(settings.original_s3, endpoint=s3_link.url),
            queue_url=queue_link.url,
        )
        app = await asyncio.to_thread(
            create_app,
            configured,
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            source = await client.post(
                "/v1/data/sources",
                headers=headers,
                json={"name": "S3 partition fixture", "kind": "file"},
            )
            require(source.status_code == 201)
            params = {
                "source_id": source.json()["id"],
                "document_key": "s3-partition",
                "name": "partition.txt",
            }
            upload_headers = {**headers, "Content-Type": "text/plain"}
            s3_link.disconnect()
            queue_link.disconnect()
            checks["redis_partition_marks_api_unready"] = (
                await client.get("/health/ready")
            ).status_code == 503
            failed = await client.post(
                "/v1/data/documents/file",
                headers=upload_headers,
                params=params,
                content=CONTENT,
            )
            require(failed.status_code == 503)
            failed_upload = await client.get(
                f"/v1/data/uploads/{failed.json()['upload_id']}", headers=headers
            )
            require(failed_upload.status_code == 200)
            state = app.state.platform
            checks["s3_partition_retains_failed_reservation_without_new_job"] = (
                failed_upload.json()["status"] == "pending"
                and state.database.fetch_one(
                    "SELECT COUNT(*) AS total FROM processing_jobs WHERE tenant_id = ?",
                    (tenant,),
                )["total"]
                == 0
                and state.database.fetch_one(
                    "SELECT COUNT(*) AS total FROM document_versions WHERE tenant_id = ?",
                    (tenant,),
                )["total"]
                == 0
            )
            s3_link.reconnect()
            retried = await client.post(
                "/v1/data/documents/file",
                headers=upload_headers,
                params=params,
                content=CONTENT,
            )
            require(retried.status_code == 202)
            intake = retried.json()
            raw_id = intake["version"]["raw_object_id"]
            original = await asyncio.to_thread(
                state.data_service.originals.resolve, tenant, raw_id
            )
            checks["same_api_recovers_s3_and_preserves_original"] = (
                intake["version"]["version"] == 1 and original.content == CONTENT
            )
            job_id = intake["job_id"]
            pending = state.data_service.get_delivery(owner, job_id)
            require(pending is not None)
            checks["s3_recovers_first_and_redis_outbox_keeps_draft"] = (
                pending.status == DispatchStatus.PENDING
                and pending.delivery_attempts == 1
                and state.data_service.get_job(owner, job_id).status == JobStatus.QUEUED
                and state.data_service.get_version(
                    owner, intake["version"]["id"]
                ).status
                == DocumentStatus.DRAFT
                and queue_client.xlen(settings.queue_stream) == initial_stream_length
            )
            queue_link.reconnect()
            checks["readiness_recovers_after_both_links"] = (
                await client.get("/health/ready")
            ).status_code == 200
            delay = (pending.available_at - utc_now()).total_seconds()
            require(delay <= 2)
            await asyncio.sleep(max(delay, 0) + 0.02)
            await asyncio.to_thread(
                run_worker,
                state,
                temporary,
                "redis_after_s3_partition",
                intake,
                checks,
                counts,
            )
            checks["restored_redis_delivers_and_acks_exactly_once"] = (
                queue_client.xlen(settings.queue_stream) == initial_stream_length + 1
                and queue_client.xpending(settings.queue_stream, settings.queue_group)[
                    "pending"
                ]
                == 0
                and state.data_service.get_delivery(owner, job_id).status
                == DispatchStatus.DELIVERED
                and state.data_service.get_job(owner, job_id).attempt == 0
            )


def verify(config, checks, counts, *, network_partition=False):
    """Use only caller-provided servers; isolate and clean this run on failure too."""
    required = {
        "database_url",
        "redis_url",
        "endpoint",
        "bucket",
        "access_key_id",
        "secret_access_key",
        "region",
    }
    require(
        isinstance(config, dict)
        and set(config) == required
        and all(isinstance(value, str) and value.strip() for value in config.values())
    )
    identity = uuid4().hex
    schema, stream, group = (
        f"remote_originals_{identity}",
        f"originals:{identity}",
        f"originals-{identity}",
    )
    tenant, prefix = f"originals-{identity}", f"verify-originals/{identity}"
    s3 = S3ObjectStoreConfig(
        **{key: config[key] for key in required - {"database_url", "redis_url"}},
        store_id=f"acceptance-{identity}",
        prefix=prefix,
    )
    with ExitStack() as resources:
        admin_dsn = make_conninfo(
            config["database_url"], connect_timeout=5, options=PG_OPTIONS
        )
        admin = resources.enter_context(psycopg.connect(admin_dsn, autocommit=True))
        require(
            admin.execute(
                "SELECT COUNT(*) FROM pg_tables WHERE schemaname NOT IN "
                "('pg_catalog', 'information_schema') AND schemaname NOT LIKE 'pg_toast%'"
            ).fetchone()[0]
            == 0
        )
        queue_client = resources.enter_context(
            redis.Redis.from_url(
                config["redis_url"],
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=3,
                retry=Retry(NoBackoff(), 0),
            )
        )
        require(queue_client.ping() and not queue_client.exists(stream))
        cleaner = S3ObjectStore(**asdict(s3))
        resources.callback(cleaner.close)
        sdk = cleaner._client
        require(
            sdk.get_bucket_versioning(Bucket=s3.bucket).get("Status")
            not in {"Enabled", "Suspended"}
        )
        require(
            not sdk.list_objects_v2(
                Bucket=s3.bucket, Prefix=prefix + "/", MaxKeys=1
            ).get("Contents")
        )
        schema_owned = False

        def cleanup():
            for name, operation in (
                ("s3_prefix_cleaned", clean_s3),
                ("stream_cleaned", clean_stream),
                ("schema_cleaned", clean_schema),
            ):
                checks[name] = False
                try:
                    operation()
                except Exception:  # noqa: BLE001 - attempt all three, no raw diagnostics
                    counts["cleanup_failures"] = counts.get("cleanup_failures", 0) + 1
                else:
                    checks[name] = True

        def clean_s3():
            deleted = 0
            for page in sdk.get_paginator("list_objects_v2").paginate(
                Bucket=s3.bucket, Prefix=prefix + "/"
            ):
                for item in page.get("Contents", []):
                    require(item["Key"].startswith(prefix + "/"))
                    sdk.delete_object(Bucket=s3.bucket, Key=item["Key"])
                    deleted += 1
            require(
                not sdk.list_objects_v2(
                    Bucket=s3.bucket, Prefix=prefix + "/", MaxKeys=1
                ).get("Contents")
            )
            counts["cleanup_s3_objects"] = deleted

        def clean_stream():
            queue_client.delete(stream)
            require(not queue_client.exists(stream))

        def clean_schema():
            if schema_owned:
                admin.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )
                require(
                    admin.execute(
                        "SELECT COUNT(*) FROM pg_namespace WHERE nspname = %s",
                        (schema,),
                    ).fetchone()[0]
                    == 0
                )

        resources.callback(cleanup)
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        schema_owned = True
        settings = AppSettings(
            database_url=make_conninfo(
                admin_dsn, options=f"-csearch_path={schema} {PG_OPTIONS}"
            ),
            database_connect_retries=0,
            auth_mode="bearer",
            auth_secret=uuid4().hex,
            queue_url=config["redis_url"],
            queue_stream=stream,
            queue_group=group,
            queue_consumer="first-worker",
            original_s3=s3,
        )
        with TemporaryDirectory(prefix="remote-originals-") as temporary:
            exercise_api(settings, tenant, queue_client, temporary, checks, counts)
            if network_partition:
                asyncio.run(
                    exercise_network_partition(
                        settings,
                        tenant + "-wire",
                        temporary,
                        queue_client,
                        checks,
                        counts,
                    )
                )


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    checks, counts = {}, {}
    try:
        require(sys.argv[1:] in ([], ["--network-partition"]))
        verify(
            json.loads(sys.stdin.readline(131073)),
            checks,
            counts,
            network_partition=bool(sys.argv[1:]),
        )
    except Exception:  # noqa: BLE001 - safe bool/count output, never exception text
        checks["completed"] = False
        counts["failures"] = 1
    else:
        checks["completed"] = True
    report = {"passed": all(checks.values()), "checks": checks, "counts": counts}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
