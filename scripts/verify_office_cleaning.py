"""Real remote Data-Juicer and Office/CSV -> PG/Redis worker acceptance.

stdin JSON: database_url,redis_url,cleaning_url,cleaning_token. Use EMPTY disposable
PostgreSQL and isolated Redis. Caller starts the real pinned gateway separately;
this verifier never substitutes an operator or transport. Creates a random SQL
schema/stream and synthetic files, cleans on failure. Backend HTTP uses actual
ASGI; cleaning traverses TCP. Output excludes text, secrets and provider bodies.
This proves the SQL index path, not PipesHub, remote OCR or production capacity.
"""

import hashlib
import io
import json
import logging
import sys
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
import psycopg
import redis
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.parsing import DOCX_TYPE, XLSX_TYPE
from agentic_rag.data_platform.remote_cleaning import (
    DataJuicerTextCleaner,
    RemoteCleaningConfig,
)
from agentic_rag.data_platform.worker import DataPlatformWorker
from agentic_rag.integrations.data_juicer_service import REVISION
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

TEXT = "FranÃ§ais Ａ\u00a0Ｂ: operating revenue, profit, cash flow and attributable earnings. "


def require(condition):
    """Fail under -O without raw values in diagnostics."""
    if not condition:
        raise AssertionError("Office/remote-cleaning acceptance condition failed")


def fixtures():
    """Generate real minimal files using official parsers' document libraries."""
    document = Document()
    document.add_paragraph(TEXT)
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "营业收入"
    table.cell(0, 1).text = "170,899,152,276.34"
    word = io.BytesIO()
    document.save(word)
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "利润表"
    worksheet.append(["营业收入", 170899152276.34])
    worksheet.append([TEXT, "=B1*2"])
    spreadsheet = io.BytesIO()
    workbook.save(spreadsheet)
    workbook.close()
    return (
        (DOCX_TYPE, word.getvalue(), "docx"),
        (XLSX_TYPE, spreadsheet.getvalue(), "xlsx"),
        (
            "text/csv",
            ('项目,收入,备注\n收入,"170,899,152,276.34","' + TEXT + '"\n').encode(),
            "csv",
        ),
    )


def verify(configuration, checks, counts):
    identity = uuid4().hex
    schema, stream, group = (
        f"office_{identity}",
        f"office:{identity}",
        f"office-{identity}",
    )
    remote = RemoteCleaningConfig(
        configuration["cleaning_url"], configuration["cleaning_token"]
    )
    cleaner = DataJuicerTextCleaner(remote)
    try:
        value = cleaner.clean(
            TEXT + "Contact alice@example.com for the audited disclosure."
        )
        require("Français A B" in value.text and "alice@example.com" not in value.text)
        require(value.report.preprocessors[0].upstream_revision == REVISION)
        checks["real_tcp_native_operators_then_local_pii_and_quality"] = True
    finally:
        cleaner.close()
    with httpx.Client(timeout=3, trust_env=False, follow_redirects=False) as client:
        denied = client.post(remote.endpoint, json={"text": TEXT})
        require(denied.status_code == 401)
        extra = client.post(
            remote.endpoint,
            headers={"Authorization": "Bearer " + remote.token},
            json={"text": TEXT, "recipe": "arbitrary"},
        )
        require(extra.status_code == 422)
        checks["gateway_authentication_and_no_arbitrary_recipe"] = True
    with ExitStack() as resources:
        admin_dsn = make_conninfo(
            configuration["database_url"],
            connect_timeout=5,
            options="-cstatement_timeout=10000 -clock_timeout=5000",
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
                configuration["redis_url"], socket_connect_timeout=3, socket_timeout=3
            )
        )
        require(queue.ping() and not queue.exists(stream))
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def cleanup():
            try:
                queue.delete(stream)
                checks["stream_cleaned"] = not queue.exists(stream)
            finally:
                admin.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema))
                )
                checks["schema_cleaned"] = (
                    admin.execute(
                        "SELECT COUNT(*) FROM pg_namespace WHERE nspname=%s", (schema,)
                    ).fetchone()[0]
                    == 0
                )

        resources.callback(cleanup)
        owner = Principal("tenant-" + identity, "owner")
        secret = uuid4().hex
        settings = AppSettings(
            database_url=make_conninfo(
                admin_dsn,
                options=f"-csearch_path={schema} -cstatement_timeout=10000 -clock_timeout=5000",
            ),
            database_connect_retries=0,
            queue_url=configuration["redis_url"],
            queue_stream=stream,
            queue_group=group,
            auth_mode="bearer",
            auth_secret=secret,
            remote_cleaning=remote,
        )
        headers = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(owner)
        }
        versions = []
        with TemporaryDirectory(prefix="office-native-") as temporary:
            app = create_app(
                settings, business_runtime=BusinessRuntime(CapabilityExecutor([]))
            )
            with TestClient(app) as client:
                state = app.state.platform
                source = client.post(
                    "/v1/data/sources",
                    headers=headers,
                    json={"name": "Office native", "kind": "file"},
                )
                require(source.status_code == 201)
                source_id = source.json()["id"]
                worker = DataPlatformWorker(
                    state.data_service,
                    state.queue,
                    consumer="office-native",
                    heartbeat_path=str(Path(temporary) / "heartbeat"),
                )
                for mime, content, key in fixtures():
                    response = client.post(
                        "/v1/data/documents/file",
                        headers={**headers, "Content-Type": mime},
                        params={
                            "source_id": source_id,
                            "document_key": key,
                            "name": "report." + key,
                        },
                        content=content,
                    )
                    require(response.status_code == 202)
                    payload = response.json()
                    require(worker.run_once(timeout_seconds=0))
                    version = state.data_service.get_version(
                        owner, payload["version"]["id"]
                    )
                    require(
                        version.status == "published"
                        and state.data_service.get_job(owner, payload["job_id"]).status
                        == "succeeded"
                    )
                    raw = state.data_service._store.get_raw_object(
                        owner.tenant_id, version.raw_object_id
                    )
                    require(
                        raw.content == content
                        and raw.sha256 == hashlib.sha256(content).hexdigest()
                    )
                    require("Français" in version.cleaned_text)
                    require(
                        "170899152276.34" in version.cleaned_text
                        or "170,899,152,276.34" in version.cleaned_text
                    )
                    chunks = state.data_service._store.list_chunks(
                        owner.tenant_id, version.id
                    )
                    require(
                        chunks
                        and all(
                            chunk.metadata["source_locator"]["format"] == key
                            for chunk in chunks
                        )
                    )
                    reports = version.cleaning_report.get(
                        "sections", [version.cleaning_report]
                    )
                    require(
                        all(
                            report["preprocessors"][0]["upstream_revision"] == REVISION
                            for report in reports
                        )
                    )
                    indexed = state.database.fetch_all(
                        "SELECT text FROM index_records WHERE document_version_id=?",
                        (version.id,),
                    )
                    require(
                        indexed
                        and "Français" in "\n".join(row["text"] for row in indexed)
                    )
                    checks[f"{key}_real_http_raw_worker_provenance_index"] = True
                    counts[key + "_chunks"] = len(chunks)
                    versions.append(version)
            app = create_app(
                replace(settings, queue_consumer="office-restart"),
                business_runtime=BusinessRuntime(CapabilityExecutor([])),
            )
            with TestClient(app):
                state = app.state.platform
                worker = DataPlatformWorker(
                    state.data_service,
                    state.queue,
                    consumer="office-restart",
                    heartbeat_path=str(Path(temporary) / "restart"),
                )
                for version in versions:
                    rebuilt, job = state.data_service.rebuild_document(
                        owner, version.id
                    )
                    require(worker.run_once(timeout_seconds=0))
                    result = state.data_service.get_version(owner, rebuilt.id)
                    require(
                        result.cleaned_text == version.cleaned_text
                        and result.raw_object_id == version.raw_object_id
                    )
                    require(
                        state.data_service.get_job(owner, job).status == "succeeded"
                    )
                checks["restart_rebuild_repeats_real_operators_and_reuses_raw"] = True
                require(queue.xpending(stream, group)["pending"] == 0)
                checks["all_real_redis_messages_acknowledged"] = True
                counts["worker_messages"] = 6


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    checks, counts = {}, {}
    try:
        require(len(sys.argv) == 1)
        verify(json.loads(sys.stdin.readline()), checks, counts)
    except Exception as error:  # noqa: BLE001 - private provider/error values stay in memory
        checks["completed"] = False
        counts[type(error).__name__] = 1
    else:
        checks["completed"] = True
    report = {"passed": all(checks.values()), "checks": checks, "counts": counts}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
