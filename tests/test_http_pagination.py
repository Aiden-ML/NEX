"""Verify that the HTTP pager returns only complete, bounded CSV snapshots."""

import asyncio
import unittest
from dataclasses import replace

import httpx

from agentic_rag.data_platform.http_collection import (
    HttpCollectionConfig,
    HttpCollectionError,
)
from agentic_rag.data_platform.http_pagination import (
    HttpCsvPaginationConfig,
    fetch_csv_pages,
)

_CONFIG = HttpCollectionConfig(
    "https://enterprise.example.test/report", "text/csv", token="fixture-token"
)
_PAGINATION = HttpCsvPaginationConfig()
_FIRST = b"id\r\n1\r\n"
_SECOND = b"id\n2\n"
_SNAPSHOT = b"fixture-snapshot"
_INVALID_TOKENS = (
    b"",
    b"a" * 257,
    b"one, two",
    b"a b",
    b"a\t",
    b"a\r\n",
    b"\x7f",
    b"\xff",
)


class _PageStream(httpx.AsyncByteStream):
    def __init__(self, body: bytes, delay: float = 0) -> None:
        self.body = body
        self.delay = delay
        self.was_read = False
        self.is_closed = False

    async def __aiter__(self):
        self.was_read = True
        if self.delay:
            await asyncio.sleep(self.delay)
        yield self.body

    async def aclose(self) -> None:
        self.is_closed = True


def _csv_response(
    body: bytes = _FIRST,
    *,
    snapshot_id: bytes | None = _SNAPSHOT,
    cursor: bytes | None = None,
    content_type: bytes = b"text/csv; charset=UTF-8",
    headers: tuple[tuple[bytes, bytes], ...] = (),
    stream: _PageStream | None = None,
) -> httpx.Response:
    fields = [(b"Content-Type", content_type), *headers]
    if snapshot_id is not None:
        fields.append((b"X-snapshot-ID", snapshot_id))
    if cursor is not None:
        fields.append((b"X-next-CURSOR", cursor))
    return httpx.Response(200, headers=fields, stream=stream or _PageStream(body))


def _transport(*responses: httpx.Response):
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) > len(responses):
            raise AssertionError("Unexpected HTTP request")
        return responses[len(requests) - 1]

    return httpx.MockTransport(respond), requests


class HttpPaginationTests(unittest.IsolatedAsyncioTestCase):
    def test_config_validates_query_name_and_page_cap(self):
        self.assertEqual(_PAGINATION.cursor_parameter, "cursor")
        self.assertEqual(_PAGINATION.max_pages, 16)
        self.assertEqual(HttpCsvPaginationConfig("_page-token", 1).max_pages, 1)
        self.assertEqual(HttpCsvPaginationConfig("p" * 64, 32).max_pages, 32)
        for name in (
            "",
            "p" * 65,
            "1token",
            "with space",
            "x&other",
            "?x",
            "x%",
            "è",
            None,
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                HttpCsvPaginationConfig(cursor_parameter=name)
        for limit in (0, -1, 33, True, 1.5, "16"):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                HttpCsvPaginationConfig(max_pages=limit)

    async def test_only_csv_without_conditional_get_can_send_requests(self):
        transport, requests = _transport()
        for config in (
            replace(_CONFIG, content_type="text/plain"),
            replace(_CONFIG, enable_conditional_get=True),
        ):
            with (
                self.subTest(config=config),
                self.assertRaisesRegex(
                    HttpCollectionError, "^source_pagination_invalid_config$"
                ),
            ):
                await fetch_csv_pages(config, _PAGINATION, transport=transport)
        self.assertEqual(requests, [])

    async def test_passes_only_encoded_cursor_and_snapshot_to_the_same_endpoint(self):
        cursor = b"https://other.example.test/a?z=+%&#q=/"
        snapshot_id = b"s" * 256
        transport, requests = _transport(
            _csv_response(
                cursor=cursor,
                snapshot_id=snapshot_id,
                headers=((b"Set-Cookie", b"session=provider; Path=/"),),
            ),
            _csv_response(_SECOND, snapshot_id=snapshot_id),
        )
        pagination = HttpCsvPaginationConfig(cursor_parameter="page-token")

        pages = await fetch_csv_pages(_CONFIG, pagination, transport=transport)

        self.assertEqual(pages, (_FIRST, _SECOND))
        first, second = requests
        self.assertEqual(str(first.url), _CONFIG.url)
        self.assertEqual(
            str(second.url),
            _CONFIG.url
            + "?page-token=https%3A%2F%2Fother.example.test%2Fa%3Fz%3D%2B%25%26%23q%3D%2F",
        )
        self.assertEqual(
            second.url.params.multi_items(), [("page-token", cursor.decode())]
        )
        self.assertNotIn("X-Snapshot-Id", first.headers)
        self.assertEqual(
            second.headers.get_list("X-Snapshot-Id"), [snapshot_id.decode()]
        )
        for request in requests:
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.headers["Accept"], "text/csv")
            self.assertEqual(request.headers["Accept-Encoding"], "identity")
            self.assertEqual(request.headers["Authorization"], "Bearer fixture-token")
            self.assertNotIn("Cookie", request.headers)
            self.assertNotIn("If-None-Match", request.headers)

    async def test_requires_one_valid_snapshot_header_on_every_page(self):
        for invalid in (None, *_INVALID_TOKENS):
            with self.subTest(invalid=invalid):
                await self._assert_failure(
                    "source_pagination_snapshot_invalid",
                    _csv_response(snapshot_id=invalid),
                )
        await self._assert_failure(
            "source_pagination_snapshot_invalid",
            _csv_response(cursor=b"next"),
            _csv_response(headers=((b"x-Snapshot-id", _SNAPSHOT),)),
        )
        await self._assert_failure(
            "source_pagination_snapshot_invalid",
            _csv_response(cursor=b"next"),
            _csv_response(snapshot_id=None),
        )
        await self._assert_failure(
            "source_pagination_snapshot_changed",
            _csv_response(cursor=b"next"),
            _csv_response(snapshot_id=_SNAPSHOT.upper()),
        )

    async def test_rejects_malformed_duplicate_and_repeated_cursors(self):
        for invalid in _INVALID_TOKENS:
            with self.subTest(invalid=invalid):
                await self._assert_failure(
                    "source_pagination_cursor_invalid", _csv_response(cursor=invalid)
                )
        await self._assert_failure(
            "source_pagination_cursor_invalid",
            _csv_response(cursor=b"next", headers=((b"x-next-cursor", b"next"),)),
        )
        await self._assert_failure(
            "source_pagination_cursor_repeated",
            _csv_response(cursor=b"first"),
            _csv_response(cursor=b"second"),
            _csv_response(cursor=b"first"),
        )

    async def test_page_limit_rejects_continuation_and_accepts_terminal_page(self):
        pagination = HttpCsvPaginationConfig(max_pages=2)
        await self._assert_failure(
            "source_pagination_page_limit",
            _csv_response(cursor=b"first"),
            _csv_response(cursor=b"second"),
            pagination=pagination,
        )
        transport, requests = _transport(
            *(_csv_response(cursor=str(index).encode()) for index in range(31)),
            _csv_response(),
        )
        pages = await fetch_csv_pages(
            _CONFIG, HttpCsvPaginationConfig(max_pages=32), transport=transport
        )
        self.assertEqual(pages, (_FIRST,) * 32)
        self.assertEqual(len(requests), 32)

    async def test_enforces_cumulative_limit_with_or_without_content_length(self):
        full_length = len(_FIRST) + len(_SECOND)
        config = replace(_CONFIG, max_bytes=full_length - 1)
        for headers in (((b"Content-Length", str(len(_SECOND)).encode()),), ()):
            with self.subTest(headers=headers):
                stream = _PageStream(_SECOND)
                await self._assert_failure(
                    "source_size_limit",
                    _csv_response(cursor=b"next"),
                    _csv_response(stream=stream, headers=headers),
                    config=config,
                )
                self.assertEqual(stream.was_read, not headers)
                self.assertTrue(stream.is_closed)
        await self._assert_failure(
            "source_size_limit",
            _csv_response(cursor=b"next"),
            config=replace(_CONFIG, max_bytes=len(_FIRST)),
        )
        transport, _ = _transport(_csv_response(cursor=b"next"), _csv_response(_SECOND))
        pages = await fetch_csv_pages(
            replace(_CONFIG, max_bytes=full_length), _PAGINATION, transport=transport
        )
        self.assertEqual(pages, (_FIRST, _SECOND))

    async def test_later_pages_must_pass_the_raw_body_validator(self):
        cases = (
            ("source_content_type_mismatch", _csv_response(content_type=b"text/plain")),
            (
                "source_content_type_mismatch",
                _csv_response(headers=((b"Content-Type", b"text/csv"),)),
            ),
            (
                "source_encoding_unsupported",
                _csv_response(headers=((b"Content-Encoding", b"gzip"),)),
            ),
            (
                "source_length_invalid",
                _csv_response(headers=((b"Content-Length", b"1"),)),
            ),
            ("source_empty", _csv_response(b"")),
            ("source_http_304", httpx.Response(304)),
            (
                "source_http_302",
                httpx.Response(
                    302, headers={"Location": "https://other.example.test/"}
                ),
            ),
        )
        for code, response in cases:
            with self.subTest(code=code):
                await self._assert_failure(
                    code, _csv_response(cursor=b"next"), response
                )

    async def test_total_deadline_covers_streaming_across_pages(self):
        first_stream = _PageStream(_FIRST, delay=0.15)
        second_stream = _PageStream(_SECOND, delay=0.15)
        await self._assert_failure(
            "source_timeout",
            _csv_response(cursor=b"next", stream=first_stream),
            _csv_response(stream=second_stream),
            config=replace(_CONFIG, timeout_seconds=0.25),
        )
        self.assertTrue(second_stream.was_read)
        self.assertTrue(second_stream.is_closed)

    async def test_transport_error_exposes_only_safe_code(self):
        def respond(request: httpx.Request) -> httpx.Response:
            if not request.url.query:
                return _csv_response(cursor=b"private-cursor")
            raise httpx.RemoteProtocolError(
                f"{request.url} {request.headers['Authorization']}"
            )

        with self.assertRaises(HttpCollectionError) as failure:
            await fetch_csv_pages(
                _CONFIG, _PAGINATION, transport=httpx.MockTransport(respond)
            )
        self.assertEqual(failure.exception.code, "source_transport_failure")
        self.assertEqual(str(failure.exception), "source_transport_failure")
        self.assertTrue(failure.exception.__suppress_context__)

    async def _assert_failure(
        self,
        code: str,
        *responses: httpx.Response,
        config: HttpCollectionConfig = _CONFIG,
        pagination: HttpCsvPaginationConfig = _PAGINATION,
    ) -> None:
        transport, requests = _transport(*responses)
        with self.assertRaises(HttpCollectionError) as failure:
            await fetch_csv_pages(config, pagination, transport=transport)
        self.assertEqual(failure.exception.code, code)
        self.assertEqual(str(failure.exception), code)
        self.assertEqual(len(requests), len(responses))
