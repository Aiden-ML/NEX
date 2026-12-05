"""Verify paginated enterprise source capture, intake and citation on a live HTTP fixture."""

import hashlib
import io
import json
import os
import threading
import unittest
import zipfile
from contextlib import asynccontextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.collection_checkpoint import collection_document_key
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.csv_page_bundle import CSV_PAGE_BUNDLE_TYPE
from agentic_rag.data_platform.publication_payload import build_payload
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.collection import load_collections
from agentic_rag.runtime.config import AppSettings

POSTGRES_DSN = os.getenv("TEST_PAGINATED_COLLECTION_POSTGRES_DSN")
AUTH_SECRET = "synthetic-platform-secret-for-paginated-collection"
EXPORT_TOKEN = "synthetic-paginated-export-token"
CURSOR = "next+offset/17="
PAGE_ONE = b"period,total,note\r\nQ1,1450,warehouse revenue\r\n"
PAGE_TWO = (
    b'period,total,note\nQ2,418,"new supplier orders were accepted for three warehouses'
    b'\nReport contact fixture@example.invalid for the logistics team"\n'
)
UPDATED_PAGE_TWO = PAGE_TWO.replace(b"418", b"992")


@asynccontextmanager
async def running_app(settings):
    app = create_app(settings, business_runtime=BusinessRuntime(CapabilityExecutor([])))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            base_url="http://test", transport=httpx.ASGITransport(app=app)
        ) as client,
    ):
        yield app.state.platform.data_service, client


class PaginatedCollectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.fixture = fixture = SimpleNamespace(
            calls=[],
            snapshot="private-fixture-snapshot-v1",
            reject_pinned_snapshot=False,
            page_two=PAGE_TWO,
        )

        class Export(BaseHTTPRequestHandler):
            def do_GET(self):
                route = urlsplit(self.path)
                parameters = parse_qs(route.query, strict_parsing=True)
                authorization = (
                    self.headers.get("Authorization") == f"Bearer {EXPORT_TOKEN}"
                )
                pinned = self.headers.get("X-Snapshot-Id")
                fixture.calls.append((route.path, parameters, pinned, authorization))
                if route.path != "/export" or not authorization:
                    self.send_error(403)
                    return
                if not parameters and pinned is None:
                    body = PAGE_ONE
                    next_header = CURSOR
                    snapshot_header = fixture.snapshot
                elif (
                    parameters == {"continuation": [CURSOR]}
                    and pinned == fixture.snapshot
                ):
                    body = fixture.page_two
                    next_header = None
                    snapshot_header = fixture.snapshot
                    if fixture.reject_pinned_snapshot:
                        snapshot_header += "-changed"
                else:
                    self.send_error(400)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Snapshot-Id", snapshot_header)
                if next_header is not None:
                    self.send_header("X-Next-Cursor", next_header)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), Export)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/export"

    async def test_sqlite_archive_processing_and_snapshot_mismatch(self):
        await self.exercise(
            AppSettings(database_path=str(self.directory / "platform.sqlite3"))
        )

    @unittest.skipUnless(POSTGRES_DSN, "requires disposable PostgreSQL test DSN")
    async def test_postgres_archive_processing_and_snapshot_mismatch(self):
        schema = "pagination_fixture_" + uuid4().hex
        with psycopg.connect(POSTGRES_DSN, autocommit=True, connect_timeout=5) as admin:
            admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                database_url = make_conninfo(
                    POSTGRES_DSN, options=f"-c search_path={schema}"
                )
                await self.exercise(AppSettings(database_url=database_url))
            finally:
                admin.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )

    def binding(self):
        return {
            "tenant_id": "platform-tenant",
            "source_id": "fixed-source",
            "kind": "enterprise_system",
            "name": "quarterly-pages.zip",
            "http": {
                "url": self.url,
                "content_type": "text/csv",
                "token": EXPORT_TOKEN,
                "pagination": {"cursor_parameter": "continuation", "max_pages": 3},
            },
        }

    def test_paginated_configuration_requires_explicit_enterprise_csv_without_etag(
        self,
    ):
        binding_path = self.directory / "bindings.json"
        for updates, overrides in (
            ({"kind": "web"}, {}),
            ({}, {"content_type": "text/html"}),
            ({}, {"enable_conditional_get": True}),
            ({}, {"pagination": None}),
            ({}, {"pagination": {"max_pages": 0}}),
        ):
            binding = self.binding()
            binding.update(updates)
            binding["http"].update(overrides)
            with self.subTest(overrides=overrides, updates=updates):
                binding_path.write_text(json.dumps([binding]), encoding="utf-8")
                with self.assertRaisesRegex(
                    ValueError, "^Invalid source collection bindings$"
                ):
                    load_collections(str(binding_path))

    async def exercise(self, settings):
        owner = Principal("platform-tenant", "source-owner")
        auth = HmacBearerAuthenticator(AUTH_SECRET)
        owner_headers = {"Authorization": "Bearer " + auth.create_token(owner)}
        denied_headers = {
            "Authorization": "Bearer "
            + auth.create_token(Principal(owner.tenant_id, "outsider"))
        }
        secured = replace(settings, auth_mode="bearer", auth_secret=AUTH_SECRET)
        async with running_app(secured) as (service, _):
            source = service.register_source(
                owner, name="quarterly ledger", kind=SourceKind.ENTERPRISE_SYSTEM
            )

        bindings = self.directory / "bindings.json"
        binding = self.binding()
        binding["source_id"] = source.id
        bindings.write_text(json.dumps([binding]), encoding="utf-8")
        configured = replace(secured, source_collection_bindings_file=str(bindings))
        collect_url = f"/v1/data/sources/{source.id}/collect"
        async with running_app(configured) as (service, client):
            denied = await client.post(collect_url, headers=denied_headers)
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(self.fixture.calls, [])

            first = await client.post(collect_url, headers=owner_headers)
            self.assertEqual(first.status_code, 202)
            self.assertNotIn(EXPORT_TOKEN, first.text)
            self.assertNotIn(CURSOR, first.text)
            self.assertNotIn(self.fixture.snapshot, first.text)
            self.assertEqual(
                self.fixture.calls,
                [
                    ("/export", {}, None, True),
                    (
                        "/export",
                        {"continuation": [CURSOR]},
                        self.fixture.snapshot,
                        True,
                    ),
                ],
            )
            created = first.json()
            version = created["version"]
            self.assertEqual(version["content_type"], CSV_PAGE_BUNDLE_TYPE)
            self.assertEqual(
                version["metadata"]["collection"]["pagination"], "snapshot_cursor"
            )
            raw = service.originals.resolve(owner.tenant_id, version["raw_object_id"])
            with zipfile.ZipFile(io.BytesIO(raw.content)) as bundle:
                self.assertEqual(
                    [bundle.read(entry) for entry in bundle.namelist()],
                    [PAGE_ONE, PAGE_TWO],
                )
            self.assertEqual(raw.sha256, hashlib.sha256(raw.content).hexdigest())

            document_url = f"/v1/data/documents/{version['id']}"
            response = await client.post(
                document_url + "/process",
                headers=owner_headers,
                json={"job_id": created["job_id"]},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "published")
            self.assertIn("[REDACTED_EMAIL]", response.json()["cleaned_text"])
            self.assertNotIn("fixture@example.invalid", response.text)
            chunks = service._store.list_chunks(owner.tenant_id, version["id"])
            target = next(chunk for chunk in chunks if "418" in chunk.text)
            self.assertEqual(
                {
                    key: target.metadata["source_locator"][key]
                    for key in (
                        "csv_page",
                        "archive_entry",
                        "row",
                        "line_start",
                        "line_end",
                    )
                },
                {
                    "csv_page": 2,
                    "archive_entry": "pages/0002.csv",
                    "row": 2,
                    "line_start": 2,
                    "line_end": 3,
                },
            )
            current = service.get_version(owner, version["id"])
            payload = build_payload("fixture-index", current, chunks)
            citation = payload.blocks[target.ordinal].citation_metadata
            self.assertEqual(
                (citation.section_title, citation.row_number), ("pages/0002.csv", 2)
            )

            self.fixture.snapshot = "private-fixture-new-id-same-bytes"
            repeat = await client.post(collect_url, headers=owner_headers)
            self.assertEqual(repeat.status_code, 202)
            self.assertEqual(repeat.json()["job_id"], created["job_id"])
            self.assertEqual(repeat.json()["version"]["id"], version["id"])

            self.fixture.reject_pinned_snapshot = True
            conflict = await client.post(collect_url, headers=owner_headers)
            self.assertEqual(conflict.status_code, 502)
            self.assertTrue(
                conflict.json()["collection_error"].startswith("source_pagination_")
            )
            self.assertNotIn(self.fixture.snapshot, conflict.text)
            self.assertEqual(
                len(
                    service._store.list_versions(
                        owner.tenant_id, collection_document_key(source.id)
                    )
                ),
                1,
            )

            self.fixture.snapshot = "private-fixture-snapshot-v2"
            self.fixture.reject_pinned_snapshot = False
            self.fixture.page_two = UPDATED_PAGE_TWO
            updated = await client.post(collect_url, headers=owner_headers)
            self.assertEqual(updated.status_code, 202)
            self.assertEqual(updated.json()["version"]["version"], 2)
            self.assertNotEqual(updated.json()["job_id"], created["job_id"])

            self.fixture.snapshot = "private-fixture-snapshot-v3"
            self.fixture.page_two = PAGE_TWO.replace(
                b"period,total,note", b"period,value,note"
            )
            accepted = await client.post(collect_url, headers=owner_headers)
            self.assertEqual(accepted.status_code, 202)
            incompatible = accepted.json()
            incompatible_id = incompatible["version"]["id"]
            refused = await client.post(
                f"/v1/data/documents/{incompatible_id}/process",
                headers=owner_headers,
                json={"job_id": incompatible["job_id"]},
            )
            self.assertEqual(refused.status_code, 400)
            self.assertEqual(
                service._store.list_chunks(owner.tenant_id, incompatible_id), []
            )
            self.assertEqual(
                service.get_version(owner, incompatible_id).status.value, "draft"
            )
