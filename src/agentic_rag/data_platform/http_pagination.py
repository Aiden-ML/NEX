"""Collect one bounded snapshot from an approved HTTP CSV endpoint."""

import asyncio
import re
from dataclasses import dataclass

import httpx

from agentic_rag.data_platform.http_collection import (
    HttpCollectionConfig,
    HttpCollectionError,
    create_http_collection_client,
    http_collection_headers,
    read_http_collection_body,
)

_CURSOR_HEADER = "X-Next-Cursor"
_SNAPSHOT_HEADER = "X-Snapshot-Id"
_CURSOR_PARAMETER = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,63}")


@dataclass(frozen=True, slots=True)
class HttpCsvPaginationConfig:
    """Configure the cursor query name and page cap for a trusted CSV binding.

    The name must be a 1–64 character ASCII identifier, with hyphens allowed
    after the first character. The cap is 1–32 pages, inclusive. Invalid
    settings raise ValueError. Response header names are fixed.
    """

    cursor_parameter: str = "cursor"
    max_pages: int = 16

    def __post_init__(self) -> None:
        if not isinstance(
            self.cursor_parameter, str
        ) or not _CURSOR_PARAMETER.fullmatch(self.cursor_parameter):
            raise ValueError("Invalid HTTP pagination cursor parameter")
        if type(self.max_pages) is not int or not 1 <= self.max_pages <= 32:
            raise ValueError("Invalid HTTP pagination page limit")


async def fetch_csv_pages(
    config: HttpCollectionConfig,
    pagination: HttpCsvPaginationConfig,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bytes, ...]:
    """Return all raw pages in order, or raise HttpCollectionError with a safe code.

    The caller must authorize the endpoint for enterprise CSV collection. The
    config must pin a CSV endpoint and disable conditional GET. The cumulative
    byte cap and deadline apply to the whole snapshot. The optional transport
    substitutes the network in tests.
    """
    if config.content_type != "text/csv" or config.enable_conditional_get:
        raise HttpCollectionError("source_pagination_invalid_config")

    headers = http_collection_headers(config)
    pages: list[bytes] = []
    seen_cursors: set[str] = set()
    snapshot_id: str | None = None
    params: dict[str, str] | None = None
    remaining_bytes = config.max_bytes
    try:
        async with (
            asyncio.timeout(config.timeout_seconds),
            create_http_collection_client(config, transport=transport) as client,
        ):
            for _ in range(pagination.max_pages):
                if remaining_bytes == 0:
                    raise HttpCollectionError("source_size_limit")
                # Only deployment headers and the snapshot ID carry across pages.
                client.cookies.clear()
                async with client.stream(
                    "GET", config.url, headers=headers, params=params
                ) as response:
                    page, page_snapshot_id, next_cursor = await _read_page(
                        response, config.content_type, remaining_bytes
                    )

                if snapshot_id is not None and page_snapshot_id != snapshot_id:
                    raise HttpCollectionError("source_pagination_snapshot_changed")
                pages.append(page)
                remaining_bytes -= len(page)
                if next_cursor is None:
                    return tuple(pages)
                if next_cursor in seen_cursors:
                    raise HttpCollectionError("source_pagination_cursor_repeated")
                seen_cursors.add(next_cursor)
                snapshot_id = page_snapshot_id
                headers[_SNAPSHOT_HEADER] = snapshot_id
                params = {pagination.cursor_parameter: next_cursor}
    except (TimeoutError, httpx.TimeoutException):
        raise HttpCollectionError("source_timeout") from None
    except (httpx.HTTPError, ValueError):
        raise HttpCollectionError("source_transport_failure") from None

    raise HttpCollectionError("source_pagination_page_limit")


async def _read_page(
    response: httpx.Response, content_type: str, remaining_bytes: int
) -> tuple[bytes, str, str | None]:
    if (
        response.status_code == 200
        and len(response.headers.get_list("content-type")) > 1
    ):
        raise HttpCollectionError("source_content_type_mismatch")
    page = await read_http_collection_body(
        response, content_type=content_type, max_bytes=remaining_bytes
    )
    snapshot_id = _read_token(
        response.headers, _SNAPSHOT_HEADER, "source_pagination_snapshot_invalid"
    )
    if snapshot_id is None:
        raise HttpCollectionError("source_pagination_snapshot_invalid")
    next_cursor = _read_token(
        response.headers, _CURSOR_HEADER, "source_pagination_cursor_invalid"
    )
    return page, snapshot_id, next_cursor


def _read_token(headers: httpx.Headers, name: str, error_code: str) -> str | None:
    name_bytes = name.lower().encode("ascii")
    values = [value for key, value in headers.raw if key.lower() == name_bytes]
    if not values:
        return None
    token = values[0]
    # A comma can indicate that an intermediary combined duplicate fields.
    if (
        len(values) != 1
        or not 1 <= len(token) <= 256
        or b"," in token
        or any(not 33 <= byte <= 126 for byte in token)
    ):
        raise HttpCollectionError(error_code)
    return token.decode("ascii")
