"""Native catalog/quality acceptance on EMPTY disposable PostgreSQL and Redis.

Read database_url/redis_url on stdin. Never print credentials, raw text, SQL
errors or response bodies. Use signed identities, real ASGI, PG/Redis and SQL
indexing; not PipesHub, semantic retrieval or production load. Cleanup removes
only this run's random schema and stream even on failure. No service creation.
"""

import json
import logging
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
import redis
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import JobStatus, SourceKind
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.persistence.postgres import (
    PostgresDatabase,
    PostgresDataPlatformStore,
    PostgresIndexPublisher,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

OPTIONS = "-cstatement_timeout=8000 -clock_timeout=5000"
INDEXES = ("idx_catalog_jobs_resource", "idx_catalog_versions_source")
TEXT = "Synthetic annual disclosure with operating cash flow, revenue and report provenance."


def require(condition):
    """Fail under normal/-O execution without exposing data or provider details."""
    if not condition:
        raise AssertionError("Catalog acceptance condition failed")


@contextmanager
def session(settings):
    app = create_app(settings, business_runtime=BusinessRuntime(CapabilityExecutor([])))
    with TestClient(app) as client:
        yield app.state.platform, client


def migration(dsn, owner, checks):
    """Downgrade only our disposable schema to v5; preserve real catalog/ACL rows."""
    db = PostgresDatabase(dsn, connect_retries=0)
    try:
        service = DataPlatformService(
            PostgresDataPlatformStore(db), PostgresIndexPublisher(db)
        )
        source = service.register_source(owner, name="Migration", kind=SourceKind.FILE)
        service.ingest_text(
            owner, source_id=source.id, document_key="legacy", name="Legacy", text=TEXT
        )
        tables = (
            "raw_objects",
            "document_versions",
            "processing_jobs",
            "lineage_events",
            "resource_policies",
            "resource_access_events",
        )
        before = {
            table: db.fetch_all(f"SELECT * FROM {table} ORDER BY 1") for table in tables
        }
        with db.connection.transaction():
            for name in INDEXES:
                db.execute(f"DROP INDEX {name}")
            db.execute("DELETE FROM schema_migrations WHERE version = 6")
    finally:
        db.close()
    db = PostgresDatabase(dsn, connect_retries=0)
    try:
        require(
            all(
                db.fetch_all(f"SELECT * FROM {table} ORDER BY 1") == rows
                for table, rows in before.items()
            )
        )
        require(
            db.fetch_one("SELECT MAX(version) AS version FROM schema_migrations")[
                "version"
            ]
            == 6
        )
        require(
            len(
                db.fetch_all(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND indexname IN (?, ?)",
                    INDEXES,
                )
            )
            == 2
        )
        checks["v5_to_v6_preserves_real_catalog_and_acl"] = True
    finally:
        db.close()


def exercise(settings, owner, checks, counts, temporary):
    signer = HmacBearerAuthenticator(settings.auth_secret)
    headers = {
        user: {
            "Authorization": "Bearer "
            + signer.create_token(Principal(owner.tenant_id, user))
        }
        for user in ("owner", "peer", "editor")
    }
    headers["foreign"] = {
        "Authorization": "Bearer "
        + signer.create_token(Principal(owner.tenant_id + "-foreign", "owner"))
    }

    with session(settings) as (state, client):
        service, db = state.data_service, state.database
        source = service.register_source(
            owner, name="Native catalog", kind=SourceKind.FILE
        )
        seed = DataPlatformService(
            PostgresDataPlatformStore(db), PostgresIndexPublisher(db)
        )
        versions = []
        for key in (
            "A-hidden",
            "B-visible",
            "C-hidden",
            "D-visible",
            "中-visible",
            "😀-visible",
        ):
            version, _ = seed.ingest_text(
                owner, source_id=source.id, document_key=key, name=key, text=TEXT
            )
            versions.append(version)
            if "visible" in key:
                service.access.grant(owner, version, "peer", AccessRole.READER)

        def get(path="/v1/data/documents", user="owner", expected=200, **params):
            response = client.get(path, headers=headers[user], params=params)
            require(response.status_code == expected)
            counts["http_assertions"] = counts.get("http_assertions", 0) + 1
            return response.json()

        require(get(user="foreign")["items"] == [])
        page = get(user="peer", limit=1)
        require(
            [item["document_key"] for item in page["items"]] == ["B-visible"]
            and page["next_after_key"] == "B-visible"
        )
        keys = [page["items"][0]["document_key"]]
        while page["next_after_key"]:
            page = get(user="peer", limit=1, after_key=page["next_after_key"])
            keys.extend(item["document_key"] for item in page["items"])
        require(
            keys
            == sorted([v.document_key for v in versions if "visible" in v.document_key])
        )
        require(get(user="peer", source_id="unknown")["items"] == [])
        get(f"/v1/data/documents/{versions[0].id}/versions", "peer", 404)
        require(get(user="peer", query="%_")["items"] == [])
        checks["native_acl_before_pagination_binary_order_and_literal_filters"] = True

        observed = []
        fetch_all = db.fetch_all

        def trace(statement, parameters=()):
            rows = fetch_all(statement, parameters)
            if "FROM document_versions v" in statement:
                require(
                    "v.cleaned_text" not in statement
                    and "metadata_json" not in statement
                )
                require("->> 'status'" in statement and len(rows) <= 2)
                observed.append(len(rows))
            return rows

        db.fetch_all = trace
        try:
            get(user="peer", limit=1)
            get(f"/v1/data/documents/{versions[1].id}/versions", "peer", limit=1)
        finally:
            db.fetch_all = fetch_all
        require(len(observed) == 3)
        counts["bounded_real_sql_reads"] = len(observed)
        checks["native_sql_never_selects_bodies_or_full_quality_report"] = True

        # Real queue processing retains a safe rejection report and never indexes rejected PII.
        good, good_job = service.ingest_text(
            owner,
            source_id=source.id,
            document_key="worker-good",
            name="good",
            text=TEXT,
        )
        rejected, bad_job = service.ingest_text(
            owner,
            source_id=source.id,
            document_key="worker-rejected",
            name="rejected",
            text="alice@example.com",
        )
        forged, forged_job = service.ingest_text(
            owner,
            source_id=source.id,
            document_key="worker-forged-marker",
            name="forged",
            text="[REDACTED_13812345678]",
        )
        worker = DataPlatformWorker(
            service,
            state.queue,
            consumer="native-catalog",
            heartbeat_path=str(Path(temporary) / "heartbeat"),
        )
        # Each rejected fixture can consume its initial attempt plus every
        # configured retry. Allow one final empty poll without unbounded drain.
        poll_budget = 1 + sum(
            service.get_job(owner, job_id).max_attempts + 1
            for job_id in (good_job, bad_job, forged_job)
        )
        for _ in range(poll_budget):
            if not worker.run_once(timeout_seconds=0):
                break
            counts["worker_messages"] = counts.get("worker_messages", 0) + 1
        require(service.get_job(owner, good_job).status == JobStatus.SUCCEEDED)
        require(service.get_job(owner, bad_job).status == JobStatus.FAILED)
        bad = service.get_version(owner, rejected.id)
        require(
            bad.cleaning_report["status"] == "rejected"
            and bad.cleaning_report["sections"][0]["redacted_chars"] == 17
        )
        require("alice@example.com" not in json.dumps(dict(bad.cleaning_report)))
        require(
            not db.fetch_all(
                "SELECT chunk_id FROM index_records WHERE document_version_id = ?",
                (bad.id,),
            )
        )
        require(
            db.fetch_all(
                "SELECT chunk_id FROM index_records WHERE document_version_id = ?",
                (good.id,),
            )
        )
        require(
            get(query="worker-rejected", job_status="failed")["items"][0][
                "quality_status"
            ]
            == "rejected"
        )
        checks["real_worker_quality_rejection_report_and_no_index_leak"] = True
        spoofed = service.get_version(owner, forged.id)
        require(service.get_job(owner, forged_job).status == JobStatus.FAILED)
        require(spoofed.cleaning_report["status"] == "rejected")
        require(spoofed.cleaning_report["sections"][0]["redacted_chars"] == 11)
        require("13812345678" not in json.dumps(dict(spoofed.cleaning_report)))
        require(
            not db.fetch_all(
                "SELECT chunk_id FROM index_records WHERE document_version_id = ?",
                (spoofed.id,),
            )
        )
        checks["real_worker_forged_marker_cannot_hide_pii_or_enter_index"] = True

        rebuilt, rebuilt_job = service.rebuild_document(owner, good.id)
        service.process_document(owner, rebuilt.id, rebuilt_job)
        service.delete_version(owner, rebuilt.id)
        require(get(query="worker-good", status="published")["items"] == [])
        require(
            get(query="worker-good", status="deleted")["items"][0]["id"] == rebuilt.id
        )
        history = get(f"/v1/data/documents/{good.id}/versions", limit=1)
        require(
            history["items"][0]["id"] == rebuilt.id
            and history["next_before_version"] == rebuilt.version
        )
        require(
            get(
                f"/v1/data/documents/{good.id}/versions",
                limit=1,
                before_version=history["next_before_version"],
            )["items"][0]["id"]
            == good.id
        )
        checks["native_latest_tombstone_never_resurrects_old_published_revision"] = True
        service.access.revoke(owner, versions[1], "peer")
        visible_id = versions[1].id
        # A real CHECK rejects the audit write and rolls report/job finalization back.
        fault, fault_job = service.ingest_text(
            owner,
            source_id=source.id,
            document_key="quality-fault",
            name="fault",
            text="alice@example.com",
        )
        db.execute(
            "ALTER TABLE lineage_events ADD CONSTRAINT catalog_quality_fault CHECK (event_type <> 'cleaning_rejected') NOT VALID"
        )
        try:
            try:
                service.process_document(owner, fault.id, fault_job)
            except psycopg.errors.CheckViolation as error:
                require(error.diag.constraint_name == "catalog_quality_fault")
            else:
                require(False)
        finally:
            db.execute(
                "ALTER TABLE lineage_events DROP CONSTRAINT catalog_quality_fault"
            )
        require(service.get_job(owner, fault_job).status == JobStatus.RUNNING)
        require(service.get_version(owner, fault.id).cleaning_report == {})
        require(
            not any(
                event.event_type == "cleaning_rejected"
                for event in service.get_lineage(owner, fault.id)
            )
        )
        checks["native_check_rolls_back_quality_report_lineage_and_job_finish"] = True

    with session(replace(settings, queue_consumer="catalog-restart")) as (
        state,
        client,
    ):
        response = client.get(
            f"/v1/data/documents/{visible_id}/versions", headers=headers["peer"]
        )
        require(response.status_code == 404)
        quality = state.data_service.get_version(owner, bad.id).cleaning_report
        require(quality["status"] == "rejected")
        checks["revocation_and_quality_report_survive_restart"] = True


def verify(config, checks, counts):
    """Own only a private schema/stream on the operator's disposable servers."""
    identity = uuid4().hex
    schema, stream, group = (
        f"catalog_{identity}",
        f"catalog:{identity}",
        f"catalog-{identity}",
    )
    with ExitStack() as resources:
        admin_dsn = make_conninfo(
            config["database_url"], connect_timeout=5, options=OPTIONS
        )
        admin = resources.enter_context(psycopg.connect(admin_dsn, autocommit=True))
        require(
            admin.execute(
                "SELECT COUNT(*) FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema') AND schemaname NOT LIKE 'pg_toast%'"
            ).fetchone()[0]
            == 0
        )
        queue = resources.enter_context(
            redis.Redis.from_url(
                config["redis_url"], socket_connect_timeout=3, socket_timeout=3
            )
        )
        require(queue.ping() and not queue.exists(stream))
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def cleanup():
            try:
                queue.delete(stream)
                checks["stream_cleaned"] = not bool(queue.exists(stream))
            finally:
                admin.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )
                checks["schema_cleaned"] = (
                    admin.execute(
                        "SELECT COUNT(*) FROM pg_namespace WHERE nspname = %s",
                        (schema,),
                    ).fetchone()[0]
                    == 0
                )

        resources.callback(cleanup)
        dsn = make_conninfo(admin_dsn, options=f"-csearch_path={schema} {OPTIONS}")
        owner = Principal(f"tenant-{identity}", "owner")
        migration(dsn, owner, checks)
        settings = AppSettings(
            database_url=dsn,
            database_connect_retries=0,
            queue_url=config["redis_url"],
            queue_stream=stream,
            queue_group=group,
            auth_mode="bearer",
            auth_secret=uuid4().hex,
        )
        with TemporaryDirectory(prefix="catalog-acceptance-") as temporary:
            exercise(settings, owner, checks, counts, temporary)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    checks, counts = {}, {}
    try:
        require(len(sys.argv) == 1)
        verify(json.loads(sys.stdin.readline()), checks, counts)
    except Exception as error:  # noqa: BLE001 - no credential or provider-body output
        checks["completed"] = False
        counts[type(error).__name__] = 1
    else:
        checks["completed"] = True
    report = {"passed": all(checks.values()), "checks": checks, "counts": counts}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
