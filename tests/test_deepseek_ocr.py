"""Exercise the official DeepSeek OCR request and completeness boundary."""

import json
import unittest

import httpx

from agentic_rag.data_platform.contracts import RawObject
from agentic_rag.data_platform.parsing import ParsingError
from agentic_rag.data_platform.remote_ocr import RemoteOCRConfig, RemoteOCRParser

_PNG = b"\x89PNG\r\n\x1a\nsynthetic-image-content"
_RAW = RawObject("image", "tenant", "source", "private-name.png", "image/png", _PNG, "")
_URL = "https://ocr.example.invalid/v1/tools/ocr"


def _result(page=None, **overrides):
    return {
        "object": "ocr.result",
        "purpose": "text_recognition",
        "page_count": 1,
        "pages": [
            {"index": 0, "text": "recognized audit 9146", "finish_reason": "stop"}
            if page is None
            else page
        ],
        **overrides,
    }


class DeepSeekOCRTests(unittest.TestCase):
    def parse(self, result):
        async def send(request):
            self.assertEqual(str(request.url), _URL)
            self.assertEqual(request.headers["Authorization"], "Bearer unit-test-key")
            self.assertTrue(
                request.headers["Content-Type"].startswith("multipart/form-data;")
            )
            body = await request.aread()
            self.assertEqual(int(request.headers["Content-Length"]), len(body))
            self.assertIn(b'name="purpose"\r\n\r\ntext_recognition', body)
            self.assertIn(b'name="file"; filename="source.png"', body)
            self.assertIn(_PNG, body)
            self.assertNotIn(b"private-name.png", body)
            return httpx.Response(
                200,
                content=("\n\n" + json.dumps(result)).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )

        return RemoteOCRParser(
            RemoteOCRConfig("unit-test-key", _URL), transport=httpx.MockTransport(send)
        ).parse(_RAW)

    def test_multipart_and_keepalive_prefixed_complete_response(self):
        result = self.parse(_result())
        self.assertEqual(result.parser, "deepseek-ocr-v1")
        self.assertEqual(result.sections[0].text, "recognized audit 9146")
        self.assertEqual(result.sections[0].source_locator, {"image_number": 1})

    def test_rejects_stream_errors_truncation_and_incomplete_positions(self):
        cases = (
            _result(error={"message": "private provider error"}),
            _result({"index": 0, "text": "partial", "finish_reason": "length"}),
            _result({"index": True, "text": "audit", "finish_reason": "stop"}),
            _result(page_count=2),
            _result(pages=[]),
        )
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ParsingError) as error:
                self.parse(case)
            self.assertNotIn("private provider error", str(error.exception))

    def test_multipart_bytes_are_included_in_intake_limit(self):
        parser = RemoteOCRParser(
            RemoteOCRConfig("unit-test-key", _URL, max_request_bytes=len(_PNG))
        )
        with self.assertRaisesRegex(ParsingError, "request exceeds the byte limit"):
            parser.validate_input(_PNG, "image/png")
