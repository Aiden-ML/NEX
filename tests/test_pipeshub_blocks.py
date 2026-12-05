"""Native blocks wire/receipt/security tests; real service acceptance is separate."""

import hashlib
import json
import unittest
from dataclasses import FrozenInstanceError

import httpx

from agentic_rag.providers.pipeshub_blocks import (
    CitationMetadata,
    PipesHubBlocksClient,
    TextBlock,
)
from agentic_rag.providers.pipeshub_knowledge import KnowledgeApiError

TOKEN = "synthetic-private-token"
KB_ID = "11111111-1111-4111-8111-111111111111"
RECORD_ID = "22222222-2222-5222-8222-222222222222"
EXTERNAL_ID = "nex:tenant~one.document_one"


def receipt(request, *, status="created", changed=True):
    """Project the actual service's PushResult; hash canonical text-only Stored."""
    body = json.loads(request.content)
    stored = {"blocks": body["blocks"]["blocks"], "push_format": 1}
    raw = json.dumps(stored, ensure_ascii=False, separators=(",", ":")).encode()
    return {
        "recordId": RECORD_ID,
        "kbId": KB_ID,
        "externalRecordId": body["externalRecordId"],
        "version": body["version"],
        "contentRev": hashlib.sha256(raw).hexdigest()[:16],
        "status": status,
        "contentChanged": changed,
        "schemaId": None,
        "event": "newRecord" if status == "created" else None,
        "indexingStatus": "QUEUED" if status == "created" else "COMPLETED",
    }


class ResponseStream(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks, self.closed, self.reads = chunks, False, 0

    def __iter__(self):
        for chunk in self.chunks:
            self.reads += 1
            yield chunk

    def close(self):
        self.closed = True


class BlocksClientTests(unittest.TestCase):
    def client(self, handler, **defaults):
        pool = httpx.Client(transport=httpx.MockTransport(handler), **defaults)
        self.addCleanup(pool.close)
        return PipesHubBlocksClient("https://connector.invalid:8088", client=pool)

    def push(self, client, **overrides):
        arguments = {
            "external_record_id": EXTERNAL_ID,
            "version": 1,
            "record_name": "NEX-document-one",
            "blocks": [TextBlock("cleaned disclosure")],
        }
        arguments.update(overrides)
        return client.push_text_blocks(TOKEN, KB_ID, **arguments)

    def test_native_connector_path_json_envelope_and_exact_citation_fields(self):
        requests = []

        def handler(request):
            requests.append(request)
            self.assertEqual(
                str(request.url),
                f"https://connector.invalid:8088/api/v1/kb/{KB_ID}/records",
            )
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.headers["content-type"], "application/json")
            self.assertEqual(request.headers["authorization"], "Bearer " + TOKEN)
            self.assertEqual(request.headers["accept-encoding"], "identity")
            self.assertEqual(
                request.extensions["timeout"],
                {"connect": 30, "read": 75, "write": 30, "pool": 30},
            )
            body = json.loads(request.content)
            self.assertEqual(
                body,
                {
                    "recordName": "中文年报",
                    "mimeType": "application/blocks",
                    "externalRecordId": EXTERNAL_ID,
                    "version": 0,
                    "blocksFormat": 1,
                    "sourceLastModifiedTimestamp": 123,
                    "blocks": {
                        "blocks": [
                            {
                                "index": 0,
                                "type": "text",
                                "format": "txt",
                                "data": "正文\n原样",
                                "citation_metadata": {
                                    "section_title": "财务",
                                    "page_number": 0,
                                    "line_number": 1,
                                    "paragraph_number": 2,
                                    "sheet_name": "利润表",
                                    "row_number": 3,
                                    "column_number": 4,
                                    "slide_number": 5,
                                },
                            },
                            {
                                "index": 1,
                                "type": "text",
                                "format": "txt",
                                "data": "next",
                            },
                        ]
                    },
                },
            )
            return httpx.Response(201, json=receipt(request))

        result = self.push(
            self.client(handler),
            version=0,
            record_name=" 中文年报 ",
            source_last_modified_timestamp=123,
            blocks=(
                TextBlock(
                    "正文\n原样", CitationMetadata("财务", 0, 1, 2, "利润表", 3, 4, 5)
                ),
                TextBlock("next"),
            ),
        )
        self.assertEqual(len(requests), 1)
        self.assertEqual(result.record_id, RECORD_ID)
        self.assertEqual(result.knowledge_base_id, KB_ID)
        self.assertEqual(result.external_record_id, EXTERNAL_ID)
        self.assertEqual(result.version, 0)
        self.assertEqual(result.status, "created")
        self.assertTrue(result.content_changed)
        self.assertEqual(result.event, "newRecord")
        self.assertEqual(result.indexing_status, "QUEUED")
        with self.assertRaises(FrozenInstanceError):
            result.version = 2

    def test_replay_keeps_external_id_and_same_body_without_internal_retries(self):
        requests = []

        def handler(request):
            requests.append(request)
            if len(requests) == 1:
                raise httpx.ReadTimeout(TOKEN, request=request)
            return httpx.Response(
                200, json=receipt(request, status="unchanged", changed=False)
            )

        client = self.client(handler)
        with self.assertRaises(KnowledgeApiError) as caught:
            self.push(client)
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual(len(requests), 1)
        result = self.push(client)
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0].content, requests[1].content)
        self.assertEqual(result.status, "unchanged")
        self.assertFalse(result.content_changed)

    def test_updated_metadata_only_and_content_changes_are_both_valid(self):
        for changed in (False, True):

            def handler(request, changed=changed):
                payload = receipt(request, status="updated", changed=changed)
                payload["event"] = "updateRecord" if changed else None
                return httpx.Response(200, json=payload)

            result = self.push(self.client(handler), version=2**53 - 1)
            self.assertEqual(result.version, 2**53 - 1)
            self.assertEqual(result.content_changed, changed)

    def test_empty_citation_omitted_and_empty_text_preserved(self):
        def handler(request):
            self.assertEqual(
                json.loads(request.content)["blocks"],
                {
                    "blocks": [
                        {"index": 0, "type": "text", "format": "txt", "data": ""},
                    ]
                },
            )
            return httpx.Response(201, json=receipt(request))

        self.push(self.client(handler), blocks=[TextBlock("", CitationMetadata())])

    def test_frozen_native_contract_canonical_vectors(self):
        """Golden results from independent importlib loading of upstream contract.

        Source SHA256: be8efdf4b4e9a6c25ceb2eddf0cb3182a9d2519ad1398ead45e37026edc7da3c.
        The independent check compared complete Stored bytes, then content_rev.
        Normal tests retain these vectors without importing the upstream tree.
        """
        vectors = (
            ([TextBlock("plain")], "58a6fab8ce823c53"),
            ([TextBlock("", CitationMetadata())], "9bb7235a979a0870"),
            (
                [TextBlock("text", CitationMetadata(section_title="", sheet_name=""))],
                "e54d073d76c569d6",
            ),
            (
                [
                    TextBlock(
                        "text",
                        CitationMetadata(
                            page_number=0,
                            line_number=0,
                            paragraph_number=0,
                            row_number=0,
                            column_number=0,
                            slide_number=0,
                        ),
                    )
                ],
                "cbe0cf3aa0eb430f",
            ),
            (
                [
                    TextBlock(
                        "正文", CitationMetadata("章节", 143, 0, 2, "利润表", 7, 3, 1)
                    )
                ],
                "6109632920f79927",
            ),
            ([TextBlock('中文\n\t\r\b\f\x00\x0b\u2028\u2029\\"')], "b9360ada5aeb5f71"),
            ([TextBlock("first"), TextBlock("second")], "27c02f11653018ae"),
        )
        citation_order = (
            "section_title",
            "page_number",
            "line_number",
            "paragraph_number",
            "sheet_name",
            "row_number",
            "column_number",
            "slide_number",
        )
        for blocks, native_rev in vectors:

            def handler(request, native_rev=native_rev):
                payload = json.loads(request.content)
                rows = payload["blocks"]["blocks"]
                for row in rows:
                    expected_order = ["index", "type", "format", "data"]
                    citation = row.get("citation_metadata")
                    if citation is not None:
                        expected_order.append("citation_metadata")
                        self.assertEqual(
                            tuple(citation),
                            tuple(key for key in citation_order if key in citation),
                        )
                    self.assertEqual(list(row), expected_order)
                    self.assertEqual(row["format"], "txt")
                result = receipt(request)
                result["contentRev"] = native_rev
                return httpx.Response(201, json=result)

            with self.subTest(content_rev=native_rev):
                result = self.push(self.client(handler), blocks=blocks)
                self.assertEqual(result.content_rev, native_rev)

    def test_core_response_fields_are_required_and_wrong_identity_is_uncertain(self):
        for field in (
            "recordId",
            "kbId",
            "externalRecordId",
            "version",
            "contentRev",
            "status",
            "contentChanged",
            "schemaId",
            "event",
            "indexingStatus",
        ):

            def handler(request, field=field):
                payload = receipt(request)
                del payload[field]
                return httpx.Response(201, json=payload)

            with (
                self.subTest(field=field),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.push(self.client(handler))
            self.assertTrue(caught.exception.uncertain)
        for field, value in (
            ("recordId", "a/b"),
            ("recordId", ""),
            ("kbId", "other-kb"),
            ("externalRecordId", "other-record"),
            ("version", 2),
            ("version", True),
            ("version", "1"),
            ("contentRev", "f" * 16),
            ("contentRev", "f" * 64),
            ("contentRev", None),
            ("status", "accepted"),
            ("status", []),
            ("contentChanged", 1),
            ("schemaId", "unexpected-schema"),
            ("event", "new_record"),
            ("event", TOKEN),
            ("indexingStatus", TOKEN),
        ):

            def handler(request, field=field, value=value):
                payload = receipt(request)
                payload[field] = value
                return httpx.Response(201, json=payload)

            with (
                self.subTest(field=field, value=value),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.push(self.client(handler))
            self.assertEqual(caught.exception.code, "invalid_blocks_response")
            self.assertTrue(caught.exception.uncertain)
            self.assertNotIn(TOKEN, str(caught.exception))

    def test_invalid_status_content_change_combinations_rejected(self):
        for status, changed, event in (
            ("created", False, None),
            ("unchanged", True, None),
            ("updated", False, "updateRecord"),
            ("created", True, "updateRecord"),
            ("updated", True, "newRecord"),
        ):

            def handler(request, status=status, changed=changed, event=event):
                payload = receipt(request, status=status, changed=changed)
                payload["event"] = event
                return httpx.Response(200, json=payload)

            with (
                self.subTest(status=status, changed=changed),
                self.assertRaises(KnowledgeApiError),
            ):
                self.push(self.client(handler))

    def test_malformed_success_cannot_be_accepted(self):
        for payload in (
            None,
            [],
            {},
            {"error": {"message": TOKEN}},
            {"recordId": RECORD_ID},
        ):
            with (
                self.subTest(payload=payload),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.push(
                    self.client(
                        lambda _, payload=payload: httpx.Response(200, json=payload)
                    )
                )
            self.assertTrue(caught.exception.uncertain)

    def test_http_errors_are_safe_nonretrying_and_do_not_read_secret_body(self):
        for status in (301, 307, 400, 401, 403, 404, 409, 413, 415, 422, 429, 500, 503):
            requests, stream = [], ResponseStream([TOKEN.encode()])

            def handler(request, status=status, stream=stream, requests=requests):
                requests.append(request)
                return httpx.Response(
                    status,
                    stream=stream,
                    headers={"location": "https://foreign.invalid"},
                )

            with (
                self.subTest(status=status),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.push(self.client(handler, follow_redirects=True))
            self.assertEqual(caught.exception.code, f"http_{status}")
            self.assertEqual(caught.exception.uncertain, status >= 500)
            self.assertEqual(len(requests), 1)
            self.assertTrue(stream.closed)
            self.assertEqual(stream.reads, 0)
            self.assertNotIn(TOKEN, str(caught.exception))

    def test_response_cap_encoding_json_mime_and_duplicate_keys(self):
        for body, headers, code in (
            (
                b"x" * (4 * 1024**2 + 1),
                {"content-type": "application/json"},
                "response_limit",
            ),
            (b"{}", {"content-type": "text/event-stream"}, "invalid_response_type"),
            (
                b"{}",
                {"content-type": "application/json", "content-encoding": "br"},
                "unsupported_encoding",
            ),
            (
                b'{"recordId":"a","recordId":"b"}',
                {"content-type": "application/json"},
                "transport_or_protocol",
            ),
            (
                b"not-json",
                {"content-type": "application/json"},
                "transport_or_protocol",
            ),
        ):
            stream = ResponseStream([body])
            with (
                self.subTest(code=code),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.push(
                    self.client(
                        lambda _, stream=stream, headers=headers: httpx.Response(
                            200, stream=stream, headers=headers
                        )
                    )
                )
            self.assertEqual(caught.exception.code, code)
            self.assertTrue(caught.exception.uncertain)
            self.assertTrue(stream.closed)

    def test_injected_defaults_cannot_redirect_or_add_credentials_and_close_is_owned(
        self,
    ):
        def handler(request):
            self.assertEqual(request.url.host, "connector.invalid")
            self.assertFalse(request.url.query)
            self.assertNotIn("x-secret", request.headers)
            self.assertEqual(request.headers["authorization"], "Bearer " + TOKEN)
            return httpx.Response(201, json=receipt(request))

        pool = httpx.Client(
            transport=httpx.MockTransport(handler),
            base_url="https://foreign.invalid",
            params={"key": TOKEN},
            auth=("u", "p"),
            headers={"x-secret": TOKEN},
        )
        self.addCleanup(pool.close)
        client = PipesHubBlocksClient("https://connector.invalid:8088", client=pool)
        self.push(client)
        client.close()
        self.assertFalse(pool.is_closed)

    def test_bad_origins_and_resource_identifiers_fail_before_http(self):
        for origin in (
            None,
            "",
            "ftp://host",
            "https://u:secret@host",
            "https://host/api/v1",
            "https://host?key=secret",
            "https://host#fragment",
            "https://host:0",
            "https://host\\escape",
        ):
            with self.subTest(origin=origin), self.assertRaises(ValueError) as caught:
                PipesHubBlocksClient(origin)
            self.assertNotIn("secret", str(caught.exception))
        client = self.client(lambda _: self.fail("Invalid input reached HTTP"))
        for identity in ("", "../escape", "a?token=x", "a/b", None):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                client.push_text_blocks(
                    TOKEN,
                    identity,
                    external_record_id=EXTERNAL_ID,
                    version=1,
                    record_name="name",
                    blocks=[TextBlock("text")],
                )

    def test_bad_names_external_ids_and_versions_never_reach_http(self):
        client = self.client(lambda _: self.fail("Invalid input reached HTTP"))
        for arguments in (
            {"version": True},
            {"version": -1},
            {"version": 2**53},
            {"version": "1"},
            {"version": 1.0},
            {"external_record_id": ""},
            {"external_record_id": "_leading"},
            {"external_record_id": "a/b"},
            {"external_record_id": "x\n"},
            {"external_record_id": "x" * 257},
            {"external_record_id": "a?x=y"},
            {"record_name": " "},
            {"record_name": "<b>name</b>"},
            {"record_name": "%s"},
            {"record_name": "x" * 256},
            {"record_name": None},
            {"record_name": "bad\ud800"},
            {"source_last_modified_timestamp": 0},
            {"source_last_modified_timestamp": True},
        ):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.push(client, **arguments)

    def test_bad_blocks_citations_and_payload_size_reject_without_network(self):
        client = self.client(lambda _: self.fail("Invalid input reached HTTP"))
        for blocks in (
            [],
            {},
            iter([TextBlock("text")]),
            ["text"],
            [TextBlock(1)],
            [TextBlock("x" * ((1 << 20) + 1))],
            [TextBlock("bad\ud800")],
            [TextBlock("x", {})],
            [TextBlock("x", CitationMetadata(page_number=True))],
            [TextBlock("x", CitationMetadata(row_number=-1))],
            [TextBlock("x", CitationMetadata(page_number="1"))],
            [TextBlock("x", CitationMetadata(sheet_name="x" * 1025))],
            [TextBlock("x", CitationMetadata(section_title="bad\ud800"))],
            [TextBlock("x")] * 100_001,
            [TextBlock("x" * (1 << 20))] * 16,
        ):
            with (
                self.subTest(kind=type(blocks).__name__),
                self.assertRaises(ValueError),
            ):
                self.push(client, blocks=blocks)

    def test_boundary_external_id_citation_size_and_text_size_are_accepted(self):
        result = self.push(
            self.client(lambda request: httpx.Response(201, json=receipt(request))),
            external_record_id="a" * 256,
            blocks=[
                TextBlock(
                    "x" * (1 << 20),
                    CitationMetadata(section_title="x" * 1024, page_number=2**53 - 1),
                )
            ],
        )
        self.assertEqual(result.external_record_id, "a" * 256)

    def test_owned_pool_close_and_invalid_tokens(self):
        client = PipesHubBlocksClient("https://connector.invalid")
        client.close()
        self.assertTrue(client._transport._client.is_closed)
        client = self.client(lambda _: self.fail("Invalid token reached HTTP"))
        for token in ("", "with space", "\nheader", None):
            with self.subTest(token=token), self.assertRaises(ValueError):
                client.push_text_blocks(
                    token,
                    KB_ID,
                    external_record_id=EXTERNAL_ID,
                    version=1,
                    record_name="name",
                    blocks=[TextBlock("text")],
                )
