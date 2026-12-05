"""Remote page OCR using the Mistral and DeepSeek HTTPS protocols.

Only bytes from the original object are sent to the operator-configured HTTPS
endpoint. The worker loads no OCR models and does not render the source locally.
PDF page counts are obtained independently in a deadline-limited child process.
"""

import asyncio
import base64
import json
import math
import re
import subprocess
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from time import monotonic
from urllib.parse import urlsplit

import httpx

from agentic_rag.data_platform.contracts import RawObject
from agentic_rag.data_platform.deepseek_ocr import (
    DEEPSEEK_OCR_PATH,
)
from agentic_rag.data_platform.deepseek_ocr import (
    build_request as build_deepseek_request,
)
from agentic_rag.data_platform.deepseek_ocr import (
    complete_pages as deepseek_complete_pages,
)
from agentic_rag.data_platform.parsing import (
    ParsedDocument,
    ParsedSection,
    ParseLimits,
    ParsingError,
)

_MIB = 1024 * 1024
_PDF = "application/pdf"
_SIGNATURES = {
    _PDF: b"%PDF-",
    "image/jpeg": b"\xff\xd8\xff",
    "image/png": b"\x89PNG\r\n\x1a\n",
}
OCR_TYPES = frozenset(_SIGNATURES)
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
_IMAGE_PLACEHOLDER = re.compile(r"!\[img-\d+\.[A-Za-z0-9]+\]\(img-\d+\.[A-Za-z0-9]+\)")
_UPLOAD_CHUNK = 48 * 1024  # Divisible by three so base64 padding appears only at EOF.
_REQUEST_END = b'"}}'
_TIMEOUT = "Remote OCR timed out"
_INVALID_RESPONSE = "Remote OCR returned an invalid response"
_MISTRAL_OCR_PATH = "/v1/ocr"


@dataclass(frozen=True, slots=True)
class RemoteOCRConfig:
    """Operator settings for a supported HTTPS OCR endpoint.

    The exact path selects Mistral (/v1/ocr) or DeepSeek (/v1/tools/ocr).
    The key and endpoint are excluded from repr. Limits cover source bytes,
    encoded request, response bytes and total time.
    """

    api_key: str = field(repr=False)
    endpoint: str = field(default="https://api.mistral.ai/v1/ocr", repr=False)
    model: str = "mistral-ocr-latest"
    limits: ParseLimits = field(default_factory=ParseLimits)
    max_request_bytes: int = 12 * _MIB
    max_response_bytes: int = 8 * _MIB

    def __post_init__(self) -> None:
        try:
            if (
                not isinstance(self.endpoint, str)
                or len(self.endpoint) > 2048
                or any(not 33 <= ord(char) <= 126 for char in self.endpoint)
                or any(char in self.endpoint for char in ("?", "#", "\\", "%"))
            ):
                raise ValueError
            url = urlsplit(self.endpoint)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username is not None
                or url.path not in {_MISTRAL_OCR_PATH, DEEPSEEK_OCR_PATH}
                or url.port == 0
            ):
                raise ValueError
            httpx.URL(self.endpoint)
        except (ValueError, httpx.InvalidURL):
            raise ValueError("Invalid remote OCR HTTPS endpoint") from None
        if (
            type(self.api_key) is not str
            or not 1 <= len(self.api_key) <= 4096
            or any(not 33 <= ord(char) <= 126 for char in self.api_key)
        ):
            raise ValueError("Invalid remote OCR API key")
        if type(self.model) is not str or not _MODEL_ID.fullmatch(self.model):
            raise ValueError("Invalid remote OCR model")
        if not isinstance(self.limits, ParseLimits) or (
            self.limits.max_bytes > 32 * _MIB
            or self.limits.max_stream_bytes > 8 * _MIB
            or self.limits.max_pages > 1000
            or self.limits.max_chars > 2_000_000
            or type(self.limits.timeout_seconds) not in (int, float)
            or not math.isfinite(self.limits.timeout_seconds)
            or self.limits.timeout_seconds > 300
        ):
            raise ValueError("Invalid remote OCR parse limits")
        if (
            type(self.max_request_bytes) is not int
            or not 1 <= self.max_request_bytes <= 48 * _MIB
            or type(self.max_response_bytes) is not int
            or not 1 <= self.max_response_bytes <= 32 * _MIB
        ):
            raise ValueError("Invalid remote OCR HTTP byte limits")

    @property
    def uses_deepseek(self) -> bool:
        """Select the request and page contract from the validated endpoint."""
        return urlsplit(self.endpoint).path == DEEPSEEK_OCR_PATH


class RemoteOCRParser:
    """Synchronous DocumentParser for PDF, PNG and JPEG, run in a worker thread.

    Construct with trusted deployment config. Each parse owns its connection and
    deadline, with no redirects, environment proxy, retry or provider URL lookup.
    `transport` is an optional test transport and must be usable by that call's
    event loop. All published parse errors exclude provider bodies and secrets.
    """

    def __init__(
        self,
        config: RemoteOCRConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._transport = transport

    @property
    def parser_id(self) -> str:
        """Identify the OCR provider in document parsing provenance."""
        return "deepseek-ocr-v1" if self._config.uses_deepseek else "mistral-ocr-v1"

    def validate_input(self, content: bytes, content_type: str) -> str:
        """Check MIME, signature and request size without network I/O; return MIME."""
        if type(content_type) is not str:
            raise ParsingError("Unsupported remote OCR file type")
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime not in OCR_TYPES:
            raise ParsingError("Unsupported remote OCR file type")
        if (
            type(content) is not bytes
            or not 0 < len(content) <= self._config.limits.max_bytes
        ):
            raise ParsingError("Remote OCR file is empty or exceeds the byte limit")
        signature = _SIGNATURES[mime]
        if len(content) <= len(signature) or not content.startswith(signature):
            raise ParsingError("File signature does not match remote OCR content type")
        self._build_request(content, mime)
        return mime

    def parse(self, raw: RawObject) -> ParsedDocument:
        """Return complete ordered page text, or raise a safe ParsingError.

        PDF positions are physical, one-based pages. A raster image has image
        locator 1. Missing, duplicate or textless pages fail the whole file.
        Other formats should be dispatched to a different parser by the caller.
        """
        deadline = monotonic() + self._config.limits.timeout_seconds
        return self._parse(raw.content, raw.content_type, deadline)

    def parse_image(self, content: bytes, mime: str, *, deadline: float) -> str:
        """OCR one PNG/JPEG using the caller's absolute monotonic time limit."""
        if mime not in ("image/png", "image/jpeg"):
            raise ParsingError("Unsupported remote OCR file type")
        deadline = min(deadline, monotonic() + self._config.limits.timeout_seconds)
        return self._parse(content, mime, deadline).sections[0].text

    def _parse(
        self, content: bytes, content_type: str, deadline: float
    ) -> ParsedDocument:
        _remaining(deadline)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise ParsingError("Remote OCR must run in a synchronous worker")
        mime = self.validate_input(content, content_type)
        page_count = self._pdf_pages(content, deadline) if mime == _PDF else 1
        if page_count > self._config.limits.max_sections:
            raise ParsingError("Remote OCR file exceeds the section limit")
        # Closing this owned loop does not wait for an OS DNS lookup that was
        # already running when the async request deadline cancelled its await.
        loop = asyncio.new_event_loop()
        try:
            body = loop.run_until_complete(self._fetch(content, mime, deadline))
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()
        result = self._decode(body, mime, page_count)
        _remaining(deadline)
        return result

    def _pdf_pages(self, content: bytes, deadline: float) -> int:
        limits = self._config.limits
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    __name__,
                    str(limits.max_pages),
                    str(limits.max_stream_bytes),
                ],
                input=content,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=_remaining(deadline),
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == "win32"
                else 0,
            )
        except subprocess.TimeoutExpired:
            raise ParsingError(_TIMEOUT) from None
        except OSError:
            raise ParsingError("Remote OCR could not start PDF page count") from None
        if result.returncode == 2:
            raise ParsingError("Encrypted PDF cannot be sent to remote OCR")
        if result.returncode == 3:
            raise ParsingError("Remote OCR file exceeds the page limit")
        if result.returncode or not (
            1 <= len(result.stdout) <= 4 and result.stdout.isdigit()
        ):
            raise ParsingError("Remote OCR could not count PDF pages")
        return int(result.stdout)

    def _request_prefix(self, mime: str) -> bytes:
        document_type = b"document_url" if mime == _PDF else b"image_url"
        return (
            b'{"model":'
            + json.dumps(self._config.model).encode("ascii")
            + b',"include_image_base64":false,"include_blocks":false,"document":{"type":"'
            + document_type
            + b'","'
            + document_type
            + b'":"data:'
            + mime.encode("ascii")
            + b";base64,"
        )

    @staticmethod
    def _request_size(prefix: bytes, content: bytes) -> int:
        return len(prefix) + 4 * ((len(content) + 2) // 3) + len(_REQUEST_END)

    def _build_request(self, content: bytes, mime: str) -> httpx.Request:
        config = self._config
        headers = {
            "Authorization": f"Bearer {config.api_key}",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        }
        if config.uses_deepseek:
            request = build_deepseek_request(config.endpoint, headers, content, mime)
        else:
            prefix = self._request_prefix(mime)
            request = httpx.Request(
                "POST",
                config.endpoint,
                content=_encode_request(prefix, content),
                headers={
                    **headers,
                    "Content-Type": "application/json",
                    "Content-Length": str(self._request_size(prefix, content)),
                },
            )
        length = request.headers.get("Content-Length", "")
        if not length.isdecimal() or int(length) > config.max_request_bytes:
            raise ParsingError("Remote OCR request exceeds the byte limit")
        return request

    async def _fetch(self, content: bytes, mime: str, deadline: float) -> bytearray:
        try:
            timeout = _remaining(deadline)
            async with (
                asyncio.timeout(timeout),
                httpx.AsyncClient(
                    transport=self._transport,
                    timeout=httpx.Timeout(timeout),
                    trust_env=False,
                    follow_redirects=False,
                ) as client,
            ):
                response = await client.send(
                    self._build_request(content, mime), stream=True
                )
                try:
                    return await _read_response(
                        response, self._config.max_response_bytes
                    )
                finally:
                    await response.aclose()
        except (TimeoutError, httpx.TimeoutException):
            raise ParsingError(_TIMEOUT) from None
        except (httpx.HTTPError, httpx.StreamError):
            raise ParsingError("Remote OCR request failed") from None

    def _decode(self, body: bytearray, mime: str, page_count: int) -> ParsedDocument:
        try:
            result = json.loads(
                body.decode("utf-8"),
                object_pairs_hook=_unique_keys,
                parse_constant=_invalid_constant,
            )
        except (ValueError, RecursionError):
            raise ParsingError(_INVALID_RESPONSE) from None
        if not isinstance(result, dict):
            raise ParsingError(_INVALID_RESPONSE)
        if self._config.uses_deepseek:
            pages = deepseek_complete_pages(result, page_count)
            text_key = "text"
        else:
            pages = _mistral_complete_pages(result, page_count)
            text_key = "markdown"
        if len(pages) != page_count:
            raise ParsingError("Remote OCR did not return every source page")
        texts: dict[int, str] = {}
        chars = 0
        for page in pages:
            index = page.get("index") if isinstance(page, dict) else None
            if type(index) is not int or not 0 <= index < page_count or index in texts:
                raise ParsingError("Remote OCR returned invalid page positions")
            value = page.get(text_key)
            if not isinstance(value, str) or "\0" in value:
                raise ParsingError(_INVALID_RESPONSE)
            chars += len(value)
            if chars > self._config.limits.max_chars:
                raise ParsingError("Remote OCR text exceeds the character limit")
            if not _IMAGE_PLACEHOLDER.sub("", value).strip():
                raise ParsingError("Remote OCR returned a source page without text")
            try:
                value.encode("utf-8")
            except UnicodeEncodeError:
                raise ParsingError(_INVALID_RESPONSE) from None
            texts[index] = value
        sections = (
            tuple(
                ParsedSection(texts[index], page_number=index + 1)
                for index in range(page_count)
            )
            if mime == _PDF
            else (ParsedSection(texts[0], source_locator={"image_number": 1}),)
        )
        return ParsedDocument(sections, self.parser_id)


def _mistral_complete_pages(result: dict, page_count: int) -> list:
    pages = result.get("pages")
    usage = result.get("usage_info")
    model = result.get("model")
    if (
        not isinstance(pages, list)
        or not isinstance(usage, dict)
        or not (isinstance(model, str) and _MODEL_ID.fullmatch(model))
    ):
        raise ParsingError(_INVALID_RESPONSE)
    processed = usage.get("pages_processed")
    if type(processed) is not int or processed != page_count:
        raise ParsingError("Remote OCR did not return every source page")
    return pages


def _remaining(deadline: float) -> float:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ParsingError(_TIMEOUT)
    return remaining


async def _encode_request(prefix: bytes, content: bytes) -> AsyncIterator[bytes]:
    yield prefix
    for offset in range(0, len(content), _UPLOAD_CHUNK):
        yield base64.b64encode(content[offset : offset + _UPLOAD_CHUNK])
    yield _REQUEST_END


async def _read_response(response: httpx.Response, limit: int) -> bytearray:
    if response.status_code != 200:
        raise ParsingError(f"Remote OCR HTTP request failed ({response.status_code})")
    mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if mime != "application/json" or encoding != "identity":
        raise ParsingError(_INVALID_RESPONSE)
    declared = response.headers.get("content-length")
    if declared is not None:
        if not re.fullmatch(r"[0-9]{1,10}", declared):
            raise ParsingError(_INVALID_RESPONSE)
        if int(declared) > limit:
            raise ParsingError("Remote OCR response exceeds the byte limit")
    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > limit:
            raise ParsingError("Remote OCR response exceeds the byte limit")
        body.extend(chunk)
    if declared is not None and len(body) != int(declared):
        raise ParsingError(_INVALID_RESPONSE)
    return body


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _invalid_constant(_: str) -> None:
    raise ValueError("Nonfinite JSON literal")


def _pdf_page_worker() -> int:
    """Count pages without extracting text or rasterizing in the child only."""
    import io
    import logging

    from pypdf import Configuration, PdfReader

    logging.disable(logging.CRITICAL)
    max_pages, max_stream = map(int, sys.argv[1:3])
    Configuration.zlib_maximum_output_length = max_stream
    Configuration.maximum_declared_stream_length = max_stream
    Configuration.array_based_stream_maximum_output_length = max_stream
    Configuration.lzw_maximum_output_length = max_stream
    Configuration.run_length_maximum_output_length = max_stream
    Configuration.brotli_maximum_output_length = max_stream
    try:
        reader = PdfReader(io.BytesIO(sys.stdin.buffer.read()), strict=True)
        if reader.is_encrypted:
            return 2
        count = len(reader.pages)
    except Exception:  # noqa: BLE001 - do not emit source data from the child
        return 1
    if not 0 < count <= max_pages:
        return 3
    sys.stdout.write(str(count))
    return 0


if __name__ == "__main__":
    raise SystemExit(_pdf_page_worker())
