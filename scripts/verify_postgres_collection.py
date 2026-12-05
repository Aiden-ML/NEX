"""Exercise PostgreSQL source collection on an isolated test database.

Read a JSON object with database_url from stdin. A disposable database owner
creates one synthetic schema and a restricted SELECT role. The verifier uses
that role through the normal source collection route and removes only its
fixture. No real source data or credentials are printed.
"""

import asyncio
import json
import secrets
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.postgres_collection import (
    PostgresCollectionAdapter,
    PostgresCollectionConfig,
    PostgresCollectionError,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


def require(condition, code):
    """Stop before interpreting a failed response as an accepted collection."""
    if not condition:
        raise RuntimeError(code)


def _bootstrap(connection, schema, role, password):
    reference = sql.Identifier(schema)
    user = sql.Identifier(role)
    sales = sql.Identifier(schema, "Sales Register")
    connection.execute(
        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(user, sql.Literal(password))
    )
    connection.execute(sql.SQL("CREATE SCHEMA {}").format(reference))
    connection.execute(
        sql.SQL(
            'CREATE TABLE {} ("period" text PRIMARY KEY, "net revenue" numeric NOT NULL)'
        ).format(sales)
    )
    connection.execute(
        sql.SQL("INSERT INTO {} VALUES ('Q2', 418.50), ('Q1', 1450.00)").format(sales)
    )
    connection.execute(
        sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(reference, user)
    )
    connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(sales, user))
    connection.execute(
        sql.SQL("CREATE TABLE {} (id integer)").format(
            sql.Identifier(schema, "restricted")
        )
    )
    connection.execute(
        sql.SQL("CREATE TABLE {} (id integer)").format(sql.Identifier(schema, "empty"))
    )
    connection.execute(
        sql.SQL("GRANT SELECT ON {} TO {}").format(
            sql.Identifier(schema, "empty"), user
        )
    )


async def _prove_api(config, report, directory):
    settings = AppSettings(database_path=str(directory / "platform.sqlite3"))
    principal = Principal("test-tenant", "source-owner")
    secret = secrets.token_urlsafe(32)
    auth = HmacBearerAuthenticator(secret)
    headers = {"Authorization": "Bearer " + auth.create_token(principal)}
    initial = create_app(
        settings, business_runtime=BusinessRuntime(CapabilityExecutor([]))
    )
    async with initial.router.lifespan_context(initial):
        source = initial.state.platform.data_service.register_source(
            principal, name="PG fixture", kind=SourceKind.DATABASE
        )
    bindings = directory / "bindings.json"
    bindings.write_text(
        json.dumps(
            [
                {
                    "tenant_id": principal.tenant_id,
                    "source_id": source.id,
                    "kind": "database",
                    "name": "sales.csv",
                    "postgres": {
                        "dsn": config.dsn,
                        "schema": config.schema,
                        "relation": config.relation,
                        "columns": config.columns,
                        "order_by": config.order_by,
                    },
                }
            ]
        ),
        encoding="utf-8",
    )
    configured = replace(
        settings,
        source_collection_bindings_file=str(bindings),
        auth_mode="bearer",
        auth_secret=secret,
    )
    app = create_app(
        configured, business_runtime=BusinessRuntime(CapabilityExecutor([]))
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        endpoint = f"/v1/data/sources/{source.id}/collect"
        response = await client.post(endpoint, headers=headers)
        require(response.status_code == 202, "collect_http_failed")
        version, job_id = response.json()["version"], response.json()["job_id"]
        artifact = app.state.platform.data_service.originals.resolve(
            principal.tenant_id, version["raw_object_id"]
        )
        report["checks"]["read_only_role_snapshot_preserved"] = (
            artifact.content
            == b'"period","net revenue"\n"Q1","1450.00"\n"Q2","418.50"\n'
        )
        repeat = await client.post(endpoint, headers=headers)
        require(repeat.status_code == 202, "repeat_collect_http_failed")
        report["checks"]["duplicate_snapshot_reuses_job"] = (
            repeat.json()["job_id"] == job_id
        )
        response = await client.post(
            f"/v1/data/documents/{version['id']}/process",
            headers=headers,
            json={"job_id": job_id},
        )
        require(response.status_code == 200, "snapshot_process_http_failed")
        chunks = app.state.platform.data_service._store.list_chunks(
            principal.tenant_id, version["id"]
        )
        report["checks"]["parsed_row_citation_preserved"] = any(
            "1450.00" in chunk.text and chunk.metadata["source_locator"]["row"] == 2
            for chunk in chunks
        )


def verify(dsn, report):
    """Provision only disposable fixtures and verify legitimate SELECT boundaries."""
    suffix = uuid4().hex
    schema, role, password = (
        "collection_" + suffix,
        "reader_" + suffix,
        secrets.token_urlsafe(32),
    )
    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as connection:
        with connection.transaction():
            _bootstrap(connection, schema, role, password)
        try:
            reader_dsn = make_conninfo(dsn, user=role, password=password)
            config = PostgresCollectionConfig(
                reader_dsn,
                schema,
                "Sales Register",
                ("period", "net revenue"),
                ("period",),
            )
            with TemporaryDirectory() as directory:
                asyncio.run(_prove_api(config, report, Path(directory)))
            for specimen, code in (
                (replace(config, max_rows=1), "row_limit"),
                (
                    replace(
                        config, relation="restricted", columns=("id",), order_by=("id",)
                    ),
                    "query_failed",
                ),
            ):
                try:
                    PostgresCollectionAdapter(specimen).capture()
                except PostgresCollectionError as error:
                    report["checks"][code + "_rejected"] = error.code == code
                else:
                    report["checks"][code + "_rejected"] = False
            empty = PostgresCollectionAdapter(
                replace(config, relation="empty", columns=("id",), order_by=("id",))
            ).capture()
            report["checks"]["empty_snapshot_explicit"] = (
                empty.row_count == 0 and empty.content == b'"id"\n'
            )
        finally:
            with connection.transaction():
                connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )
                connection.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
            report["checks"]["fixtures_removed"] = True


if __name__ == "__main__":
    report = {"checks": {}}
    try:
        verify(json.loads(sys.stdin.read(16384))["database_url"], report)
    except Exception as error:  # noqa: BLE001 - credentials and source data stay private
        report["error_type"] = type(error).__name__
    report["passed"] = (
        "error_type" not in report
        and bool(report["checks"])
        and all(report["checks"].values())
    )
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
