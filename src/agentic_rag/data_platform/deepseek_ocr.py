"""DeepSeek OCR multipart request and complete page response contract."""

from collections.abc import Mapping

import httpx

from agentic_rag.data_platform.parsing import ParsingError

DEEPSEEK_OCR_PATH = "/v1/tools/ocr"
_PURPOSE = "text_recognition"
_FILE_NAMES = {
    "application/pdf": "source.pdf",
    "image/jpeg": "source.jpg",
    "image/png": "source.png",
}


def build_request(
    endpoint: str, headers: Mapping[str, str], content: bytes, mime: str
) -> httpx.Request:
    """Build a sized multipart stream with only the file and recognition mode.

    The caller validates the HTTPS endpoint, MIME and source size, then checks
    the resulting Content-Length before sending. Fixed filenames keep client
    metadata and credentials out of the multipart body.
    """
    return httpx.Request(
        "POST",
        endpoint,
        headers=headers,
        data={"purpose": _PURPOSE},
        files={"file": (_FILE_NAMES[mime], content, mime)},
    )


def complete_pages(result: dict, expected_pages: int) -> list:
    """Return the raw complete pages or reject an error or truncated result.

    An HTTP 200 can carry a provider error after streaming keepalive whitespace.
    The caller has already parsed one bounded JSON object and will apply shared
    position, Unicode and total text validation to the returned pages.
    """
    pages = result.get("pages")
    page_count = result.get("page_count")
    if (
        "error" in result
        or result.get("object") != "ocr.result"
        or result.get("purpose") != _PURPOSE
        or not isinstance(pages, list)
    ):
        raise ParsingError("Remote OCR returned an invalid response")
    if type(page_count) is not int or page_count != expected_pages:
        raise ParsingError("Remote OCR did not return every source page")
    if any(
        not isinstance(page, dict) or page.get("finish_reason") != "stop"
        for page in pages
    ):
        raise ParsingError("Remote OCR returned incomplete page text")
    return pages
