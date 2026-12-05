"""One-shot bounded Office, CSV and HTML extractor for StandardDocumentParser.

Read one file on stdin and emit sections, bounded optional raster bytes, or a
fixed error code. Network OCR happens in the parent after package validation.
The parent enforces a deadline and kills/waits for this child on timeout.
"""

import json
import logging
import sys

from defusedxml.common import DefusedXmlException

from agentic_rag.data_platform.csv_page_bundle import CSV_PAGE_BUNDLE_TYPE
from agentic_rag.data_platform.office_package import OfficeError, read_package
from agentic_rag.data_platform.parsing import (
    DOCX_TYPE,
    HTML_TYPE,
    XLSX_TYPE,
    ParseLimits,
)


def extract(
    content: bytes, mime: str, limits: ParseLimits, *, include_images: bool = False
) -> dict:
    """Apply per-input budgets and execute the selected actual format parser."""
    if not content or len(content) > limits.max_bytes:
        raise OfficeError("archive")
    if mime == "text/csv":
        from agentic_rag.data_platform.spreadsheet_parsing import parse_csv

        return parse_csv(content, limits)
    if mime == CSV_PAGE_BUNDLE_TYPE:
        from agentic_rag.data_platform.csv_page_bundle import parse_csv_page_bundle

        return parse_csv_page_bundle(content, limits)
    if mime == HTML_TYPE:
        from agentic_rag.data_platform.html_parsing import parse_html

        return parse_html(content, limits)
    parts = read_package(content, limits, mime, include_images=include_images)
    if mime == DOCX_TYPE:
        from agentic_rag.data_platform.office_parsing import parse_docx

        return parse_docx(content, parts, limits)
    if mime == XLSX_TYPE:
        from agentic_rag.data_platform.spreadsheet_parsing import parse_xlsx

        return parse_xlsx(content, parts, limits)
    raise OfficeError("invalid")


def main() -> None:
    """Translate private parser exceptions to fixed codes without stderr text."""
    logging.disable(logging.CRITICAL)
    try:
        limits = ParseLimits(**json.loads(sys.argv[2]))
        payload = extract(
            sys.stdin.buffer.read(limits.max_bytes + 1),
            sys.argv[1],
            limits,
            include_images=sys.argv[3:] == ["--embedded-images"],
        )
    except OfficeError as error:
        payload = {"error": str(error)}
    except DefusedXmlException:
        payload = {"error": "unsafe"}
    except Exception:  # noqa: BLE001 - no document/library details may escape
        payload = {"error": "invalid"}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
