"""Loopback HTTP relay for dropping one accepted fixture blocks-push reply."""

import asyncio
import hashlib
import hmac
import io
import json
import re
from contextlib import AsyncExitStack, aclosing, suppress
from dataclasses import dataclass
from http.client import HTTPException, parse_headers
from urllib.parse import urlsplit

import httpx

from agentic_rag.providers.pipeshub_blocks import (
    BlocksPushResult,
    _json_bytes,
    _receipt,
)
from agentic_rag.providers.pipeshub_knowledge import KnowledgeApiError

_PUSH_PATH = re.compile(rb"/api/v1/kb/([A-Za-z0-9_-]{1,256})/records")


@dataclass(frozen=True, slots=True)
class ObservedPush:
    """Validated native receipt and the digest of the complete request body."""

    receipt: BlocksPushResult
    request_sha256: str


class BlocksReplyLoss:
    """Relay fixture pushes to verified HTTPS or an HTTP loopback connector.

    Drop the first reply only after reading a valid 201 creation receipt. Return
    later replies to the client and retain the second valid 200 replay receipt.
    Only fixed-length JSON POSTs to the native blocks route are supported. The
    in-memory observations exclude request text and credentials.
    """

    def __init__(self, origin: str, token: str) -> None:
        self._origin = _connector_origin(origin)
        if not re.fullmatch(r"[\x21-\x7e]{1,8192}", token):
            raise ValueError("A disposable connector owner token is required")
        self._authorization = ("Bearer " + token).encode("ascii")
        self._handlers: set[asyncio.Task] = set()
        self.push_count = 0
        self.dropped: ObservedPush | None = None
        self.replayed: ObservedPush | None = None

    async def __aenter__(self):
        async with AsyncExitStack() as resources:
            self._http = await resources.enter_async_context(
                httpx.AsyncClient(
                    timeout=httpx.Timeout(30, read=75),
                    trust_env=False,
                    follow_redirects=False,
                )
            )
            self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
            self.url = f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"
            self._resources = resources.pop_all()
        return self

    async def __aexit__(self, *_):
        self._server.close()
        for handler in self._handlers:
            handler.cancel()
        await asyncio.gather(*self._handlers, return_exceptions=True)
        await self._server.wait_closed()
        await self._resources.aclose()

    async def _handle(self, reader, writer):
        handler = asyncio.current_task()
        self._handlers.add(handler)
        try:
            await self._relay(reader, writer)
        except (
            ValueError,
            OSError,
            EOFError,
            HTTPException,
            httpx.HTTPError,
            asyncio.LimitOverrunError,
        ):
            # Close the socket without logging credentials or upstream bodies.
            pass
        finally:
            writer.close()
            try:
                with suppress(OSError):
                    await writer.wait_closed()
            finally:
                self._handlers.discard(handler)

    async def _relay(self, reader, writer):
        async with asyncio.timeout(30):
            head = await reader.readuntil(b"\r\n\r\n")
            request_line, _, header_bytes = head.partition(b"\r\n")
            method, path, protocol = request_line.split()
            route = _PUSH_PATH.fullmatch(path)
            if method != b"POST" or protocol != b"HTTP/1.1" or route is None:
                return
            headers = parse_headers(io.BytesIO(header_bytes))
            lengths = headers.get_all("Content-Length", [])
            credentials = headers.get_all("Authorization", [])
            if (
                len(lengths) != 1
                or not re.fullmatch(r"[0-9]{1,8}", lengths[0])
                or "Transfer-Encoding" in headers
                or headers.get("Content-Type") != "application/json"
                or len(credentials) != 1
                or not hmac.compare_digest(
                    credentials[0].encode("utf-8"), self._authorization
                )
            ):
                return
            size = int(lengths[0])
            if not 0 < size <= 16 << 20:
                return
            body = await reader.readexactly(size)

        self.push_count += 1
        attempt = self.push_count
        request = httpx.Request(
            "POST",
            self._origin + path.decode("ascii"),
            headers={
                "Authorization": headers["Authorization"],
                "Content-Type": "application/json",
                "Accept-Encoding": "identity",
            },
            content=body,
        )
        async with aclosing(await self._http.send(request, stream=True)) as response:
            raw = bytearray()
            async for block in response.aiter_raw():
                if len(raw) + len(block) > 4 << 20:
                    return
                raw.extend(block)
            content_type = response.headers.get("Content-Type", "")
            encoding = response.headers.get("Content-Encoding", "identity")
            if (
                encoding.lower() == "identity"
                and content_type.split(";", 1)[0].strip().lower() == "application/json"
            ):
                if attempt == 1 and response.status_code == 201:
                    self.dropped = _observe(route[1], body, raw, "created")
                    if self.dropped is not None:
                        return
                if attempt == 2 and response.status_code == 200:
                    self.replayed = _observe(route[1], body, raw, "unchanged")

            writer.write(
                f"HTTP/1.1 {response.status_code} Upstream\r\n"
                f"Content-Length: {len(raw)}\r\n"
                f"Content-Type: {content_type}\r\n"
                f"Content-Encoding: {encoding}\r\n"
                "Connection: close\r\n\r\n".encode("latin-1")
            )
            writer.write(raw)
            await writer.drain()


def _observe(kb_id, body, raw, expected_status):
    """Bind a receipt to the forwarded version and native content revision."""
    try:
        request = json.loads(body)
        stored = _json_bytes({"blocks": request["blocks"]["blocks"], "push_format": 1})
        receipt = _receipt(
            json.loads(raw),
            kb_id.decode("ascii"),
            request["externalRecordId"],
            request["version"],
            hashlib.sha256(stored).hexdigest()[:16],
        )
    except (KeyError, TypeError, ValueError, KnowledgeApiError):
        return None
    if receipt.status != expected_status:
        return None
    return ObservedPush(receipt, hashlib.sha256(body).hexdigest())


def _connector_origin(value: str) -> str:
    """Allow a fixed TLS origin, or plaintext only to the local test fixture."""
    try:
        parsed = urlsplit(value)
        if (
            not parsed.hostname
            or parsed.port == 0
            or parsed.username is not None
            or parsed.path not in {"", "/"}
            or any(
                ord(char) < 33 or ord(char) == 127 or char in "\\?#" for char in value
            )
            or (
                parsed.scheme != "https"
                and not re.fullmatch(
                    r"http://(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?/?", value
                )
            )
        ):
            raise ValueError
        httpx.URL(value)
    except (httpx.InvalidURL, TypeError, ValueError):
        raise ValueError("Use an HTTPS or loopback HTTP connector origin") from None
    return value.rstrip("/")
