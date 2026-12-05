"""Check a real PDF through authenticated intake, parsing, cleaning and SQLite.

Run with --pdf PATH and optional --expected-text/--expected-page positive control.
Creates a temporary local database and synthetic authenticated tenant; retains no
database afterward. Does not start Docker, call models or exercise remote indexes.
Output contains checks, hashes and counts, never file text or credentials.
"""

import argparse
import asyncio
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.parsing import ParseLimits
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


def read_input(path: str) -> bytes:
    """Read at most the intake limit plus one byte; never load an unbounded file."""
    with Path(path).open("rb") as stream:
        return stream.read(ParseLimits().max_bytes + 1)


async def verify(arguments: argparse.Namespace) -> dict:
    """Exercise the actual file router and parser; assert persisted provenance."""
    content = await asyncio.to_thread(read_input, arguments.pdf)
    if len(content) > ParseLimits().max_bytes:
        raise ValueError("File exceeds the configured size limit")
    with TemporaryDirectory() as directory:
        secret = uuid4().hex
        app = create_app(
            AppSettings(
                database_path=str(Path(directory) / "acceptance.db"),
                auth_mode="bearer",
                auth_secret=secret,
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        principal = Principal("file-acceptance", "owner")
        headers = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(principal)
        }
        started = perf_counter()
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://acceptance"
            ) as client,
        ):
            source = await client.post(
                "/v1/data/sources",
                headers=headers,
                json={"name": "File acceptance", "kind": "file"},
            )
            source.raise_for_status()
            uploaded = await client.post(
                "/v1/data/documents/file",
                params={
                    "source_id": source.json()["id"],
                    "document_key": "real-pdf",
                    "name": "report.pdf",
                },
                headers={**headers, "Content-Type": "application/pdf"},
                content=content,
            )
            uploaded.raise_for_status()
            body = uploaded.json()
            version_id, job_id = body["version"]["id"], body["job_id"]
            processed = await client.post(
                f"/v1/data/documents/{version_id}/process",
                headers=headers,
                json={"job_id": job_id},
            )
            job = await client.get(f"/v1/data/jobs/{job_id}", headers=headers)
            metadata = await client.get(
                f"/v1/data/documents/{version_id}", headers=headers
            )
            lineage = await client.get(
                f"/v1/data/documents/{version_id}/lineage", headers=headers
            )
            for response in (job, metadata, lineage):
                response.raise_for_status()
            # Inspect actual persistence as a test assertion; public HTTP never exposes raw bytes.
            store = app.state.platform.data_service._store
            raw = store.get_raw_object(
                principal.tenant_id, body["version"]["raw_object_id"]
            )
            chunks = store.list_chunks(principal.tenant_id, version_id)
            sha = hashlib.sha256(content).hexdigest()
            checks = {
                "binary_upload_accepted": uploaded.status_code == 202,
                "processing_http_success": processed.status_code == 200,
                "raw_bytes_unchanged": raw.content == content,
                "raw_checksum_matches": raw.sha256 == sha,
                "succeeded_job": job.json()["status"] == "succeeded",
                "chunks_have_source_pages": bool(chunks)
                and all(
                    item.metadata.get("page_reference_source") == "pdf_parser"
                    for item in chunks
                ),
                "document_inspection_has_no_body": "cleaned_text"
                not in metadata.json(),
                "parsing_provenance_in_lineage": any(
                    event["metadata"].get("parsing", {}).get("source_sha256") == sha
                    for event in lineage.json()
                ),
            }
            if arguments.expected_text:
                checks["known_source_page_match"] = any(
                    arguments.expected_text in item.text
                    and item.metadata.get("page_number") == arguments.expected_page
                    for item in chunks
                )
            return {
                "scope": "authenticated_asgi_real_pdf_sqlite_pipeline",
                "passed": all(checks.values()),
                "checks": checks,
                "source_sha256": sha,
                "source_bytes": len(content),
                "parsing": metadata.json()["metadata"].get("parsing"),
                "chunks": len(chunks),
                "job_status": job.json()["status"],
                "elapsed_seconds": round(perf_counter() - started, 3),
                "limits": "No model, remote index, deployment or memory-ceiling acceptance",
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--expected-text")
    parser.add_argument("--expected-page", type=int)
    arguments = parser.parse_args()
    if bool(arguments.expected_text) != bool(arguments.expected_page):
        parser.error("Supply expected text and page together")
    try:
        report = asyncio.run(verify(arguments))
    except Exception as exc:  # noqa: BLE001 - do not print document content or credentials
        report = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
