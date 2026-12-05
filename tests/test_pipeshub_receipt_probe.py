"""Exercise receipt loss through a real loopback relay and the native client."""

import asyncio
import hashlib
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agentic_rag.providers.pipeshub_blocks import PipesHubBlocksClient, TextBlock
from agentic_rag.providers.pipeshub_knowledge import KnowledgeApiError
from scripts.acceptance_blocks_reply import BlocksReplyLoss

TOKEN = "synthetic-fixture-token"


class BlocksReplyLossTests(unittest.IsolatedAsyncioTestCase):
    def test_connector_origin_must_be_https_or_plaintext_loopback(self):
        for origin in ("https://fixture.invalid:8443/", "http://127.0.0.1:18088"):
            with self.subTest(origin=origin):
                BlocksReplyLoss(origin, TOKEN)
        for origin in (
            "http://fixture.invalid",
            "https://user@fixture.invalid",
            "https://fixture.invalid/kb",
            "https://fixture.invalid/?",
            "https://fixture.invalid/#",
            "https://fixture.invalid:0",
            "https://fixture.invalid:65536",
        ):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                BlocksReplyLoss(origin, TOKEN)

    async def test_bound_owner_only_then_drop_committed_receipt_and_replay(self):
        requests = []

        class ConnectorHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(body)
                created = len(requests) == 1
                stored = {"blocks": body["blocks"]["blocks"], "push_format": 1}
                content = json.dumps(stored, separators=(",", ":")).encode()
                receipt = json.dumps(
                    {
                        "recordId": "fixture-record",
                        "kbId": "fixture-kb",
                        "externalRecordId": body["externalRecordId"],
                        "version": body["version"],
                        "contentRev": hashlib.sha256(content).hexdigest()[:16],
                        "status": "created" if created else "unchanged",
                        "contentChanged": created,
                        "schemaId": None,
                        "event": "newRecord" if created else None,
                        "indexingStatus": "QUEUED",
                    }
                ).encode()
                self.send_response(201 if created else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(receipt)))
                self.end_headers()
                self.wfile.write(receipt)

            def log_message(self, format, *args):
                return None

        server = ThreadingHTTPServer(("127.0.0.1", 0), ConnectorHandler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        async with BlocksReplyLoss(
            f"http://127.0.0.1:{server.server_port}", TOKEN
        ) as relay:
            client = PipesHubBlocksClient(relay.url)
            self.addCleanup(client.close)

            async def push(token):
                return await asyncio.to_thread(
                    client.push_text_blocks,
                    token,
                    "fixture-kb",
                    external_record_id="fixture-external-id",
                    version=1,
                    record_name="Acceptance synthetic version",
                    blocks=[TextBlock("Verified content")],
                )

            with self.assertRaises(KnowledgeApiError):
                await push("wrong-fixture-token")
            self.assertEqual(requests, [])
            with self.assertRaises(KnowledgeApiError):
                await push(TOKEN)
            self.assertEqual(len(requests), 1)
            result = await push(TOKEN)
            self.assertEqual(result.status, "unchanged")
            self.assertEqual(relay.push_count, 2)
            self.assertEqual(requests[0], requests[1])
            self.assertEqual(relay.dropped.receipt.record_id, result.record_id)
            self.assertEqual(relay.replayed.receipt, result)
            self.assertEqual(
                relay.dropped.request_sha256, relay.replayed.request_sha256
            )
