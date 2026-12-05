"""Exercise OCR request/response boundaries without a model or external service."""

import asyncio
import base64
import hashlib
import io
import json
import unittest
from dataclasses import replace

import httpx
from pypdf import PdfWriter

from agentic_rag.data_platform.contracts import DocumentVersion, RawObject
from agentic_rag.data_platform.parsing import ParseLimits, ParsingError
from agentic_rag.data_platform.preparation import prepare_document
from agentic_rag.data_platform.processing import StandardTextCleaner, TextChunker
from agentic_rag.data_platform.remote_ocr import RemoteOCRConfig, RemoteOCRParser

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jKTYAAAAASUVORK5CYII="
)
_CONFIG = RemoteOCRConfig(
    api_key="test-key", endpoint="https://ocr.example.test/v1/ocr"
)


def _make_pdf(*, pages=2, encrypted=False):
    output = io.BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=100, height=100)
    if encrypted:
        writer.encrypt("test-password")
    writer.write(output)
    return output.getvalue()


def _raw(content=_PNG, mime="image/png"):
    return RawObject(
        "raw",
        "tenant",
        "source",
        "https://untrusted.example.test/do-not-fetch",
        mime,
        content,
        hashlib.sha256(content).hexdigest(),
    )


def _payload(*pages):
    return {
        "model": "mistral-ocr-2512-completion",
        "pages": [{"index": index, "markdown": text} for index, text in pages],
        "usage_info": {"pages_processed": len(pages)},
    }


def _parser(handler, **overrides):
    return RemoteOCRParser(
        replace(_CONFIG, **overrides), transport=httpx.MockTransport(handler)
    )


def _response_parser(response, **overrides):
    return _parser(lambda _: response, **overrides)


class _Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks, *, delay=0):
        self.chunks = chunks
        self.delay = delay
        self.reads = 0
        self.is_closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            if self.delay:
                await asyncio.sleep(self.delay)
            self.reads += 1
            yield chunk

    async def aclose(self):
        self.is_closed = True


class RemoteOCRTests(unittest.TestCase):
    def test_pdf_checks_physical_pages_and_preserves_citations_after_cleaning(self):
        raw = _raw(_make_pdf(), "Application/PDF; charset=binary")

        def handle(request):
            self.assertEqual(str(request.url), _CONFIG.endpoint)
            self.assertEqual(request.method, "POST")
            self.assertEqual(request.headers["authorization"], "Bearer test-key")
            self.assertEqual(request.headers["accept-encoding"], "identity")
            self.assertEqual(
                int(request.headers["content-length"]), len(request.content)
            )
            self.assertNotIn("transfer-encoding", request.headers)
            body = json.loads(request.content)
            self.assertFalse(body["include_image_base64"])
            self.assertNotIn("pages", body)
            self.assertEqual(body["document"]["type"], "document_url")
            prefix, encoded = body["document"]["document_url"].split(",", 1)
            self.assertEqual(prefix, "data:application/pdf;base64")
            self.assertEqual(base64.b64decode(encoded, validate=True), raw.content)
            self.assertNotIn(b"untrusted.example", request.content)
            return httpx.Response(
                200,
                json=_payload(
                    (1, "Source page two records the operating profit."),
                    (0, "Source page one records the annual revenue."),
                ),
            )

        version = DocumentVersion(
            "version",
            "tenant",
            "source",
            "raw",
            "report",
            1,
            "Report",
            "application/pdf",
        )
        prepared, chunks = prepare_document(
            version, raw, _parser(handle), StandardTextCleaner(), TextChunker()
        )
        self.assertEqual([chunk.metadata["page_number"] for chunk in chunks], [1, 2])
        self.assertIn("annual revenue", chunks[0].text)
        self.assertIn("operating profit", chunks[1].text)
        self.assertEqual(
            prepared.metadata["parsing"],
            {
                "parser": "mistral-ocr-v1",
                "section_count": 2,
                "source_sha256": raw.sha256,
            },
        )

    def test_image_is_sent_inline_and_keeps_image_locator(self):
        def handle(request):
            self.assertEqual(
                json.loads(request.content)["document"],
                {
                    "type": "image_url",
                    "image_url": "data:image/png;base64,"
                    + base64.b64encode(_PNG).decode("ascii"),
                },
            )
            return httpx.Response(200, json=_payload((0, "图像内容")))

        (section,) = _parser(handle).parse(_raw()).sections
        self.assertEqual(section.text, "图像内容")
        self.assertIsNone(section.page_number)
        self.assertEqual(section.source_locator, {"image_number": 1})

    def test_large_image_body_encodes_across_chunk_boundaries(self):
        # Keep the wire fixture large enough for multiple aligned base64 chunks.
        content = _PNG + bytes(range(245)) * 500

        def handle(request):
            encoded = json.loads(request.content)["document"]["image_url"].split(
                ",", 1
            )[1]
            self.assertEqual(base64.b64decode(encoded, validate=True), content)
            self.assertEqual(
                int(request.headers["content-length"]), len(request.content)
            )
            return httpx.Response(200, json=_payload((0, "Recognized image text")))

        _parser(handle).parse(_raw(content))

    def test_rejects_invalid_or_oversized_input_before_sending(self):
        for raw, overrides, message in (
            (_raw(mime="image/tiff"), {}, "file type"),
            (_raw(mime="image/jpeg"), {}, "signature"),
            (_raw(b""), {}, "byte limit"),
            (_raw(), {"limits": ParseLimits(max_bytes=len(_PNG) - 1)}, "byte limit"),
            (_raw(), {"max_request_bytes": 10}, "request exceeds"),
            (
                _raw(_make_pdf(), "application/pdf"),
                {"limits": ParseLimits(max_pages=1)},
                "page limit",
            ),
            (
                _raw(_make_pdf(), "application/pdf"),
                {"limits": ParseLimits(max_sections=1)},
                "section limit",
            ),
            (_raw(_make_pdf(encrypted=True), "application/pdf"), {}, "Encrypted"),
            (_raw(b"%PDF-not-a-pdf", "application/pdf"), {}, "could not count"),
        ):
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(ParsingError, message),
            ):
                _parser(
                    lambda _: self.fail("sent rejected document"), **overrides
                ).parse(raw)

    def test_provider_page_counts_cannot_hide_a_missing_pdf_page(self):
        parser = _parser(
            lambda _: httpx.Response(200, json=_payload((0, "one page only")))
        )
        with self.assertRaisesRegex(ParsingError, "every source page"):
            parser.parse(_raw(_make_pdf(), "application/pdf"))

    def test_rejects_bad_page_indices_text_and_usage(self):
        one_page = _payload((0, "valid text"))
        cases = (
            (_payload((False, "boolean index")), "page positions"),
            (_payload((1, "out of range")), "page positions"),
            (_payload((0, " \n")), "without text"),
            (_payload((0, "![img-0.jpeg](img-0.jpeg)")), "without text"),
            (_payload((0, "a\0b")), "invalid response"),
            (_payload((0, "\ud800")), "invalid response"),
            (_payload((0, None)), "invalid response"),
            (_payload((0, "x" * 41)), "character limit"),
            (
                {**one_page, "usage_info": {"pages_processed": True}},
                "every source page",
            ),
            ({**one_page, "model": "invalid model\n"}, "invalid response"),
        )
        for payload, message in cases:
            with (
                self.subTest(payload=payload),
                self.assertRaisesRegex(ParsingError, message),
            ):
                response = httpx.Response(
                    200,
                    content=json.dumps(payload).encode(),
                    headers={"Content-Type": "application/json"},
                )
                _response_parser(response, limits=ParseLimits(max_chars=40)).parse(
                    _raw()
                )

    def test_rejects_duplicate_page_indices(self):
        parser = _parser(
            lambda _: httpx.Response(200, json=_payload((0, "first"), (0, "duplicate")))
        )
        with self.assertRaisesRegex(ParsingError, "page positions"):
            parser.parse(_raw(_make_pdf(), "application/pdf"))

    def test_rejects_invalid_framing_json_and_compression(self):
        for headers, body in (
            ({"Content-Type": "text/html"}, b"{}"),
            ({"Content-Encoding": "gzip"}, b"{}"),
            ({"Content-Length": "2, 2"}, b"{}"),
            ({"Content-Length": "3"}, b"{}"),
            ({}, b"\xff"),
            ({}, b'{"token":NaN}'),
            ({}, b'{"pages":[],"pages":[]}'),
        ):
            with (
                self.subTest(headers=headers, body=body),
                self.assertRaisesRegex(ParsingError, "invalid response"),
            ):
                _response_parser(
                    httpx.Response(
                        200,
                        headers={"Content-Type": "application/json", **headers},
                        stream=_Chunks([body]),
                    ),
                ).parse(_raw())

    def test_bounds_declared_and_streamed_response_without_reading_remainder(self):
        for header, expected_reads in (({}, 2), ({"Content-Length": "24"}, 0)):
            stream = _Chunks([b"a" * 8] * 3)
            with (
                self.subTest(header=header),
                self.assertRaisesRegex(ParsingError, "response exceeds"),
            ):
                _response_parser(
                    httpx.Response(
                        200,
                        headers={"Content-Type": "application/json", **header},
                        stream=stream,
                    ),
                    max_response_bytes=10,
                ).parse(_raw())
            self.assertEqual(stream.reads, expected_reads)
            self.assertTrue(stream.is_closed)

    def test_total_deadline_cancels_a_trickling_response(self):
        stream = _Chunks([b" " for _ in range(100)], delay=0.01)
        with self.assertRaisesRegex(ParsingError, "timed out"):
            _parser(
                lambda _: httpx.Response(
                    200, headers={"Content-Type": "application/json"}, stream=stream
                ),
                limits=ParseLimits(timeout_seconds=0.18),
            ).parse(_raw())
        self.assertLess(stream.reads, len(stream.chunks))
        self.assertTrue(stream.is_closed)

    def test_redirects_and_transport_errors_never_retry_or_disclose_urls(self):
        for should_redirect in (True, False):
            attempts = []

            def handle(request, attempts=attempts, should_redirect=should_redirect):
                attempts.append(str(request.url))
                if not should_redirect:
                    raise httpx.ConnectError("provider secret in transport error")
                return httpx.Response(
                    307,
                    headers={"Location": "https://untrusted.example.test/"},
                    text="secret response",
                )

            with (
                self.subTest(should_redirect=should_redirect),
                self.assertRaises(ParsingError) as failure,
            ):
                _parser(handle).parse(_raw())
            self.assertEqual(attempts, [_CONFIG.endpoint])
            self.assertNotIn("secret", str(failure.exception))
            self.assertNotIn("https:", str(failure.exception))

    def test_trusted_config_rejects_malformed_origins_and_headers(self):
        for overrides in (
            {"endpoint": "http://ocr.test/v1/ocr"},
            {"endpoint": "https://person@ocr.test/v1/ocr"},
            {"endpoint": "https://ocr.test/v1/ocr?"},
            {"endpoint": "https://ocr.test/v1/ocr#"},
            {"endpoint": "https://ocr.test/v1/%6fcr"},
            {"endpoint": "https://ocr.test/v1/ocr\n"},
            {"endpoint": "https://ocr.test:65536/v1/ocr"},
            {"api_key": "test\nheader"},
            {"model": "bad model"},
            {"max_response_bytes": True},
            {"limits": ParseLimits(timeout_seconds=301)},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                replace(_CONFIG, **overrides)
        self.assertNotIn(_CONFIG.api_key, repr(_CONFIG))
        self.assertNotIn(_CONFIG.endpoint, repr(_CONFIG))
