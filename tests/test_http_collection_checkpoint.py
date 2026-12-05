"""Verify conditional collection with a real HTTP server and durable platform DB."""

import asyncio
import json
import os
import sqlite3
import threading
import unittest
from contextlib import asynccontextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

POSTGRES_DSN = os.getenv("TEST_HTTP_COLLECTION_POSTGRES_DSN")
SECRET = "synthetic-http-checkpoint-platform-secret"
FIRST_BODY = b"id,total\n1,9146\n"
SECOND_BODY = b"id,total\n1,2841\n"
ALTERNATE_BODY = b"id,total\n1,5772\n"
FIRST_ETAG = '"private-fixture-first"'
SECOND_ETAG = '"private-fixture-second"'


@asynccontextmanager
async def running_app(settings):
    """Open an independent API instance and close its database with the lifespan."""
    app = create_app(settings, business_runtime=BusinessRuntime(CapabilityExecutor([])))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test", transport=httpx.ASGITransport(app=app)
        ) as client,
    ):
        yield app.state.platform.data_service, client


class HttpCollectionCheckpointTests(unittest.IsolatedAsyncioTestCase):
    """Run the real provider and platform routes with a fresh DB per backend."""

    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.provider = provider = SimpleNamespace(
            body=FIRST_BODY,
            etag=FIRST_ETAG,
            unconfirmed=False,
            pause=False,
            entered=threading.Event(),
            resume=threading.Event(),
            calls=[],
        )

        class FixtureHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                sent = self.headers.get("If-None-Match")
                etag = provider.etag
                body = ALTERNATE_BODY if self.path == "/alternate" else provider.body
                matches = sent is not None and sent == etag
                if matches and provider.pause:
                    provider.pause = False
                    provider.entered.set()
                    if not provider.resume.wait(10):
                        self.send_error(503)
                        return
                status = 304 if matches else 200
                served_bytes = 0 if matches else len(body)
                provider.calls.append((self.path, sent, status, served_bytes))
                self.send_response(status)
                self.send_header(
                    "ETag", "W/" + etag if matches and provider.unconfirmed else etag
                )
                if not matches:
                    self.send_header("Content-Type", "text/csv")
                    self.send_header("Content-Length", str(served_bytes))
                self.end_headers()
                if not matches:
                    self.wfile.write(body)

            def log_message(self, format, *args):
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        self.port = server.server_port
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)

    async def test_sqlite_upgrade_restart_binding_and_concurrent_acl(self):
        """Upgrade an existing SQLite database and run both independent app instances."""
        database_path = self.directory / "platform.sqlite3"

        def restore_v7():
            with sqlite3.connect(database_path) as connection:
                connection.execute("DROP TABLE processing_outbox_archive")
                connection.execute("DROP INDEX idx_outbox_archive_candidates")
                connection.execute("DROP TABLE collection_checkpoints")
                connection.execute("PRAGMA user_version = 7")

        await self.exercise(AppSettings(database_path=str(database_path)), restore_v7)

    @unittest.skipUnless(POSTGRES_DSN, "requires isolated PostgreSQL verification DSN")
    async def test_postgres_upgrade_restart_binding_and_concurrent_acl(self):
        """Run the same workflow in an isolated schema on actual PostgreSQL."""
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo

        schema_name = "checkpoint_test_" + uuid4().hex
        schema = sql.Identifier(schema_name)
        with psycopg.connect(POSTGRES_DSN, autocommit=True, connect_timeout=5) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            try:
                dsn = make_conninfo(
                    POSTGRES_DSN, options=f"-c search_path={schema_name}"
                )

                def restore_v7():
                    with psycopg.connect(dsn) as connection:
                        connection.execute("DROP TABLE processing_outbox_archive")
                        connection.execute("DROP INDEX idx_outbox_archive_candidates")
                        connection.execute("DROP TABLE collection_schedules")
                        connection.execute("DROP TABLE collection_checkpoints")
                        connection.execute(
                            "DELETE FROM schema_migrations WHERE version >= 8"
                        )

                await self.exercise(AppSettings(database_url=dsn), restore_v7)
            finally:
                admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))

    async def exercise(self, settings, restore_v7):
        auth = HmacBearerAuthenticator(SECRET)
        principal = Principal("conditional-tenant", "owner")
        owner = {"Authorization": "Bearer " + auth.create_token(principal)}
        editor = {
            "Authorization": "Bearer "
            + auth.create_token(Principal(principal.tenant_id, "editor"))
        }
        binding_path = self.directory / "bindings.json"
        settings = replace(settings, auth_mode="bearer", auth_secret=SECRET)
        async with running_app(settings) as (service, _):
            source = service.register_source(
                principal, name="export", kind=SourceKind.ENTERPRISE_SYSTEM
            )
        restore_v7()
        binding = {
            "tenant_id": principal.tenant_id,
            "source_id": source.id,
            "kind": source.kind.value,
            "name": "export.csv",
            "http": {
                "url": f"http://127.0.0.1:{self.port}/export",
                "content_type": "text/csv",
                "enable_conditional_get": True,
            },
        }
        binding_path.write_text(json.dumps([binding]), encoding="utf-8")
        configured = replace(
            settings, source_collection_bindings_file=str(binding_path)
        )
        source_url = f"/v1/data/sources/{source.id}"
        collect_url = source_url + "/collect"
        grant_url = source_url + "/permissions/editor"

        async def collect(client):
            response = await client.post(collect_url, headers=owner)
            self.assertEqual(response.status_code, 202)
            self.assertNotIn("private-fixture", response.text)
            return response.json()

        async with running_app(configured) as (_, client):
            first = await collect(client)
            self.assertEqual(
                self.provider.calls, [("/export", None, 200, len(FIRST_BODY))]
            )

        async with (
            running_app(configured) as (service, client),
            running_app(configured) as (_, peer),
        ):
            self.assertEqual(await collect(client), first)
            self.assertEqual(self.provider.calls[-1], ("/export", FIRST_ETAG, 304, 0))
            original = service.originals.resolve(
                principal.tenant_id, first["version"]["raw_object_id"]
            )
            self.assertEqual(original.content, FIRST_BODY)
            self.provider.unconfirmed = True
            self.assertEqual(await collect(client), first)
            self.assertEqual(
                self.provider.calls[-2:],
                [
                    ("/export", FIRST_ETAG, 304, 0),
                    ("/export", None, 200, len(FIRST_BODY)),
                ],
            )
            self.provider.unconfirmed = False
            self.provider.body, self.provider.etag = SECOND_BODY, SECOND_ETAG
            second = await collect(client)
            self.assertEqual(second["version"]["version"], 2)
            self.assertNotEqual(first["job_id"], second["job_id"])
            self.assertEqual(
                self.provider.calls[-1], ("/export", FIRST_ETAG, 200, len(SECOND_BODY))
            )
            self.provider.etag = "W/" + SECOND_ETAG
            self.assertEqual(await collect(client), second)
            self.provider.etag = SECOND_ETAG
            self.assertEqual(await collect(client), second)
            self.assertEqual(
                self.provider.calls[-1], ("/export", None, 200, len(SECOND_BODY))
            )

            grant = await peer.put(grant_url, headers=owner, json={"role": "editor"})
            self.assertEqual(grant.status_code, 204)
            document_url = f"/v1/data/documents/{second['version']['id']}"
            async with self.paused_collection(client, collect_url, editor) as pending:
                detached = await peer.patch(
                    document_url + "/permissions",
                    headers=owner,
                    json={"inherit_from_source": False},
                )
                self.assertEqual(detached.status_code, 204)
            self.assertEqual(pending.result().status_code, 403)
            self.assertEqual(self.provider.calls[-1], ("/export", SECOND_ETAG, 304, 0))
            attached = await peer.patch(
                document_url + "/permissions",
                headers=owner,
                json={"inherit_from_source": True},
            )
            self.assertEqual(attached.status_code, 204)

            async with self.paused_collection(client, collect_url, editor) as pending:
                revoked = await peer.delete(grant_url, headers=owner)
                self.assertEqual(revoked.status_code, 204)
            self.assertEqual(pending.result().status_code, 403)
            self.assertEqual(self.provider.calls[-1], ("/export", SECOND_ETAG, 304, 0))

            async with self.paused_collection(client, collect_url, owner) as pending:
                deleted = await peer.delete(document_url, headers=owner)
                self.assertEqual(deleted.status_code, 204)
            self.assertEqual(pending.result().status_code, 202)
            recreated = pending.result().json()
            self.assertEqual(recreated["version"]["version"], 3)
            self.assertNotEqual(recreated["job_id"], second["job_id"])
            self.assertEqual(
                self.provider.calls[-2:],
                [
                    ("/export", SECOND_ETAG, 304, 0),
                    ("/export", None, 200, len(SECOND_BODY)),
                ],
            )

        binding["http"]["url"] = f"http://127.0.0.1:{self.port}/alternate"
        binding_path.write_text(json.dumps([binding]), encoding="utf-8")
        async with running_app(configured) as (service, client):
            alternate = await collect(client)
            self.assertEqual(alternate["version"]["version"], 4)
            self.assertEqual(
                self.provider.calls[-1], ("/alternate", None, 200, len(ALTERNATE_BODY))
            )
            original = service.originals.resolve(
                principal.tenant_id, alternate["version"]["raw_object_id"]
            )
            self.assertEqual(original.content, ALTERNATE_BODY)

    @asynccontextmanager
    async def paused_collection(self, client, url, headers):
        """Hold an upstream 304 until a separate app has changed local state."""
        self.provider.entered.clear()
        self.provider.resume.clear()
        self.provider.pause = True
        pending = asyncio.create_task(client.post(url, headers=headers))
        try:
            self.assertTrue(await asyncio.to_thread(self.provider.entered.wait, 5))
            yield pending
        finally:
            self.provider.resume.set()
            await asyncio.wait_for(pending, timeout=10)
