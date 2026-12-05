"""Catalog authorization/pagination parity on memory and actual SQLite storage."""

import json
import sqlite3
import unittest
from dataclasses import asdict, replace
from datetime import timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.catalog_contracts import CatalogQuery
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    ProcessingJob,
    SourceKind,
    utc_now,
)
from agentic_rag.data_platform.object_storage import InMemoryObjectStore
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class CatalogContract:
    def setUp(self):
        self.owner, self.peer = (
            Principal("tenant", "owner"),
            Principal("tenant", "peer"),
        )
        self.store = self.make_store()
        self.service = DataPlatformService(self.store, InMemoryIndexPublisher())
        self.source = self.service.register_source(
            self.owner, name="Source", kind=SourceKind.FILE
        )

    def ingest(self, key, *, owner=None, source=None, name=None, service=None):
        return (service or self.service).ingest_text(
            owner or self.owner,
            source_id=(source or self.source).id,
            document_key=key,
            name=name or key,
            text="Private original body; financially meaningful disclosure and provenance.",
        )

    def keys(self, principal=None, **kwargs):
        return [
            item.document_key
            for item in self.service.catalog.documents(
                principal or self.owner, CatalogQuery(**kwargs)
            ).items
        ]

    def test_default_deny_cross_tenant_and_internal_identity(self):
        version, _ = self.ingest("one")
        self.assertEqual(self.keys(self.peer), [])
        self.assertEqual(self.keys(Principal("foreign", "owner")), [])
        self.assertEqual(
            self.keys(Principal("tenant", "worker", is_system=True)), ["one"]
        )
        for principal in (self.peer, Principal("foreign", "owner")):
            with self.assertRaises(KeyError):
                self.service.catalog.versions(principal, version.id)

    def test_acl_matrix_matches_existing_authorizer_and_revocation(self):
        versions = [self.ingest(key)[0] for key in ("a", "b", "c")]
        for role in AccessRole:
            self.service.access.grant(self.owner, self.source, self.peer.user_id, role)
            self.assertEqual(self.keys(self.peer), ["a", "b", "c"])
            expected_editability = role in {AccessRole.EDITOR, AccessRole.MANAGER}
            self.assertEqual(
                [
                    item.can_edit
                    for item in self.service.catalog.documents(self.peer).items
                ],
                [expected_editability] * 3,
            )
        self.service.access.set_inheritance(self.owner, versions[1], False)
        self.assertEqual(self.keys(self.peer), ["a", "c"])
        self.service.access.grant(
            self.owner, versions[1], self.peer.user_id, AccessRole.READER
        )
        self.assertEqual(self.keys(self.peer), ["a", "b", "c"])
        self.assertFalse(
            self.service.catalog.versions(self.peer, versions[1].id).items[0].can_edit
        )
        self.service.access.revoke(self.owner, self.source, self.peer.user_id)
        self.assertEqual(self.keys(self.peer), ["b"])
        for principal in (self.owner, self.peer, Principal("tenant", "none")):
            expected = [
                v.document_key
                for v in versions
                if self.service.access.role(principal, v) is not None
            ]
            self.assertEqual(self.keys(principal), expected)
        self.service.access.revoke(self.owner, versions[1], self.peer.user_id)
        self.assertEqual(self.keys(self.peer), [])

    def test_direct_document_grant_does_not_require_reading_source(self):
        version, _ = self.ingest("direct")
        self.service.access.grant(
            self.owner, version, self.peer.user_id, AccessRole.READER
        )
        self.assertEqual(self.service.list_sources(self.peer), [])
        self.assertEqual(self.keys(self.peer, source_id=self.source.id), ["direct"])
        (entry,) = self.service.catalog.versions(self.peer, version.id).items
        self.assertFalse(entry.can_edit)
        self.service.access.grant(
            self.owner, version, self.peer.user_id, AccessRole.EDITOR
        )
        (entry,) = self.service.catalog.versions(self.peer, version.id).items
        self.assertTrue(entry.can_edit)
        self.assertEqual(self.service.list_sources(self.peer), [])

    def test_hidden_rows_never_affect_page_size_or_cursor(self):
        for key in ("a-hidden", "b-visible", "c-hidden", "d-visible", "e-hidden"):
            version, _ = self.ingest(key)
            if "visible" in key:
                self.service.access.grant(
                    self.owner, version, self.peer.user_id, AccessRole.READER
                )
        first = self.service.catalog.documents(self.peer, CatalogQuery(limit=1))
        self.assertEqual([item.document_key for item in first.items], ["b-visible"])
        self.assertEqual(first.next_after_key, "b-visible")
        second = self.service.catalog.documents(
            self.peer, CatalogQuery(limit=1, after_key=first.next_after_key)
        )
        self.assertEqual([item.document_key for item in second.items], ["d-visible"])
        self.assertIsNone(second.next_after_key)
        self.assertNotIn("hidden", json.dumps(asdict(first), default=str))

    def test_binary_keyset_pagination_and_insert_between_requests(self):
        keys = ["中", "a", "A", "ß", "é", "😀"]
        for key in keys:
            self.ingest(key)
        first = self.service.catalog.documents(self.owner, CatalogQuery(limit=2))
        self.ingest(
            "0"
        )  # Newly inserted keys before the cursor do not duplicate an old page.
        second = self.service.catalog.documents(
            self.owner, CatalogQuery(limit=2, after_key=first.next_after_key)
        )
        third = self.service.catalog.documents(
            self.owner, CatalogQuery(limit=2, after_key=second.next_after_key)
        )
        self.assertEqual(
            [
                item.document_key
                for page in (first, second, third)
                for item in page.items
            ],
            sorted(keys),
        )
        self.assertIsNone(third.next_after_key)

    def test_latest_revision_before_filters_never_resurrects_old_match(self):
        first, job = self.ingest("logical", name="old-name")
        self.service.process_document(self.owner, first.id, job)
        latest, _ = self.ingest("logical", name="new-name")
        self.assertEqual(self.keys(query="old-name"), [])
        self.assertEqual(self.keys(status=DocumentStatus.PUBLISHED), [])
        self.assertEqual(self.keys(status=DocumentStatus.DRAFT), ["logical"])
        self.service.delete_version(self.owner, latest.id)
        self.assertEqual(self.keys(status=DocumentStatus.PUBLISHED), [])
        self.assertEqual(self.keys(status=DocumentStatus.DELETED), ["logical"])

    def test_literal_substring_source_and_latest_job_filters(self):
        first, _ = self.ingest("100%_Done", name="ExactName")
        self.ingest("unrelated")
        self.assertEqual(self.keys(query="%_"), ["100%_Done"])
        self.assertEqual(self.keys(query="exactname"), [])
        self.assertEqual(self.keys(source_id="unknown"), [])
        now = utc_now() + timedelta(seconds=1)
        self.store.save_job(
            ProcessingJob(
                "latest-job",
                "tenant",
                "process_document",
                first.id,
                status=JobStatus.FAILED,
                created_at=now,
                updated_at=now,
            )
        )
        self.assertEqual(self.keys(job_status=JobStatus.FAILED), ["100%_Done"])
        self.assertEqual(self.keys(job_status=JobStatus.QUEUED), ["unrelated"])

    def test_bounded_history_includes_deleted_and_never_loads_version_body(self):
        first, _ = self.ingest("history")
        middle, _ = self.ingest("history")
        latest, _ = self.ingest("history")
        self.service.delete_version(self.owner, middle.id)
        with patch.object(
            self.store,
            "get_version",
            side_effect=AssertionError("Full body lookup forbidden"),
        ):
            first_page = self.service.catalog.versions(self.owner, first.id, limit=2)
            second = self.service.catalog.versions(
                self.owner,
                latest.id,
                limit=2,
                before_version=first_page.next_before_version,
            )
        self.assertEqual([item.version for item in first_page.items], [3, 2])
        self.assertEqual(first_page.items[1].status, DocumentStatus.DELETED)
        self.assertEqual([item.version for item in second.items], [1])
        self.assertIsNone(second.next_before_version)

    def test_projection_never_returns_bodies_metadata_or_custom_quality_values(self):
        version, _ = self.ingest("metadata")
        private = "sensitive-body-marker" * 1000
        self.store.save_version(
            replace(
                version,
                cleaned_text=private,
                metadata={"secret": private},
                cleaning_report={"status": private, "findings": [private]},
            )
        )
        page = self.service.catalog.documents(self.owner)
        entry = page.items[0]
        self.assertIsNone(entry.quality_status)
        self.assertEqual(entry.original_storage, "inline")
        self.assertGreater(entry.original_size_bytes, 1)
        serialized = json.dumps(asdict(page), default=str)
        for value in (
            "sensitive-body-marker",
            "Private original",
            "cleaned_text",
            "metadata",
            "object_key",
            "findings",
        ):
            # The document key is deliberately not a forbidden field-name fixture.
            if value == "metadata":
                self.assertNotIn('"metadata":', serialized)
            else:
                self.assertNotIn(value, serialized)

    def test_remote_original_summary_uses_ledger_size_without_transport_read(self):
        backend = InMemoryObjectStore()
        remote = DataPlatformService(
            self.store, InMemoryIndexPublisher(), original_store=backend
        )
        version, _ = self.ingest("remote", service=remote)
        with patch.object(
            backend, "read", side_effect=AssertionError("No network from catalog")
        ):
            entry = remote.catalog.documents(self.owner).items[0]
        self.assertEqual(entry.original_storage, "remote")
        self.assertEqual(
            entry.original_size_bytes,
            len(
                b"Private original body; financially meaningful disclosure and provenance."
            ),
        )
        self.assertEqual(entry.raw_object_id, version.raw_object_id)

    def test_query_validation_and_history_integer_bounds(self):
        for kwargs in (
            {"limit": True},
            {"limit": 0},
            {"limit": 101},
            {"status": "draft"},
            {"job_status": "failed"},
            {"query": "\x00"},
            {"source_id": " "},
            {"after_key": "a" * 501},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                CatalogQuery(**kwargs)
        for cursor in (0, -1, True, 2147483648):
            with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                self.service.catalog.versions(
                    self.owner, "unknown", before_version=cursor
                )


class MemoryCatalogTests(CatalogContract, unittest.TestCase):
    def make_store(self):
        return InMemoryDataPlatformStore()


class SQLiteCatalogTests(CatalogContract, unittest.TestCase):
    def make_store(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        return SQLiteDataPlatformStore(self.database)

    def test_sql_projects_only_scalar_quality_and_body_size(self):
        version, _ = self.ingest("projection")
        statements = []
        self.database.connection.set_trace_callback(statements.append)
        self.service.catalog.documents(self.owner)
        self.service.catalog.versions(self.owner, version.id)
        selects = [item for item in statements if item.startswith("\nSELECT")]
        self.assertEqual(len(selects), 3)
        for statement in selects:
            self.assertNotIn("v.cleaned_text", statement)
            self.assertNotIn("metadata_json", statement)
            self.assertIn("json_extract", statement)
            self.assertIn("LIMIT", statement)

    def test_v6_marker_failure_rolls_back_both_indexes_and_preserves_v5_rows(self):
        connection = self.database.connection
        before = list(connection.execute("SELECT * FROM data_sources"))
        connection.executescript(
            "DROP INDEX idx_catalog_jobs_resource; DROP INDEX idx_catalog_versions_source; PRAGMA user_version = 5;"
        )

        class FailVersionMarker:
            def __getattr__(self, name):
                return getattr(connection, name)

            def execute(self, statement, *args):
                if statement == "PRAGMA user_version = 6":
                    raise sqlite3.OperationalError("Synthetic migration marker failure")
                return connection.execute(statement, *args)

        self.database.connection = FailVersionMarker()
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.database._create_schema()
        finally:
            self.database.connection = connection
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 5)
        self.assertEqual(list(connection.execute("SELECT * FROM data_sources")), before)
        self.assertEqual(
            list(
                connection.execute(
                    "SELECT name FROM sqlite_master WHERE name IN ('idx_catalog_jobs_resource', 'idx_catalog_versions_source')"
                )
            ),
            [],
        )
        self.database._create_schema()
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 13)


class CatalogApiTests(unittest.TestCase):
    def test_authenticated_projection_validation_history_and_hidden_identity(self):
        secret = "synthetic-catalog-verification-secret"
        app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        headers = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(Principal("tenant", "owner"))
        }
        peer = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(Principal("tenant", "peer"))
        }
        service = app.state.platform.data_service
        source = service.register_source(
            Principal("tenant", "owner"), name="API", kind=SourceKind.FILE
        )
        version, _ = service.ingest_text(
            Principal("tenant", "owner"),
            source_id=source.id,
            document_key="key",
            name="Report",
            text="Private original body for catalog API validation.",
        )
        database = service.register_source(
            Principal("tenant", "owner"), name="Finance", kind=SourceKind.DATABASE
        )
        snapshot, _ = service.ingest_text(
            Principal("tenant", "owner"),
            source_id=database.id,
            document_key="finance-key",
            name="Finance snapshot",
            text="Financial values prepared for this test.",
        )
        with TestClient(app) as client:
            self.assertEqual(client.get("/v1/data/documents").status_code, 401)
            response = client.get("/v1/data/documents", headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                {item["id"] for item in response.json()["items"]},
                {version.id, snapshot.id},
            )
            self.assertNotIn("Private original", response.text)
            self.assertEqual(
                client.get("/v1/data/documents", headers=peer).json()["items"], []
            )
            self.assertEqual(
                client.get(
                    f"/v1/data/documents/{version.id}/versions", headers=peer
                ).status_code,
                404,
            )
            self.assertEqual(
                client.get(
                    f"/v1/data/documents/{version.id}/versions", headers=headers
                ).status_code,
                200,
            )
            service.access.grant(
                Principal("tenant", "owner"), version, "peer", AccessRole.EDITOR
            )
            self.assertEqual(client.get("/v1/data/sources", headers=peer).json(), [])
            self.assertEqual(
                client.get(f"/v1/data/documents/{version.id}", headers=peer).json()[
                    "access_role"
                ],
                "editor",
            )
            for identity, category, expected in (
                (peer, "knowledge", [version.id]),
                (peer, "databases", []),
                (headers, "databases", [snapshot.id]),
                (headers, "knowledge", [version.id]),
            ):
                page = client.get(
                    "/v1/data/documents",
                    headers=identity,
                    params={"source_category": category, "limit": 1},
                ).json()
                self.assertEqual([item["id"] for item in page["items"]], expected)
                self.assertEqual(
                    [item["can_edit"] for item in page["items"]], [True] * len(expected)
                )
                self.assertIsNone(page["next_after_key"])
            for params in ({"limit": 0}, {"limit": 101}, {"status": "unknown"}):
                self.assertEqual(
                    client.get(
                        "/v1/data/documents", headers=headers, params=params
                    ).status_code,
                    422,
                )
            self.assertEqual(
                client.get(
                    f"/v1/data/documents/{version.id}/versions",
                    headers=headers,
                    params={"before_version": 2147483648},
                ).status_code,
                422,
            )
