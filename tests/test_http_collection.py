"""Exercise conditional HTTP snapshots with a mocked transport."""

import unittest
from dataclasses import FrozenInstanceError, replace

import httpx

from agentic_rag.data_platform.http_collection import (
    HttpCollectionConfig,
    HttpCollectionError,
    HttpCollectionSnapshot,
    HttpDocumentCollector,
)

_CONFIG = HttpCollectionConfig("https://source.example.test/report", "text/plain")
_ENABLED = replace(_CONFIG, enable_conditional_get=True)
_ETAG = '"version-1"'
_BODY = b"Original document\n"
_INVALID_RESPONSE_TAGS = (
    [],
    [(b"etag", b'W/"version-1"')],
    [(b"etag", b"version-1")],
    [(b"etag", b'"invalid tag"')],
    [(b"etag", b'"version-1", "other"')],
    [(b"etag", b'"version-1"'), (b"etag", b'"version-1"')],
    [(b"etag", b'"\xff"')],
    [(b"etag", b'"' + b"a" * 255 + b'"')],
)


class _BodyStream(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield _BODY


def _ok_response(headers):
    return httpx.Response(
        200,
        headers=[(b"content-type", b"text/plain"), *headers],
        stream=_BodyStream(),
    )


class HttpCollectionTests(unittest.IsolatedAsyncioTestCase):
    def _collector(self, response, expected_etag=None):
        expected = [] if expected_etag is None else [expected_etag]

        def respond(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(str(request.url), _CONFIG.url)
            self.assertEqual(request.headers.get_list("if-none-match"), expected)
            return response

        return HttpDocumentCollector(transport=httpx.MockTransport(respond))

    async def test_legacy_fetch_returns_bytes_even_when_opted_in(self):
        collector = self._collector(_ok_response([(b"etag", _ETAG.encode())]))

        self.assertEqual(await collector.fetch(_ENABLED), _BODY)

    async def test_first_snapshot_captures_etag_without_sending_a_condition(self):
        collector = self._collector(_ok_response([(b"etag", _ETAG.encode())]))

        snapshot = await collector.fetch_conditional(_ENABLED)

        self.assertEqual(snapshot, HttpCollectionSnapshot(_BODY, _ETAG))

    async def test_200_returns_original_bytes_and_strong_etag(self):
        for response_etag in ('""', '"v!#~,:2"', '"' + "a" * 254 + '"'):
            with self.subTest(response_etag=response_etag):
                collector = self._collector(
                    _ok_response([(b"etag", response_etag.encode())]),
                    expected_etag=_ETAG,
                )

                snapshot = await collector.fetch_conditional(_ENABLED, _ETAG)

                self.assertEqual(snapshot, HttpCollectionSnapshot(_BODY, response_etag))
                with self.assertRaises(FrozenInstanceError):
                    snapshot.etag = None

    async def test_200_accepts_body_without_a_usable_etag(self):
        for headers in _INVALID_RESPONSE_TAGS:
            with self.subTest(headers=headers):
                collector = self._collector(_ok_response(headers), expected_etag=_ETAG)

                snapshot = await collector.fetch_conditional(_ENABLED, _ETAG)

                self.assertEqual(snapshot, HttpCollectionSnapshot(_BODY, None))

    async def test_exact_304_returns_no_content(self):
        for etag in (_ETAG, '""', '"' + "a" * 254 + '"'):
            with self.subTest(etag=etag):
                collector = self._collector(
                    httpx.Response(304, headers={"etag": etag}), expected_etag=etag
                )

                snapshot = await collector.fetch_conditional(_ENABLED, etag)

                self.assertEqual(snapshot, HttpCollectionSnapshot(None, etag))

    async def test_conditional_304_requires_a_single_exact_strong_tag(self):
        for headers in (*_INVALID_RESPONSE_TAGS, [(b"etag", b'"Version-1"')]):
            with self.subTest(headers=headers):
                collector = self._collector(
                    httpx.Response(304, headers=headers), expected_etag=_ETAG
                )

                with self.assertRaises(HttpCollectionError) as failure:
                    await collector.fetch_conditional(_ENABLED, _ETAG)

                self.assertEqual(
                    failure.exception.code, "source_conditional_unconfirmed"
                )
                self.assertEqual(
                    str(failure.exception), "source_conditional_unconfirmed"
                )

    async def test_304_without_a_sent_condition_uses_the_legacy_error(self):
        invalid_tags = (
            None,
            "",
            "*",
            'W/"version-1"',
            '"first", "second"',
            '"version\r\n1"',
            '"café"',
            '"' + "a" * 255 + '"',
        )
        cases = [(_CONFIG, _ETAG)] + [(_ENABLED, etag) for etag in invalid_tags]
        for config, etag in cases:
            with self.subTest(is_enabled=config.enable_conditional_get, etag=etag):
                collector = self._collector(
                    httpx.Response(304, headers={"etag": _ETAG})
                )

                with self.assertRaises(HttpCollectionError) as failure:
                    await collector.fetch_conditional(config, etag)

                self.assertEqual(failure.exception.code, "source_http_304")

        collector = self._collector(httpx.Response(304, headers={"etag": _ETAG}))
        with self.assertRaises(HttpCollectionError) as failure:
            await collector.fetch(_ENABLED)
        self.assertEqual(failure.exception.code, "source_http_304")
