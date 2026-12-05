"""Native ACL acceptance against an EMPTY disposable PostgreSQL db and Redis.

Read one JSON object containing database_url/redis_url from stdin. Credentials
stay in memory: no subprocesses, argv/env injection or exception bodies. Resolve
agentic_rag normally (installed wheel or caller-owned PYTHONPATH); never force src.
Use a private schema/stream/group, SQL indexing and synthetic signed identities.
Cleanup runs on failure too; stdout contains only boolean checks and counts.
"""

import base64
import hashlib
import hmac
import json
import logging
import sys
import time
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
import redis
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo
from redis.backoff import NoBackoff
from redis.retry import Retry

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_bootstrap import bootstrap_resource_access
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import (
    DataSource,
    DocumentVersion,
    JobStatus,
    RawObject,
    SourceKind,
    utc_now,
)
from agentic_rag.data_platform.jobs import JobService
from agentic_rag.data_platform.outbox_contracts import OutboxMessage
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.persistence.postgres import (
    PostgresDatabase,
    PostgresDataPlatformStore,
    PostgresIndexPublisher,
)
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

BUSINESS_TABLES = (
    "data_sources",
    "raw_objects",
    "document_versions",
    "processing_jobs",
    "processing_outbox",
    "processing_leases",
)
ACL_TABLES = ("resource_policies", "resource_grants", "resource_access_events")
TEXT = "Synthetic private acceptance document. No external models are needed."
PG_OPTIONS = "-cstatement_timeout=8000 -clock_timeout=5000"


def require(condition):
    """Fail without resource values, credentials or response bodies, even under -O."""
    if not condition:
        raise AssertionError("Acceptance condition failed")


def rejects(error_type, operation, *args, **kwargs):
    """Recognize only the expected exception class; never stringify exceptions."""
    try:
        operation(*args, **kwargs)
    except error_type:
        return True
    return False


def snapshot(db, tables):
    """Read exact rows from fixed table names for migration/rollback comparisons."""
    return {
        table: db.fetch_all(f"SELECT * FROM {table} ORDER BY 1, 2, 3")
        for table in tables
    }


def migration_and_bootstrap(connect, tenant, checks, counts):
    """Build genuine v3 rows before upgrading; bootstrap only explicit keys."""
    db = connect()
    with db.connection.transaction():
        db.execute("DROP TABLE original_uploads")
        for table in reversed(ACL_TABLES):
            db.execute(f"DROP TABLE {table}")
        db.execute("DROP INDEX IF EXISTS idx_catalog_jobs_resource")
        db.execute("DROP INDEX IF EXISTS idx_catalog_versions_source")
        db.execute("DELETE FROM schema_migrations WHERE version >= 4")
    store = PostgresDataPlatformStore(db)
    source = DataSource("legacy-source", tenant, "Legacy", SourceKind.FILE)
    body = TEXT.encode()
    digest = hashlib.sha256(body).hexdigest()
    raw = RawObject("raw", tenant, source.id, "a.txt", "text/plain", body, digest)
    version = DocumentVersion(
        "version", tenant, source.id, raw.id, "legacy", 1, raw.name, raw.content_type
    )
    unselected = replace(
        version, id="unselected-version", document_key="unselected-key"
    )
    with store.document_transaction(tenant, version.document_key):
        store.save_source(source)
        store.save_raw_object(raw)
        store.save_version(version)
        store.save_version(unselected)
        jobs = JobService(store)
        job = jobs.create(tenant, "process_document", version.id)
        jobs.claim(tenant, job.id, seconds=3600)
        message = OutboxMessage(
            "legacy-outbox", tenant, job.id, version.id, job.operation, job.attempt
        )
        store.save_outbox(replace(message, available_at=utc_now() + timedelta(days=1)))
    before = snapshot(db, BUSINESS_TABLES)
    require(all(before.values()))
    db.close()
    db = connect()
    store = PostgresDataPlatformStore(db)
    require(snapshot(db, BUSINESS_TABLES) == before)
    require(
        db.fetch_one("SELECT MAX(version) AS version FROM schema_migrations")["version"]
        == 6
    )
    require(not any(snapshot(db, ACL_TABLES).values()))
    checks["v3_to_v4_preserves_six_real_row_types"] = True
    service = DataPlatformService(store, PostgresIndexPublisher(db))
    owner = Principal(tenant, "owner")
    for operation, resource_id in (
        (service.get_source, source.id),
        (service.get_version, version.id),
        (service.get_job, job.id),
        (service.get_delivery, job.id),
        (service.get_lineage, version.id),
    ):
        require(rejects(PermissionError, operation, owner, resource_id))
    checks["legacy_default_deny"] = True
    selection = {
        "tenant_id": tenant,
        "source_id": source.id,
        "owner_id": "owner",
        "operator_id": "offline-operator",
        "document_keys": (version.document_key,),
    }
    empty = snapshot(db, ACL_TABLES)
    plan = bootstrap_resource_access(store, **selection, apply=False)
    require(
        not plan["applied"]
        and plan["selected_resources"] == plan["missing_policies"] == 2
    )
    require(snapshot(db, ACL_TABLES) == empty)
    require(
        bootstrap_resource_access(store, **selection, apply=True)
        == {**plan, "applied": True}
    )
    policies = snapshot(db, ACL_TABLES)
    require(
        bootstrap_resource_access(store, **selection, apply=True)["missing_policies"]
        == 0
    )
    require(
        rejects(
            ValueError,
            bootstrap_resource_access,
            store,
            **{**selection, "owner_id": "peer"},
            apply=True,
        )
    )
    require(snapshot(db, ACL_TABLES) == policies)
    require(snapshot(db, BUSINESS_TABLES) == before)
    require(service.get_version(owner, version.id) == version)
    require(rejects(PermissionError, service.get_version, owner, unselected.id))
    require(len(policies["resource_policies"]) == 2)
    require(
        len(policies["resource_access_events"]) == 2
        and all(
            event["action"] == "bootstrap"
            and event["actor_id"] == "offline-operator"
            and event["subject_id"] == "owner"
            for event in policies["resource_access_events"]
        )
    )
    checks["explicit_bootstrap_dry_run_apply_audit_immutable_owner"] = True
    counts["migration_preserved_rows"] = sum(map(len, before.values()))


def signed_headers(secret, tenant, user, **claims):
    """Independently sign synthetic bearer claims; reserved flags remain untrusted."""

    def encode(content):
        return base64.urlsafe_b64encode(content).decode().rstrip("=")

    payload = encode(
        json.dumps(
            dict(tenant_id=tenant, user_id=user, exp=int(time.time()) + 3600, **claims)
        ).encode()
    )
    signature = encode(hmac.digest(secret.encode(), payload.encode(), "sha256"))
    return {"Authorization": f"Bearer {payload}.{signature}"}


@contextmanager
def api_session(settings):
    """Open the normal app and lifespan; every restart constructs fresh PG state."""
    app = create_app(settings, business_runtime=BusinessRuntime(CapabilityExecutor([])))
    with TestClient(app) as client:
        yield app.state.platform, client


def exercise_api(settings, tenant, client_redis, temporary, checks, counts):
    """Exercise signed ASGI ACLs, two real app restarts and server-owned Worker."""
    identities = {
        user: signed_headers(settings.auth_secret, tenant, user)
        for user in ("owner", "peer")
    }
    identities["other"] = signed_headers(
        settings.auth_secret, tenant + "-other", "owner"
    )
    identities["forged"] = {
        **signed_headers(
            settings.auth_secret, tenant, "worker:acceptance", is_system=True
        ),
        "X-System": "true",
        "X-User-ID": "owner",
        "X-Tenant-ID": tenant,
    }

    def call(method, path, user="owner", expected=200, body=None):
        response = client.request(method, path, headers=identities[user], json=body)
        require(response.status_code == expected)
        counts["http_assertions"] = counts.get("http_assertions", 0) + 1
        return response.json() if response.content else None

    def grant(path, role, user="owner", subject="peer", expected=204):
        return call(
            "PUT", path + "/permissions/" + subject, user, expected, body={"role": role}
        )

    with api_session(settings) as (state, client):
        db = state.database
        store = PostgresDataPlatformStore(db)
        require(isinstance(state.data_service._publisher, PostgresIndexPublisher))
        spoof = {
            "owner_id": "peer",
            "is_system": True,
            "permissions": {"peer": "manager"},
        }
        source = call(
            "POST",
            "/v1/data/sources",
            expected=201,
            body={"name": "Private", "kind": "file", "metadata": spoof},
        )
        source_url = f"/v1/data/sources/{source['id']}"
        payload = {
            "source_id": source["id"],
            "document_key": "api-key",
            "name": "fixture.txt",
            "text": TEXT,
            "metadata": spoof,
        }
        intake = call("POST", "/v1/data/documents/text", expected=202, body=payload)
        doc_url = f"/v1/data/documents/{intake['version']['id']}"
        job_url = f"/v1/data/jobs/{intake['job_id']}"
        reads = (doc_url, job_url, job_url + "/delivery", doc_url + "/lineage")
        writes = (
            ("POST", doc_url + "/process", {"job_id": intake["job_id"]}),
            ("POST", doc_url + "/rebuild", None),
            ("DELETE", doc_url, None),
            ("POST", job_url + "/retry", None),
        )
        before = snapshot(db, BUSINESS_TABLES)
        require((client.get(doc_url)).status_code == 401)
        require(
            (
                client.get(doc_url, headers={"Authorization": "Bearer invalid"})
            ).status_code
            == 401
        )
        for user in ("peer", "other", "forged"):
            require(call("GET", "/v1/data/sources", user) == [])
            for path in (*reads, source_url + "/permissions", doc_url + "/permissions"):
                call("GET", path, user, 403)
            for method, path, body in writes:
                call(method, path, user, 403, body=body)
        require(snapshot(db, BUSINESS_TABLES) == before)
        checks["signed_identity_default_deny_cross_tenant_and_forged_system"] = True
        for invalid_payload in (
            {"role": "reader", "owner_id": "peer"},
            {"role": "owner"},
            {"role": "manager", "metadata": spoof},
        ):
            call(
                "PUT",
                source_url + "/permissions/peer",
                expected=422,
                body=invalid_payload,
            )
        grant(source_url, "manager", "peer", expected=403)
        for path in (source_url, doc_url):
            require(
                (call("GET", path + "/permissions"))["policy"]["owner_id"] == "owner"
            )
        checks["owner_immutable_and_put_metadata_cannot_escalate"] = True
        grant(source_url, "reader")
        for path in reads:
            call("GET", path, "peer")
        require("cleaned_text" not in call("GET", doc_url, "peer"))
        for method, path, body in writes:
            call(method, path, "peer", 403, body=body)
        call("POST", "/v1/data/documents/text", "peer", 403, body=payload)
        call("GET", doc_url + "/permissions", "peer", 403)
        grant(doc_url, "manager", "peer", expected=403)
        call(
            "PATCH",
            doc_url + "/permissions",
            "peer",
            403,
            body={"inherit_from_source": False},
        )
        require(snapshot(db, BUSINESS_TABLES) == before)
        checks["reader_read_only"] = True
        grant(source_url, "editor")
        call("POST", doc_url + "/process", "peer", body={"job_id": intake["job_id"]})
        rebuilt = call("POST", doc_url + "/rebuild", "peer", 202)
        accepted = call(
            "POST",
            "/v1/data/documents/text",
            "peer",
            202,
            body={**payload, "document_key": "accepted-after-revoke"},
        )
        accepted_url = f"/v1/data/documents/{accepted['version']['id']}"
        grant(source_url, "manager", "peer", expected=403)
        call(
            "PATCH",
            doc_url + "/permissions",
            "peer",
            403,
            body={"inherit_from_source": False},
        )
        require(
            store.get_resource_policy(
                tenant, "document", "accepted-after-revoke"
            ).owner_id
            == "owner"
        )
        checks["editor_processes_rebuilds_and_inherits_owner_without_management"] = True
        grant(source_url, "manager")
        call("GET", source_url + "/permissions", "peer")
        grant(doc_url, "reader", "peer", subject="third")
        call("DELETE", doc_url + "/permissions/third", "peer", 204)
        for path in (source_url, doc_url):
            grant(path, "reader", "peer", subject="owner", expected=403)
            call("DELETE", path + "/permissions/owner", "peer", 403)
        call(
            "PATCH",
            doc_url + "/permissions",
            "peer",
            204,
            body={"inherit_from_source": False},
        )
        call("GET", doc_url, "peer", 403)
        grant(doc_url, "reader")
        call("DELETE", source_url + "/permissions/peer", expected=204)
        call("GET", doc_url, "peer")
        grant(source_url, "reader")
        call("DELETE", doc_url + "/permissions/peer", expected=204)
        checks["manager_and_explicit_document_grant"] = True

        # A real PG constraint rejects the audit INSERT after the grant write.
        db.execute(
            "ALTER TABLE resource_access_events ADD CONSTRAINT acceptance_audit "
            "CHECK (subject_id IS DISTINCT FROM 'rollback-peer')"
        )
        before_acl = snapshot(db, ACL_TABLES)
        access = state.data_service.access
        resource = store.get_source(tenant, source["id"])
        try:
            require(
                rejects(
                    psycopg.errors.CheckViolation,
                    access.grant,
                    Principal(tenant, "owner"),
                    resource,
                    "rollback-peer",
                    AccessRole.MANAGER,
                )
            )
            require(snapshot(db, ACL_TABLES) == before_acl)
            require(access.role(Principal(tenant, "rollback-peer"), resource) is None)
        finally:
            db.execute(
                "ALTER TABLE resource_access_events DROP CONSTRAINT acceptance_audit"
            )
        counts["native_check_violations"] = 1
        checks["native_audit_check_rolls_back_grant_and_event"] = True

    with api_session(settings) as (state, client):
        call("GET", doc_url, "peer", 403)
        call("GET", accepted_url, "peer")
        call("DELETE", source_url + "/permissions/peer", expected=204)
        checks["inheritance_disabled_survives_restart"] = True
    with api_session(settings) as (state, client):
        for path in (*reads, accepted_url, f"/v1/data/jobs/{accepted['job_id']}"):
            call("GET", path, "peer", 403)
        checks["source_revocation_survives_restart"] = True
        worker = DataPlatformWorker(
            state.data_service,
            state.queue,
            consumer="acceptance",
            heartbeat_path=str(Path(temporary) / "heartbeat"),
        )
        received = 0
        for _ in range(8):
            if not worker.run_once(timeout_seconds=0):
                break
            received += 1
        require(
            received == 3
            and client_redis.xpending(settings.queue_stream, settings.queue_group)[
                "pending"
            ]
            == 0
        )
        require(client_redis.xinfo_groups(settings.queue_stream)[0]["lag"] == 0)
        for item in (intake, rebuilt, accepted):
            require(
                (call("GET", f"/v1/data/jobs/{item['job_id']}"))["status"]
                == JobStatus.SUCCEEDED
            )
        db = state.database
        chunks = db.fetch_all(
            "SELECT id FROM chunks WHERE document_version_id = ?",
            (accepted["version"]["id"],),
        )
        indexed = db.fetch_all(
            "SELECT chunk_id AS id FROM index_records WHERE document_version_id = ?",
            (accepted["version"]["id"],),
        )
        require(
            chunks
            and sorted(row["id"] for row in chunks)
            == sorted(row["id"] for row in indexed)
        )
        for path in (accepted_url, f"/v1/data/jobs/{accepted['job_id']}"):
            call("GET", path, "peer", 403)
        checks["real_worker_completes_revoked_submitter_task_with_sql_index"] = True
        events = db.fetch_all("SELECT * FROM resource_access_events")
        fields = {
            "id",
            "tenant_id",
            "kind",
            "resource_id",
            "actor_id",
            "action",
            "subject_id",
            "role",
            "inherit_from_source",
            "created_at",
        }
        require(
            events
            and all(
                set(event) == fields
                and all(
                    type(value) in (str, int, type(None)) for value in event.values()
                )
                and event["action"]
                in {"created", "bootstrap", "grant", "revoke", "inheritance"}
                and event["role"] in (None, "reader", "editor", "manager")
                for event in events
            )
        )
        audit_json = json.dumps(events)
        private_values = (
            TEXT,
            settings.auth_secret,
            settings.database_url,
            settings.queue_url,
        )
        require(all(value not in audit_json for value in private_values))
        checks["audit_contains_only_safe_fields_and_types"] = True
        counts.update(
            worker_messages=received,
            sql_index_chunks=len(indexed),
            audit_events=len(events),
        )


def verify(config, checks, counts):
    """Require empty PG; remove only this run's private schema and Redis stream."""
    identity = uuid4().hex
    schema, stream, group = (
        f"access_acceptance_{identity}",
        f"access:{identity}",
        f"access-{identity}",
    )
    with ExitStack() as resources:
        admin_dsn = make_conninfo(
            config["database_url"], connect_timeout=5, options=PG_OPTIONS
        )
        admin = resources.enter_context(psycopg.connect(admin_dsn, autocommit=True))
        require(
            admin.execute(
                "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN "
                "('pg_catalog', 'information_schema') AND schemaname NOT LIKE 'pg_toast%'"
            ).fetchone()[0]
            == 0
        )
        client = resources.enter_context(
            redis.Redis.from_url(
                config["redis_url"],
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=3,
                retry=Retry(NoBackoff(), 0),
            )
        )
        require(client.ping() and not client.exists(stream))
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def cleanup():
            try:
                client.delete(stream)
                checks["stream_cleaned"] = not bool(client.exists(stream))
            finally:
                admin.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )
                checks["schema_cleaned"] = (
                    admin.execute(
                        "SELECT count(*) FROM pg_namespace WHERE nspname = %s",
                        (schema,),
                    ).fetchone()[0]
                    == 0
                )

        resources.callback(cleanup)
        dsn = make_conninfo(admin_dsn, options=f"-csearch_path={schema} {PG_OPTIONS}")

        def connect():
            db = PostgresDatabase(dsn, connect_retries=0)
            resources.callback(db.close)
            return db

        tenant = f"access-{identity}"
        migration_and_bootstrap(connect, tenant, checks, counts)
        settings = AppSettings(
            database_url=dsn,
            database_connect_retries=0,
            auth_mode="bearer",
            auth_secret=uuid4().hex,
            queue_url=config["redis_url"],
            queue_stream=stream,
            queue_group=group,
        )
        with TemporaryDirectory(prefix="access-acceptance-") as temporary:
            exercise_api(settings, tenant, client, temporary, checks, counts)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    checks, counts = {}, {}
    try:
        require(not sys.argv[1:])
        verify(json.loads(sys.stdin.readline()), checks, counts)
    except Exception as error:  # noqa: BLE001 - output only safe exception class counts
        checks["completed"] = False
        counts[type(error).__name__] = 1
    else:
        checks["completed"] = True
    report = {"passed": all(checks.values()), "checks": checks, "counts": counts}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
