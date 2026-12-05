"""Exercise scheduled HTTP intake across real collector processes and PostgreSQL."""

import json
import os
import socket
import subprocess
import sys
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.collection_checkpoint import collection_document_key
from agentic_rag.data_platform.contracts import JobStatus, SourceKind
from agentic_rag.data_platform.outbox_contracts import DispatchStatus
from agentic_rag.data_platform.queue import RedisJobQueue
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.persistence.postgres import (
    PostgresDatabase,
    PostgresDataPlatformStore,
    PostgresIndexPublisher,
)

POSTGRES_DSN = os.getenv("TEST_COLLECTION_SCHEDULE_POSTGRES_DSN")
REDIS_URL = os.getenv("TEST_COLLECTION_SCHEDULE_REDIS_URL")
SCHEDULER = "agentic_rag.runtime.collection_scheduler"
BODY = b"period,revenue\n2025,2614\n"
ETAG = '"synthetic-schedule-stable"'


@unittest.skipUnless(
    POSTGRES_DSN and REDIS_URL, "requires disposable PostgreSQL and Redis test DSNs"
)
class NativeCollectionScheduleTests(unittest.TestCase):
    """Use one synthetic schema, one Redis stream and loopback HTTP only."""

    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.requests = requests = []
        self.entered = entered = threading.Event()
        self.resume = resume = threading.Event()

        class Export(BaseHTTPRequestHandler):
            def do_GET(self):
                tag = self.headers.get("If-None-Match")
                requests.append(tag)
                if len(requests) == 1:
                    entered.set()
                    if not resume.wait(20):
                        self.send_error(503)
                        return
                unchanged = tag == ETAG
                self.send_response(304 if unchanged else 200)
                self.send_header("ETag", ETAG)
                if not unchanged:
                    self.send_header("Content-Type", "text/csv")
                    self.send_header("Content-Length", str(len(BODY)))
                self.end_headers()
                if not unchanged:
                    self.wfile.write(BODY)

            def log_message(self, *args):
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), Export)
        port = server.server_port
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.resume.set)

        suffix = uuid4().hex
        schema_name = "schedule_test_" + suffix
        self.schema_name = schema_name
        schema = sql.Identifier(schema_name)
        self.admin = self.enterContext(psycopg.connect(POSTGRES_DSN, autocommit=True))
        self.admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        self.addCleanup(
            self.admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema)
        )
        self.dsn = make_conninfo(POSTGRES_DSN, options=f"-c search_path={schema_name}")
        self.database = PostgresDatabase(self.dsn)
        self.addCleanup(self.database.close)
        self.store = PostgresDataPlatformStore(self.database)
        self.service = DataPlatformService(
            self.store, PostgresIndexPublisher(self.database)
        )
        self.owner = Principal("fixture-tenant", "owner")
        self.source = self.service.register_source(
            self.owner, name="HTTP fixture", kind=SourceKind.ENTERPRISE_SYSTEM
        )
        binding = self.binding_path = self.directory / "bindings.json"
        binding.write_text(
            json.dumps(
                [
                    {
                        "tenant_id": self.owner.tenant_id,
                        "source_id": self.source.id,
                        "kind": self.source.kind.value,
                        "name": "export.csv",
                        "http": {
                            "url": f"http://127.0.0.1:{port}/export",
                            "content_type": "text/csv",
                            "enable_conditional_get": True,
                        },
                    }
                ]
            ),
            encoding="utf-8",
        )
        self.stream = "schedule-test-" + suffix
        self.environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("AGENTIC_RAG_")
        }
        self.environment.update(
            AGENTIC_RAG_QUEUE_URL=REDIS_URL,
            AGENTIC_RAG_QUEUE_STREAM=self.stream,
            AGENTIC_RAG_SOURCE_COLLECTION_BINDINGS_FILE=str(binding),
        )
        import redis

        raw_queue = redis.Redis.from_url(REDIS_URL)
        self.addCleanup(raw_queue.close)
        self.addCleanup(raw_queue.delete, self.stream)
        self.selector = {"tenant_id": self.owner.tenant_id, "source_id": self.source.id}

    @contextmanager
    def invoke(
        self, command, *, configuration=None, application_name=None, queue_url=None
    ):
        dsn = (
            self.dsn
            if application_name is None
            else make_conninfo(self.dsn, application_name=application_name)
        )
        with subprocess.Popen(
            [sys.executable, "-B", "-m", SCHEDULER, command],
            env={
                **self.environment,
                "AGENTIC_RAG_DATABASE_URL": dsn,
                "AGENTIC_RAG_QUEUE_URL": queue_url or REDIS_URL,
            },
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        ) as process:
            if configuration is not None:
                process.stdin.write(json.dumps(configuration))
            process.stdin.close()
            try:
                yield process
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)

    def call(self, command, configuration=None, *, succeeds=True):
        with self.invoke(command, configuration=configuration) as process:
            return self.result(process, succeeds=succeeds)

    def result(self, process, *, succeeds=True):
        code = process.wait(timeout=20)
        report = json.load(process.stdout)
        self.assertEqual(code, 0 if succeeds else 1)
        self.assertIs(report["passed"], succeeds)
        self.assertNotIn(self.dsn, json.dumps(report))
        return report

    def force_due(self):
        self.database.execute(
            "UPDATE collection_schedules SET next_due_at = statement_timestamp()"
            " WHERE tenant_id = ? AND source_id = ?",
            (self.owner.tenant_id, self.source.id),
        )

    def test_single_capture_backend_termination_and_persisted_reuse(self):
        editor = "scheduled-actor"
        schedule = {**self.selector, "actor_id": editor, "interval_seconds": 3600}
        denied = self.call("set", schedule, succeeds=False)
        self.assertEqual(denied["error_type"], "PermissionError")
        self.service.access.grant(self.owner, self.source, editor, AccessRole.EDITOR)
        initial = self.call("set", schedule)["schedule"]
        self.assertTrue(initial["enabled"])
        self.assertEqual(self.call("set", schedule)["schedule"], initial)
        application_name = "scheduled-lost-session-" + uuid4().hex
        with self.invoke("once", application_name=application_name) as stalled:
            try:
                self.assertTrue(self.entered.wait(10))
                self.assertEqual(self.call("once")["succeeded"], 0)
                self.assertEqual(self.requests, [None])
                found = self.admin.execute(
                    "SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity"
                    " WHERE application_name = %s AND datname = current_database()",
                    (application_name,),
                ).fetchall()
                self.assertEqual(found, [(True,)])
                self.assertEqual(self.call("once")["succeeded"], 1)
            finally:
                self.resume.set()
            self.assertIn(
                self.result(stalled, succeeds=False)["error_type"],
                {"AdminShutdown", "OperationalError"},
            )

        status = self.call("status", self.selector)["schedule"]
        latest_job_id = status["last_job_id"]
        self.assertIsNotNone(latest_job_id)
        versions = self.store.list_versions(
            self.owner.tenant_id, collection_document_key(self.source.id)
        )
        self.assertEqual(len(versions), 1)
        self.assertEqual(
            self.service.originals.resolve(
                self.owner.tenant_id, versions[0].raw_object_id
            ).content,
            BODY,
        )
        queue = RedisJobQueue(REDIS_URL, stream=self.stream)
        self.addCleanup(queue.close)
        message = queue.receive(0)
        self.assertEqual(message.task.job_id, latest_job_id)
        queue.acknowledge(message)
        self.assertIsNone(queue.receive(0))
        self.assertEqual(self.requests, [None, None])

        self.force_due()
        self.assertEqual(self.call("once")["succeeded"], 1)
        self.assertEqual(self.requests, [None, None, ETAG])
        reused = self.call("status", self.selector)["schedule"]
        self.assertEqual(reused["last_job_id"], latest_job_id)
        self.assertIsNone(queue.receive(0))

        self.service.access.revoke(self.owner, self.source, editor)
        self.force_due()
        refused = self.call("once", succeeds=False)
        self.assertEqual(refused["failed"], 1)
        self.assertEqual(self.requests, [None, None, ETAG])
        status = self.call("status", self.selector)["schedule"]
        self.assertEqual(status["last_error"], "permission_denied")
        self.assertEqual(status["last_job_id"], latest_job_id)
        paused = self.call("pause", self.selector)["schedule"]
        self.assertFalse(paused["enabled"])
        self.assertEqual(self.call("pause", self.selector)["schedule"], paused)
        self.force_due()
        self.assertEqual(self.call("once")["succeeded"], 0)

    def test_committed_intake_survives_failed_schedule_update_and_redis_outage(self):
        self.resume.set()
        self.call(
            "set",
            {**self.selector, "actor_id": self.owner.user_id, "interval_seconds": 900},
        )
        self.database.execute("""CREATE FUNCTION reject_completion() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic completion failure'; END $$""")
        self.database.execute("""CREATE TRIGGER reject_completion BEFORE UPDATE ON collection_schedules
            FOR EACH ROW WHEN (NEW.last_job_id IS NOT NULL) EXECUTE FUNCTION reject_completion()""")
        with socket.socket() as unavailable_socket:
            unavailable_socket.bind(("127.0.0.1", 0))
            unavailable_port = unavailable_socket.getsockname()[1]
            with self.invoke(
                "once", queue_url=f"redis://127.0.0.1:{unavailable_port}/0"
            ) as interrupted:
                self.assertEqual(
                    self.result(interrupted, succeeds=False)["error_type"],
                    "RaiseException",
                )
        draft = self.store.list_versions(
            self.owner.tenant_id, collection_document_key(self.source.id)
        )
        self.assertEqual(len(draft), 1)
        job_id = self.service.get_lineage(self.owner, draft[0].id)[-1].job_id
        self.assertEqual(
            self.store.get_job_delivery(self.owner.tenant_id, job_id).status,
            DispatchStatus.PENDING,
        )
        self.assertIsNone(self.call("status", self.selector)["schedule"]["last_job_id"])

        self.database.execute("DROP TRIGGER reject_completion ON collection_schedules")
        self.assertEqual(self.call("once")["succeeded"], 1)
        self.assertEqual(
            self.call("status", self.selector)["schedule"]["last_job_id"], job_id
        )
        self.assertEqual(self.requests, [None, ETAG])
        queue = RedisJobQueue(REDIS_URL, stream=self.stream)
        self.addCleanup(queue.close)
        service = DataPlatformService(
            self.store, PostgresIndexPublisher(self.database), queue=queue
        )
        worker = DataPlatformWorker(
            service,
            queue,
            consumer="worker-1",
            heartbeat_path=str(self.directory / "worker.heartbeat"),
        )
        for _ in range(8):
            if worker.run_once(timeout_seconds=1):
                break
        self.assertEqual(
            self.store.get_job(self.owner.tenant_id, job_id).status, JobStatus.SUCCEEDED
        )
        self.assertEqual(
            self.store.get_job_delivery(self.owner.tenant_id, job_id).status,
            DispatchStatus.DELIVERED,
        )

    def test_scheduled_postgres_snapshot_uses_existing_csv_intake(self):
        self.database.execute(
            "CREATE TABLE ledger (id integer primary key, total integer)"
        )
        self.database.execute("INSERT INTO ledger VALUES (2, 418), (1, 1450)")
        source = self.service.register_source(
            self.owner, name="Database fixture", kind=SourceKind.DATABASE
        )
        binding = {
            "tenant_id": self.owner.tenant_id,
            "source_id": source.id,
            "kind": "database",
            "name": "ledger.csv",
            "postgres": {
                "dsn": self.dsn,
                "schema": self.schema_name,
                "relation": "ledger",
                "columns": ["id", "total"],
                "order_by": ["id"],
            },
        }
        self.binding_path.write_text(json.dumps([binding]), encoding="utf-8")
        selector = {**self.selector, "source_id": source.id}
        self.call(
            "set", {**selector, "actor_id": self.owner.user_id, "interval_seconds": 900}
        )
        self.assertEqual(self.call("once")["succeeded"], 1)
        versions = self.store.list_versions(
            self.owner.tenant_id, collection_document_key(source.id)
        )
        self.assertEqual(len(versions), 1)
        original = self.service.originals.resolve(
            self.owner.tenant_id, versions[0].raw_object_id
        )
        self.assertEqual(original.content, b'"id","total"\n"1","1450"\n"2","418"\n')
        self.assertIsNotNone(self.call("status", selector)["schedule"]["last_job_id"])
