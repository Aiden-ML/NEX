"""Native Agent database tools reuse actual ACLs, complete aggregates and safe inputs."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from agentic_rag.api.database_connections import create_database_connections_router
from agentic_rag.api.semantic_models import create_semantic_router
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.postgres_collection import PostgresCollectionSnapshot
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteIndexPublisher,
)
from agentic_rag.runtime.data_capabilities import register_data_capabilities
from agentic_rag.runtime.database_connections import (
    DatabaseConnections,
    DatabaseConnectionStore,
)
from agentic_rag.runtime.semantic_models import SemanticModels


class DataCapabilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = SQLiteDatabase(Path(folder.name) / "database-tools.db")
        self.addCleanup(self.db.close)
        self.data = DataPlatformService(
            SQLiteDataPlatformStore(self.db), SQLiteIndexPublisher(self.db)
        )
        self.owner, self.reader = Principal("one", "alice"), Principal("one", "bob")
        self.source = self.data.register_source(
            self.owner, name="Financial view", kind=SourceKind.DATABASE
        )
        self.connections = DatabaseConnections(
            DatabaseConnectionStore(self.db, "synthetic-tool-test-secret"), self.data
        )
        self.connections.configure(
            self.owner,
            self.source.id,
            {
                "host": "fixture.invalid",
                "port": 5432,
                "database": "fixture",
                "username": "fixture_reader",
                "password": "private-fixture-value",
                "schema": "public",
                "relation": "approved_view",
                "columns": ["id", "department", "amount"],
                "order_by": ["id"],
                "sslmode": "prefer",
                "max_rows": 1000,
            },
        )
        self.models = SemanticModels(self.db, self.connections)
        self.model = self.models.save(
            self.owner,
            self.source.id,
            {
                "name": "Department totals",
                "dimensions": ["department"],
                "metrics": [{"name": "total", "operation": "sum", "column": "amount"}],
            },
            True,
        )
        self.executor = CapabilityExecutor(
            register_data_capabilities(self.connections, self.models)
        )
        self.capture = PostgresCollectionSnapshot(
            b"id,department,amount\n1,finance,480.10\n2,finance,960.20\n", 2
        )

    def grant(self):
        self.data.access.grant(
            self.owner, self.source, self.reader.user_id, AccessRole.READER
        )

    async def execute(self, name, arguments, principal=None):
        return (
            await self.executor.execute(name, arguments, principal or self.reader)
        ).output

    async def test_catalog_and_queries_never_leak_foreign_private_columns_or_credentials(
        self,
    ):
        self.assertEqual(
            [],
            (await self.execute("list_data_resources", {})).structured_data[
                "databases"
            ],
        )
        self.grant()
        catalog = (await self.execute("list_data_resources", {})).structured_data
        self.assertEqual(self.source.id, catalog["databases"][0]["id"])
        self.assertEqual(self.model["id"], catalog["semantic_models"][0]["id"])
        for secret in (
            "private-fixture-value",
            "fixture.invalid",
            "fixture_reader",
            "approved_view",
        ):
            self.assertNotIn(secret, str(catalog))
        with patch(
            "agentic_rag.runtime.database_connections.PostgresCollectionAdapter.capture",
            return_value=self.capture,
        ):
            result = await self.execute(
                "query_database", {"source_id": self.source.id, "limit": 1}
            )
            self.assertEqual("partial", result.status)
            self.assertEqual(2, result.structured_data["row_count"])
            self.assertEqual(
                [["1", "finance", "480.10"]], result.structured_data["rows"]
            )
            self.assertTrue(result.evidence[0].metadata["kind"] == "database_query")
            computed = await self.execute(
                "query_semantic_model", {"model_id": self.model["id"]}
            )
            self.assertEqual("1440.30", computed.structured_data["rows"][0]["total"])
            self.assertTrue(computed.structured_data["complete"])
            self.assertFalse(computed.structured_data["cache_hit"])
            cached = await self.execute(
                "query_semantic_model", {"model_id": self.model["id"]}
            )
            self.assertTrue(cached.structured_data["cache_hit"])
        foreign = await self.execute(
            "list_data_resources", {}, Principal("two", "alice")
        )
        self.assertEqual([], foreign.structured_data["databases"])
        self.assertEqual([], foreign.structured_data["semantic_models"])

    async def test_cache_and_capture_cannot_bypass_revocation(self):
        self.grant()
        with patch(
            "agentic_rag.runtime.database_connections.PostgresCollectionAdapter.capture",
            return_value=self.capture,
        ):
            await self.execute("query_semantic_model", {"model_id": self.model["id"]})
        self.data.access.revoke(self.owner, self.source, self.reader.user_id)
        with self.assertRaises(CapabilityError) as denied:
            await self.execute("query_semantic_model", {"model_id": self.model["id"]})
        self.assertEqual("data_access_denied", denied.exception.code)
        self.grant()

        def revoke():
            self.data.access.revoke(self.owner, self.source, self.reader.user_id)
            return self.capture

        with (
            patch(
                "agentic_rag.runtime.database_connections.PostgresCollectionAdapter.capture",
                side_effect=revoke,
            ),
            self.assertRaises(CapabilityError) as denied,
        ):
            await self.execute("query_database", {"source_id": self.source.id})
        self.assertEqual("data_access_denied", denied.exception.code)

    async def test_connection_config_validation_returns_a_fixed_detail(self):
        app = FastAPI()
        app.include_router(
            create_database_connections_router(self.connections, lambda: self.owner)
        )
        schema = app.openapi()
        put = schema["paths"]["/v1/data/sources/{source_id}/connection"]["put"]
        error_schema = put["responses"]["422"]["content"]["application/json"]["schema"]
        error_model = error_schema["$ref"].rsplit("/", 1)[-1]
        self.assertEqual(
            "string",
            schema["components"]["schemas"][error_model]["properties"]["detail"][
                "type"
            ],
        )
        path = f"/v1/data/sources/{self.source.id}"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            saved = await client.get(path + "/connection")
            self.assertEqual(200, saved.status_code)
            invalid = await client.put(path + "/connection", json={"columns": []})
            self.assertEqual(422, invalid.status_code)
            self.assertEqual(
                {"detail": "Invalid database connection or configured columns"},
                invalid.json(),
            )
            unchanged = await client.get(path + "/connection")
            self.assertEqual(saved.json(), unchanged.json())
            query = await client.post(path + "/query", json={"limit": 201})
            self.assertEqual(422, query.status_code)
            self.assertEqual(["body", "limit"], query.json()["detail"][0]["loc"])

    async def test_http_queries_reject_a_connection_change_without_using_the_new_view(
        self,
    ):
        self.grant()

        def reader():
            return self.reader

        app = FastAPI()
        app.include_router(create_database_connections_router(self.connections, reader))
        app.include_router(create_semantic_router(self.models, reader))
        capture = self.connections.capture

        async def reconfigure_and_capture(
            principal, source_id, *, expected_revision=None
        ):
            _, config = self.connections.store.load(principal.tenant_id, source_id)
            self.connections.configure(
                self.owner, source_id, {**config, "relation": "replacement_view"}
            )
            return await capture(
                principal, source_id, expected_revision=expected_revision
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            endpoints = (
                (
                    f"/v1/data/sources/{self.source.id}/query",
                    [["1", "finance", "480.10"], ["2", "finance", "960.20"]],
                ),
                (
                    f"/v1/data/semantic-models/{self.model['id']}/query",
                    [{"department": "finance", "total": "1440.30"}],
                ),
            )
            for path, rows in endpoints:
                with self.subTest(path=path):
                    request = {"filters": {"department": "finance"}}
                    with (
                        patch.object(
                            self.connections,
                            "capture",
                            side_effect=reconfigure_and_capture,
                        ),
                        patch(
                            "agentic_rag.runtime.database_connections.PostgresCollectionAdapter.capture",
                            return_value=self.capture,
                        ) as upstream,
                    ):
                        changed = await client.post(path, json=request)
                        self.assertEqual(changed.status_code, 409, changed.text)
                        upstream.assert_not_called()

                    with patch(
                        "agentic_rag.runtime.database_connections.PostgresCollectionAdapter.capture",
                        return_value=self.capture,
                    ):
                        retried = await client.post(path, json=request)
                    self.assertEqual(retried.status_code, 200, retried.text)
                    self.assertEqual(retried.json()["rows"], rows)

    async def test_sql_scope_and_formula_overrides_are_rejected_before_driver_call(
        self,
    ):
        self.grant()
        with patch(
            "agentic_rag.runtime.database_connections.PostgresCollectionAdapter.capture"
        ) as capture:
            for payload in (
                {"sql": "DELETE FROM records"},
                {"relation": "records"},
                {"tenant_id": "other"},
                {"limit": 201},
            ):
                with self.assertRaises(CapabilityError) as invalid:
                    await self.execute(
                        "query_database", {"source_id": self.source.id, **payload}
                    )
                self.assertEqual("invalid_input", invalid.exception.code)
            with self.assertRaises(CapabilityError):
                await self.execute(
                    "query_semantic_model",
                    {"model_id": self.model["id"], "metrics": ["private"]},
                )
            with self.assertRaises(CapabilityError) as invalid:
                await self.execute(
                    "query_database",
                    {
                        "source_id": self.source.id,
                        "filters": {"private_note": "secret"},
                    },
                )
            self.assertEqual("data_query_failed", invalid.exception.code)
            capture.assert_not_called()

    async def test_paused_model_is_unavailable_without_removing_database_view(self):
        self.grant()
        self.models.save(
            self.owner,
            self.source.id,
            self.model["definition"],
            False,
            self.model["id"],
            self.model["revision"],
        )
        catalog = (await self.execute("list_data_resources", {})).structured_data
        self.assertEqual([], catalog["semantic_models"])
        self.assertEqual(1, len(catalog["databases"]))
        with self.assertRaises(CapabilityError) as denied:
            await self.execute("query_semantic_model", {"model_id": self.model["id"]})
        self.assertEqual("data_access_denied", denied.exception.code)
