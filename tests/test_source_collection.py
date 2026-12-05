"""Exercise deployed source bindings with actual HTTP, intake, and HTML parsing."""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

HTML = b"""<!doctype html><html>
<head><title>Do not index title</title></head>
<nav>Do not index navigation</nav>
<h1>Quarterly results</h1>
<p>Sales &amp; revenue: 1450 CNY for the current quarter across four warehouses. Contact fixture@example.invalid for more details.</p>
<script>Do not index script</script>
<table><tr><td>Operating cash flow</td><td>418 CNY</td></tr></table>
</html>"""


class SourceCollectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_bound_sources_collect_actual_bytes_and_enforce_source_acl(self):
        calls = []

        class FixtureHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append((self.path, self.headers.get("Authorization")))
                if self.path == "/redirect":
                    self.send_response(302)
                    self.send_header("Location", "/report")
                    self.end_headers()
                    return
                body, content_type = (
                    (HTML, "text/html; charset=utf-8")
                    if self.path == "/report"
                    else (b"id,revenue\nQ1,1450\n", "text/csv")
                )
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        with TemporaryDirectory() as directory:
            await self._exercise(Path(directory), server.server_port, calls)

    async def _exercise(self, directory, port, calls):
        binding_path = directory / "bindings.json"
        secret = "synthetic-testing-secret-for-collection"
        auth = HmacBearerAuthenticator(secret)
        principal = Principal("tenant", "owner")
        owner = {"Authorization": "Bearer " + auth.create_token(principal)}
        reader = {
            "Authorization": "Bearer "
            + auth.create_token(Principal("tenant", "reader"))
        }
        source_ids = {
            "web": "report-source",
            "enterprise_system": "export-source",
            "redirect": "redirect-source",
        }
        bindings = []
        for kind, source_id in source_ids.items():
            target = {
                "web": "report",
                "enterprise_system": "export",
                "redirect": "redirect",
            }[kind]
            bindings.append(
                {
                    "tenant_id": "tenant",
                    "source_id": source_id,
                    "kind": "web" if kind == "redirect" else kind,
                    "name": target,
                    "http": {
                        "url": f"http://127.0.0.1:{port}/{target}",
                        "content_type": "text/csv"
                        if kind == "enterprise_system"
                        else "text/html",
                        "token": "synthetic-export-token"
                        if kind == "enterprise_system"
                        else None,
                    },
                }
            )
        binding_path.write_text(json.dumps(bindings), encoding="utf-8")
        app = create_app(
            AppSettings(
                database_path=":memory:",
                auth_mode="bearer",
                auth_secret=secret,
                source_collection_bindings_file=str(binding_path),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            for config in bindings:
                with patch(
                    "agentic_rag.data_platform.service.new_id",
                    return_value=config["source_id"],
                ):
                    source = await client.post(
                        "/v1/data/sources",
                        headers=owner,
                        json={
                            "kind": config["kind"],
                            "name": config["name"],
                            "endpoint": "https://ignored.invalid/",
                        },
                    )
                self.assertEqual(source.status_code, 201)
            web = f"/v1/data/sources/{source_ids['web']}/collect"
            self.assertEqual((await client.post(web, headers=reader)).status_code, 403)
            self.assertEqual(calls, [])
            first = await client.post(web, headers=owner)
            self.assertEqual(first.status_code, 202)
            version = first.json()["version"]
            job_id = first.json()["job_id"]
            service = app.state.platform.data_service
            self.assertEqual(
                service.originals.resolve("tenant", version["raw_object_id"]).content,
                HTML,
            )
            process = await client.post(
                f"/v1/data/documents/{version['id']}/process",
                headers=owner,
                json={"job_id": job_id},
            )
            self.assertEqual(process.status_code, 200)
            text = process.json()["cleaned_text"]
            self.assertIn("Sales & revenue: 1450", text)
            self.assertIn("[REDACTED_EMAIL]", text)
            self.assertIn("Operating cash flow | 418", text)
            self.assertNotIn("Do not index", text)
            chunks = service._store.list_chunks("tenant", version["id"])
            self.assertIn(
                5, {chunk.metadata["source_locator"]["line"] for chunk in chunks}
            )
            duplicate = await client.post(web, headers=owner)
            self.assertEqual(duplicate.json()["job_id"], job_id)
            self.assertNotIn("cleaned_text", duplicate.json()["version"])
            export = await client.post(
                f"/v1/data/sources/{source_ids['enterprise_system']}/collect",
                headers=owner,
            )
            self.assertEqual(export.status_code, 202)
            redirect = await client.post(
                f"/v1/data/sources/{source_ids['redirect']}/collect", headers=owner
            )
            self.assertEqual(redirect.status_code, 502)
            self.assertEqual(redirect.json()["collection_error"], "source_http_302")
            self.assertEqual(
                calls,
                [
                    ("/report", None),
                    ("/report", None),
                    ("/export", "Bearer synthetic-export-token"),
                    ("/redirect", None),
                ],
            )
