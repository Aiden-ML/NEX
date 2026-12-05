"""Collect a bounded original from an operator-configured Web or export URL."""

import asyncio
import math
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

from agentic_rag.data_platform.parsing import SUPPORTED_TYPES, ParseLimits

_MAX_ETAG_LENGTH = 256


class HttpCollectionError(RuntimeError):
    """Collection failed with a safe code that contains no URL or payload."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class HttpCollectionConfig:
    """Pin one source URL and MIME in trusted deployment configuration.

    Paths are permitted. Credentials go in a bearer token, never in the URL.
    Request callers cannot alter the host, path, method, headers or limits.
    Enable conditional GET to allow a stored strong ETag to be sent.
    """

    url: str
    content_type: str
    token: str | None = field(default=None, repr=False)
    timeout_seconds: float = 15
    max_bytes: int = ParseLimits().max_bytes
    enable_conditional_get: bool = False

    def __post_init__(self) -> None:
        try:
            if not isinstance(self.url, str) or not 1 <= len(self.url) <= 2048:
                raise ValueError
            url = urlsplit(self.url)
            if (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.port == 0
                or url.username is not None
                or url.password is not None
                or any(
                    ord(char) <= 32 or ord(char) == 127 or char in "\\?#"
                    for char in self.url
                )
            ):
                raise ValueError
            httpx.URL(self.url)
        except (httpx.InvalidURL, ValueError, UnicodeError):
            raise ValueError("Invalid HTTP collection URL") from None
        if (
            not isinstance(self.content_type, str)
            or self.content_type not in SUPPORTED_TYPES
        ):
            raise ValueError("Unsupported HTTP collection content type")
        if self.token is not None and (
            not isinstance(self.token, str)
            or not 1 <= len(self.token) <= 8192
            or any(not 33 <= ord(char) <= 126 for char in self.token)
        ):
            raise ValueError("Invalid HTTP collection credential")
        if (
            type(self.timeout_seconds) not in {float, int}
            or not math.isfinite(self.timeout_seconds)
            or not 0 < self.timeout_seconds <= 60
            or type(self.max_bytes) is not int
            or not 1 <= self.max_bytes <= ParseLimits().max_bytes
        ):
            raise ValueError("HTTP collection limits exceed the supported bounds")
        if type(self.enable_conditional_get) is not bool:
            raise ValueError("Invalid HTTP conditional GET setting")


@dataclass(frozen=True, slots=True)
class HttpCollectionSnapshot:
    """A 200 body and optional strong ETag, or a confirmed 304 with no body."""

    content: bytes | None
    etag: str | None


class HttpDocumentCollector:
    """Read exact response bytes without redirects, proxy env or decompression."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def fetch(self, config: HttpCollectionConfig) -> bytes:
        """Return the pinned MIME's original body, or raise HttpCollectionError.

        The total deadline includes headers and streaming reads. The client
        discards an over-limit body and never retries or follows a redirect.
        """
        snapshot = await self._fetch(config, etag=None)
        assert snapshot.content is not None
        return snapshot.content

    async def fetch_conditional(
        self, config: HttpCollectionConfig, etag: str | None = None
    ) -> HttpCollectionSnapshot:
        """Fetch a snapshot, optionally validating a prior ETag for this source.

        Send only a quoted strong ASCII tag of at most 256 characters, and
        only when config enables conditional GET. Without a usable tag the
        request is unconditional. A 200 returns validated bytes and any
        usable response tag. A 304 has no content and must echo the sent tag
        exactly. Otherwise raise HttpCollectionError with code
        source_conditional_unconfirmed, or source_http_304 if no tag was sent.
        """
        sent_etag = _strong_etag(etag) if config.enable_conditional_get else None
        return await self._fetch(config, sent_etag)

    async def _fetch(
        self, config: HttpCollectionConfig, etag: str | None
    ) -> HttpCollectionSnapshot:
        headers = http_collection_headers(config)
        if etag is not None:
            headers["If-None-Match"] = etag
        try:
            async with (
                asyncio.timeout(config.timeout_seconds),
                create_http_collection_client(
                    config, transport=self._transport
                ) as client,
                client.stream("GET", config.url, headers=headers) as response,
            ):
                if response.status_code == 304 and etag is not None:
                    if _response_etag(response) != etag:
                        raise HttpCollectionError("source_conditional_unconfirmed")
                    return HttpCollectionSnapshot(content=None, etag=etag)
                content = await read_http_collection_body(
                    response,
                    content_type=config.content_type,
                    max_bytes=config.max_bytes,
                )
                return HttpCollectionSnapshot(content, _response_etag(response))
        except (TimeoutError, httpx.TimeoutException):
            raise HttpCollectionError("source_timeout") from None
        except (httpx.HTTPError, ValueError):
            raise HttpCollectionError("source_transport_failure") from None


def http_collection_headers(config: HttpCollectionConfig) -> dict[str, str]:
    """Return fresh request headers for the pinned MIME and optional credential."""
    headers = {"Accept": config.content_type, "Accept-Encoding": "identity"}
    if config.token is not None:
        headers["Authorization"] = "Bearer " + config.token
    return headers


def create_http_collection_client(
    config: HttpCollectionConfig, *, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """Create an async client without redirects or environment proxies.

    Use an async context manager to close it. Callers enforce the total deadline.
    Supply a transport only to substitute the network in tests.
    """
    return httpx.AsyncClient(
        timeout=min(10, config.timeout_seconds),
        trust_env=False,
        follow_redirects=False,
        transport=transport,
    )


def _response_etag(response: httpx.Response) -> str | None:
    values = response.headers.get_list("etag")
    return _strong_etag(values[0]) if len(values) == 1 else None


def _strong_etag(value: str | None) -> str | None:
    # RFC 9110 section 8.8.3 defines the quoted tag. Only its ASCII form is supported.
    if (
        isinstance(value, str)
        and 2 <= len(value) <= _MAX_ETAG_LENGTH
        and value[0] == value[-1] == '"'
        and all(char == "!" or "#" <= char <= "~" for char in value[1:-1])
    ):
        return value
    return None


async def read_http_collection_body(
    response: httpx.Response, *, content_type: str, max_bytes: int
) -> bytes:
    """Read a streamed 200 body as raw bytes with the pinned MIME and byte cap.

    Raise HttpCollectionError for invalid or empty responses and size overruns.
    The caller owns the response stream and its deadline.
    """
    if response.status_code != 200:
        raise HttpCollectionError(f"source_http_{response.status_code}")
    mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if mime != content_type:
        raise HttpCollectionError("source_content_type_mismatch")
    if (
        response.headers.get("content-encoding", "identity").strip().lower()
        != "identity"
    ):
        raise HttpCollectionError("source_encoding_unsupported")
    length = response.headers.get("content-length")
    if length is not None:
        if not length.isascii() or not length.isdecimal() or len(length) > 20:
            raise HttpCollectionError("source_length_invalid")
        if int(length) > max_bytes:
            raise HttpCollectionError("source_size_limit")
    body = bytearray()
    async for block in response.aiter_raw(16_384):
        if len(body) + len(block) > max_bytes:
            raise HttpCollectionError("source_size_limit")
        body.extend(block)
    if not body:
        raise HttpCollectionError("source_empty")
    if length is not None and int(length) != len(body):
        raise HttpCollectionError("source_length_invalid")
    return bytes(body)
