"""Exercise managed connections against a dedicated, opt-in PostgreSQL fixture."""

import os
import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

TEST_DSN = os.getenv("NEX_DATABASE_TEST_DSN")


@unittest.skipUnless(
    TEST_DSN, "Requires an explicitly provided disposable PostgreSQL fixture"
)
class DatabaseConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.secret = "database-connection-isolated-test-only"
        self.settings = AppSettings(
            database_path=str(Path(directory) / "connections.db"),
            auth_mode="bearer",
            auth_secret=self.secret,
        )
        self.app = create_app(
            self.settings, business_runtime=BusinessRuntime(CapabilityExecutor([]))
        )
        await self.stack.enter_async_context(self.app.router.lifespan_context(self.app))
        self.client = await self.stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://test"
            )
        )
        auth = HmacBearerAuthenticator(self.secret)
        self.owner = {
            "Authorization": "Bearer " + auth.create_token(Principal("org", "owner"))
        }
        self.peer = {
            "Authorization": "Bearer " + auth.create_token(Principal("org", "peer"))
        }
        self.foreign = {
            "Authorization": "Bearer " + auth.create_token(Principal("other", "owner"))
        }
        self.schema = "qa_connections_" + uuid4().hex[:12]
        with psycopg.connect(TEST_DSN, autocommit=True) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema))
            )
            connection.execute(
                sql.SQL(
                    "CREATE TABLE {}.records (id integer PRIMARY KEY, department text, amount integer, private_note text)"
                ).format(sql.Identifier(self.schema))
            )
            connection.execute(
                sql.SQL(
                    "INSERT INTO {}.records VALUES (1,'finance',480,'private'),(2,'engineering',720,'private')"
                ).format(sql.Identifier(self.schema))
            )
            connection.execute(
                sql.SQL(
                    "CREATE VIEW {}.finance AS SELECT id,department,amount,current_setting('transaction_read_only') AS readonly FROM {}.records WHERE department='finance'"
                ).format(sql.Identifier(self.schema), sql.Identifier(self.schema))
            )
        self.addCleanup(self.remove_fixture)
        params = conninfo_to_dict(TEST_DSN)
        self.config = {
            "host": params["host"],
            "port": int(params.get("port", 5432)),
            "database": params["dbname"],
            "username": params["user"],
            "password": params.get("password", ""),
            "schema": self.schema,
            "relation": "finance",
            "columns": ["id", "department", "amount", "readonly"],
            "order_by": ["id"],
            "sslmode": "prefer",
            "max_rows": 1000,
        }
        created = await self.client.post(
            "/v1/data/sources",
            headers=self.owner,
            json={"name": "QA database", "kind": "database"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.source_id = created.json()["id"]
        self.path = "/v1/data/sources/" + self.source_id

    def remove_fixture(self):
        with psycopg.connect(TEST_DSN, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))
            )

    async def configure(self, **changes):
        result = await self.client.put(
            self.path + "/connection",
            headers=self.owner,
            json={**self.config, **changes},
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result

    async def test_connection_secret_persistence_and_real_readonly_query(self):
        saved = await self.configure()
        self.assertNotIn("password", saved.json())
        self.assertNotIn(self.config["password"], saved.text)
        stored = self.app.state.platform.database.fetch_one(
            "SELECT encrypted_config FROM managed_database_connections"
        )["encrypted_config"]
        self.assertNotIn(self.config["password"], stored)
        tested = await self.client.post(
            self.path + "/connection/test", headers=self.owner
        )
        self.assertEqual(tested.status_code, 200, tested.text)
        self.assertTrue(tested.json()["connected"])
        query = await self.client.post(
            self.path + "/query", headers=self.owner, json={}
        )
        self.assertEqual(query.status_code, 200, query.text)
        self.assertEqual(query.json()["rows"], [["1", "finance", "480", "on"]])
        # A separate API instance must decrypt the same configuration, without re-entering credentials.
        second = create_app(
            self.settings, business_runtime=BusinessRuntime(CapabilityExecutor([]))
        )
        await self.stack.enter_async_context(second.router.lifespan_context(second))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=second), base_url="http://test"
        ) as client:
            response = await client.post(
                self.path + "/connection/test", headers=self.owner
            )
            self.assertEqual(response.status_code, 200, response.text)

    async def test_authorized_view_columns_and_revocation_are_enforced(self):
        await self.configure()
        self.assertEqual(
            (
                await self.client.post(self.path + "/query", headers=self.peer, json={})
            ).status_code,
            403,
        )
        grant = self.path + "/permissions/peer"
        self.assertEqual(
            (
                await self.client.put(
                    grant, headers=self.owner, json={"role": "reader"}
                )
            ).status_code,
            204,
        )
        read = await self.client.post(
            self.path + "/query",
            headers=self.peer,
            json={"filters": {"department": "finance"}},
        )
        self.assertEqual(read.json()["rows"], [["1", "finance", "480", "on"]])
        self.assertEqual(
            (
                await self.client.get(self.path + "/connection", headers=self.peer)
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.put(
                    self.path + "/connection", headers=self.peer, json=self.config
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.post(
                    self.path + "/query", headers=self.foreign, json={}
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (await self.client.post(self.path + "/query", json={})).status_code, 401
        )
        for payload in (
            {"sql": "DELETE FROM records"},
            {"filters": {"private_note": "private"}},
            {"relation": "records"},
            {"limit": 201},
        ):
            response = await self.client.post(
                self.path + "/query", headers=self.peer, json=payload
            )
            self.assertEqual(response.status_code, 422, response.text)
        await self.client.delete(grant, headers=self.owner)
        self.assertEqual(
            (
                await self.client.post(self.path + "/query", headers=self.peer, json={})
            ).status_code,
            403,
        )

    async def test_saved_connection_collects_and_publishes_through_existing_pipeline(
        self,
    ):
        await self.configure()
        intake = await self.client.post(self.path + "/collect", headers=self.owner)
        self.assertEqual(intake.status_code, 202, intake.text)
        receipt = intake.json()
        version = receipt["version"]["id"]
        processed = await self.client.post(
            "/v1/data/documents/" + version + "/process",
            headers=self.owner,
            json={"job_id": receipt["job_id"]},
        )
        self.assertEqual(processed.status_code, 200, processed.text)
        preview = await self.client.get(
            "/v1/data/documents/" + version + "/preview", headers=self.owner
        )
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertIn("480", preview.json()["text"])
        self.assertNotIn("720", preview.json()["text"])

    async def semantic_model(self):
        await self.configure(relation="records", columns=["id", "department", "amount"])
        response = await self.client.post(
            "/v1/data/semantic-models",
            headers=self.owner,
            json={
                "source_id": self.source_id,
                "definition": {
                    "name": "Actual totals",
                    "dimensions": ["department"],
                    "metrics": [
                        {"name": "count", "operation": "count"},
                        {"name": "total", "operation": "sum", "column": "amount"},
                    ],
                },
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    async def test_semantic_aggregate_queries_actual_postgres_and_reuses_refreshable_cache(
        self,
    ):
        model = await self.semantic_model()
        path = "/v1/data/semantic-models/" + model["id"] + "/query"
        first = await self.client.post(path, headers=self.owner, json={})
        self.assertEqual(first.status_code, 200, first.text)
        result = first.json()
        self.assertEqual(
            result["rows"],
            [
                {"department": "engineering", "count": "1", "total": "720"},
                {"department": "finance", "count": "1", "total": "480"},
            ],
        )
        self.assertEqual(result["source_rows"], 2)
        self.assertTrue(result["read_only"])
        self.assertTrue(result["complete"])
        self.assertFalse(result["cache_hit"])
        self.assertTrue(
            (await self.client.post(path, headers=self.owner, json={})).json()[
                "cache_hit"
            ]
        )
        self.assertFalse(
            (
                await self.client.post(path, headers=self.owner, json={"refresh": True})
            ).json()["cache_hit"]
        )
        filtered = await self.client.post(
            path, headers=self.owner, json={"filters": {"department": "finance"}}
        )
        self.assertEqual(filtered.json()["matched_rows"], 1)
        self.assertEqual(filtered.json()["rows"][0]["total"], "480")

    async def test_semantic_cache_cannot_bypass_revocation_and_readers_cannot_edit(
        self,
    ):
        model = await self.semantic_model()
        path = "/v1/data/semantic-models/" + model["id"]
        await self.client.post(path + "/query", headers=self.owner, json={})
        self.assertEqual(
            (
                await self.client.get("/v1/data/semantic-models", headers=self.peer)
            ).json(),
            [],
        )
        grant = self.path + "/permissions/peer"
        await self.client.put(grant, headers=self.owner, json={"role": "reader"})
        cached = await self.client.post(path + "/query", headers=self.peer, json={})
        self.assertEqual(cached.status_code, 200, cached.text)
        self.assertTrue(cached.json()["cache_hit"])
        body = {
            "source_id": model["source_id"],
            "definition": model["definition"],
            "enabled": False,
            "revision": model["revision"],
        }
        self.assertEqual(
            (await self.client.put(path, headers=self.peer, json=body)).status_code, 403
        )
        await self.client.delete(grant, headers=self.owner)
        self.assertEqual(
            (
                await self.client.post(path + "/query", headers=self.peer, json={})
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.post(path + "/query", headers=self.foreign, json={})
            ).status_code,
            404,
        )
        self.assertEqual(
            (await self.client.put(path, headers=self.owner, json=body)).status_code,
            200,
        )
        self.assertEqual(
            (
                await self.client.post(path + "/query", headers=self.owner, json={})
            ).status_code,
            403,
        )
        self.assertEqual(
            (await self.client.put(path, headers=self.owner, json=body)).status_code,
            409,
        )

    async def test_semantic_limits_never_return_partial_totals(self):
        model = await self.semantic_model()
        await self.configure(
            relation="records", max_rows=1, columns=["id", "department", "amount"]
        )
        response = await self.client.post(
            "/v1/data/semantic-models/" + model["id"] + "/query",
            headers=self.owner,
            json={},
        )
        self.assertEqual(response.status_code, 502, response.text)
        self.assertEqual(response.json()["collection_error"], "row_limit")
        self.assertNotIn('"complete":true', response.text)

    async def test_invalid_config_and_provider_errors_do_not_disclose_credentials(self):
        for changes in (
            {"host": "host,other"},
            {"order_by": ["missing"]},
            {"columns": []},
            {"read_only": False},
        ):
            response = await self.client.put(
                self.path + "/connection",
                headers=self.owner,
                json={**self.config, **changes},
            )
            self.assertEqual(response.status_code, 422, response.text)
        await self.configure(relation="does_not_exist")
        response = await self.client.post(
            self.path + "/connection/test", headers=self.owner
        )
        self.assertEqual(response.status_code, 502, response.text)
        self.assertNotIn(self.config["password"], response.text)
        self.assertNotIn(self.config["username"], response.text)
        await self.configure(password=None)
        public = await self.client.get(self.path + "/connection", headers=self.owner)
        self.assertTrue(public.json()["has_password"])


if __name__ == "__main__":
    unittest.main()
