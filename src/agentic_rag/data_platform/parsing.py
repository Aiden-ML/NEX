"""Replaceable file parsing boundary; extracted content is never trusted as clean.

The default parser handles UTF-8 text and text-bearing PDF. PDF work runs in a
short-lived process with a deadline, without OCR or model weights. Raw size,
pages, decompressed streams and output text have separate limits. These bounds
reduce resource use; they are not an operating-system memory sandbox.
"""

from __future__ import annotations

import base64
import json
import math
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Protocol

from agentic_rag.data_platform.contracts import RawObject
from agentic_rag.data_platform.csv_page_bundle import CSV_PAGE_BUNDLE_TYPE

if TYPE_CHECKING:
    from agentic_rag.data_platform.remote_ocr import RemoteOCRParser

TEXT_TYPES = frozenset({"text/plain", "text/markdown"})
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
OFFICE_TYPES = frozenset({DOCX_TYPE, XLSX_TYPE, "text/csv", CSV_PAGE_BUNDLE_TYPE})
HTML_TYPE = "text/html"
SUPPORTED_TYPES = TEXT_TYPES | OFFICE_TYPES | {"application/pdf", HTML_TYPE}


class ParsingError(ValueError):
    """Safe, deterministic parsing failure; messages contain no document content."""


class OcrRequired(ParsingError):
    """A structurally accepted PDF has a page that requires OCR or review."""


@dataclass(frozen=True, slots=True)
class ParseLimits:
    """Per-file resource limits; no input can override them through metadata."""

    max_bytes: int = 8 * 1024 * 1024
    max_chars: int = 2_000_000
    max_pages: int = 250
    max_stream_bytes: int = 4 * 1024 * 1024
    timeout_seconds: float = 30
    max_archive_entries: int = 2048
    max_expanded_bytes: int = 32 * 1024 * 1024
    max_xml_bytes: int = 8 * 1024 * 1024
    max_xml_nodes: int = 200_000
    max_sections: int = 20_000
    max_rows: int = 10_000
    max_columns: int = 256
    max_cells: int = 100_000
    max_media_count: int = 16
    max_media_bytes: int = 4 * 1024 * 1024

    def __post_init__(self) -> None:
        if (
            any(
                type(value) is not int or value <= 0
                for value in (
                    self.max_bytes,
                    self.max_chars,
                    self.max_pages,
                    self.max_stream_bytes,
                    self.max_archive_entries,
                    self.max_expanded_bytes,
                    self.max_xml_bytes,
                    self.max_xml_nodes,
                    self.max_sections,
                    self.max_rows,
                    self.max_columns,
                    self.max_cells,
                    self.max_media_count,
                    self.max_media_bytes,
                )
            )
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ValueError("Parsing limits must be finite positive values")


@dataclass(frozen=True, slots=True)
class ParsedSection:
    """Text, optional physical PDF page and format-specific source coordinates.

    Office coordinates identify paragraphs, table rows, worksheet ranges or
    drawing anchors without implying physical pages. Locators must contain no
    extracted body text.
    """

    text: str
    page_number: int | None = None
    source_locator: Mapping[str, str | int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    """Ordered source sections and parser identity for lineage and citations."""

    sections: tuple[ParsedSection, ...]
    parser: str


class DocumentParser(Protocol):
    """Worker-owned parser port; implementations may call a remote parser API."""

    def parse(self, raw: RawObject) -> ParsedDocument:
        """Extract ordered sections or raise ParsingError; never publish or clean."""
        ...


class StandardDocumentParser:
    """Parse supported files with explicit bounds and safe failure reporting."""

    def __init__(
        self,
        limits: ParseLimits | None = None,
        *,
        image_ocr: RemoteOCRParser | None = None,
    ) -> None:
        """Opt into embedded Office image extraction with the configured OCR parser."""
        self.limits = limits or ParseLimits()
        self._image_ocr = image_ocr

    def validate_input(self, content: bytes, content_type: str) -> str:
        """Validate intake size/type; return normalized MIME before persisting.

        This checks the PDF signature, not its full syntax. Full parsing occurs
        after raw storage, so invalid/encrypted/scanned inputs retain failed jobs.
        """

        mime = content_type.split(";", 1)[0].strip().lower()
        if not content or len(content) > self.limits.max_bytes:
            raise ParsingError("File is empty or exceeds the byte limit")
        if mime not in SUPPORTED_TYPES:
            raise ParsingError("Unsupported file type")
        if mime == "application/pdf" and not content.startswith(b"%PDF-"):
            raise ParsingError("File signature does not match PDF content type")
        if mime in {DOCX_TYPE, XLSX_TYPE} and not content.startswith(b"PK\x03\x04"):
            raise ParsingError("File signature does not match Office content type")
        if mime == CSV_PAGE_BUNDLE_TYPE and not content.startswith(b"PK\x03\x04"):
            raise ParsingError("File signature does not match CSV page bundle type")
        return mime

    def parse(self, raw: RawObject) -> ParsedDocument:
        """Extract UTF-8 or PDF; terminate the owned PDF process on timeout."""

        mime = self.validate_input(raw.content, raw.content_type)
        if mime in OFFICE_TYPES or mime == HTML_TYPE:
            return self._parse_structured(raw.content, mime)
        if mime in TEXT_TYPES:
            try:
                text = raw.content.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise ParsingError("Text file must use UTF-8 encoding") from None
            if len(text) > self.limits.max_chars:
                raise ParsingError("Extracted text exceeds the character limit")
            return ParsedDocument((ParsedSection(text),), "utf8-v1")
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "agentic_rag.data_platform.pdf_worker",
                    str(self.limits.max_pages),
                    str(self.limits.max_chars),
                    str(self.limits.max_stream_bytes),
                ],
                input=raw.content,
                capture_output=True,
                timeout=self.limits.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ParsingError("PDF extraction timed out") from None
        if result.returncode != 0:
            raise ParsingError("PDF extraction process failed")
        try:
            payload = json.loads(result.stdout)
            if payload.get("error"):
                if payload["error"] == "ocr_required":
                    raise OcrRequired(
                        "PDF contains a textless page; OCR or page review is required"
                    )
                errors = {
                    "encrypted": "Encrypted PDF is not supported",
                    "pages": "PDF exceeds the page limit",
                    "stream": "PDF exceeds the content stream limit",
                    "characters": "Extracted text exceeds the character limit",
                    "invalid": "PDF is invalid or cannot be extracted",
                }
                raise ParsingError(errors.get(payload["error"], errors["invalid"]))
            sections = tuple(
                ParsedSection(item["text"], item["page_number"])
                for item in payload["sections"]
            )
            if (
                not sections
                or sum(len(section.text) for section in sections)
                > self.limits.max_chars
            ):
                raise ParsingError("PDF extraction returned empty or excessive text")
        except (KeyError, TypeError, json.JSONDecodeError):
            raise ParsingError("PDF extraction returned invalid output") from None
        return ParsedDocument(sections, "pypdf-v1")

    def _parse_structured(self, content: bytes, mime: str) -> ParsedDocument:
        """Bound structured-file extraction in an owned, deadline-limited child.

        subprocess.run kills and waits for the child on timeout. Child stderr
        and provider exception text never enter public parsing errors.
        """
        label = "HTML" if mime == HTML_TYPE else "Office/CSV"
        image_ocr = self._image_ocr if mime in {DOCX_TYPE, XLSX_TYPE} else None
        deadline = monotonic() + self.limits.timeout_seconds
        command = [
            sys.executable,
            "-m",
            "agentic_rag.data_platform.office_worker",
            mime,
            json.dumps(asdict(self.limits)),
        ]
        if image_ocr is not None:
            command.append("--embedded-images")
        try:
            result = subprocess.run(
                command,
                input=content,
                capture_output=True,
                timeout=self.limits.timeout_seconds,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW
                if sys.platform == "win32"
                else 0,
            )
        except subprocess.TimeoutExpired:
            raise ParsingError(f"{label} extraction timed out") from None
        if result.returncode != 0:
            raise ParsingError(f"{label} extraction process failed")
        from agentic_rag.data_platform.office_package import OFFICE_ERRORS

        try:
            payload = json.loads(result.stdout)
            if payload.get("error"):
                raise ParsingError(
                    OFFICE_ERRORS.get(payload["error"], OFFICE_ERRORS["invalid"])
                )
            sections = tuple(
                ParsedSection(item["text"], source_locator=item["source_locator"])
                for item in payload["sections"]
            )
            if (
                not 0 < len(sections) <= self.limits.max_sections
                or any(not isinstance(section.text, str) for section in sections)
                or sum(len(section.text) for section in sections)
                > self.limits.max_chars
                or any(
                    not isinstance(section.source_locator, dict)
                    or any(
                        not isinstance(key, str) or type(value) not in (str, int)
                        for key, value in section.source_locator.items()
                    )
                    for section in sections
                )
            ):
                raise ParsingError(f"{label} extraction returned invalid output")
            images = payload.get("images", {})
            image_placements = [
                section.source_locator["image_part"]
                for section in sections
                if "image_part" in section.source_locator
            ]
            if (
                not isinstance(images, dict)
                or (image_placements and image_ocr is None)
                or len(image_placements) > self.limits.max_media_count
                or images.keys() != set(image_placements)
                or any(
                    section.text
                    for section in sections
                    if "image_part" in section.source_locator
                )
            ):
                raise ParsingError(f"{label} extraction returned invalid output")
        except (KeyError, TypeError, AttributeError, json.JSONDecodeError):
            raise ParsingError(f"{label} extraction returned invalid output") from None
        parser = {
            DOCX_TYPE: "python-docx-v1",
            XLSX_TYPE: "openpyxl-v1",
            "text/csv": "csv-v1",
            CSV_PAGE_BUNDLE_TYPE: "csv-page-bundle-v1",
            HTML_TYPE: "html-source-v1",
        }[mime]
        if images and image_ocr is not None:
            sections = self._ocr_images(sections, images, image_ocr, mime, deadline)
            parser += f"+{image_ocr.parser_id}"
        if monotonic() >= deadline:
            raise ParsingError(f"{label} extraction timed out")
        return ParsedDocument(sections, parser)

    def _ocr_images(
        self,
        sections: tuple[ParsedSection, ...],
        images: dict[str, str],
        image_ocr: RemoteOCRParser,
        mime: str,
        deadline: float,
    ) -> tuple[ParsedSection, ...]:
        """Preflight every payload, then fill placeholders within one deadline."""
        from agentic_rag.data_platform.office_package import office_image_mime

        bytes_left = self.limits.max_media_bytes
        media: dict[str, tuple[bytes, str]] = {}
        for part, encoded in images.items():
            content_type = office_image_mime(part, mime)
            if (
                content_type is None
                or not isinstance(encoded, str)
                or len(encoded) > 4 * ((bytes_left + 2) // 3)
            ):
                raise ParsingError("Office extraction returned invalid image output")
            try:
                data = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise ParsingError(
                    "Office extraction returned invalid image output"
                ) from None
            if len(data) > bytes_left:
                raise ParsingError("Office extraction returned invalid image output")
            image_ocr.validate_input(data, content_type)
            media[part] = (data, content_type)
            bytes_left -= len(data)

        recognized: dict[str, str] = {}
        output = []
        chars = sum(len(section.text) for section in sections)
        for section in sections:
            part = section.source_locator.get("image_part")
            if part is not None:
                if part not in recognized:
                    recognized[part] = image_ocr.parse_image(
                        *media[part], deadline=deadline
                    )
                text = recognized[part]
                chars += len(text)
                if chars > self.limits.max_chars:
                    raise ParsingError("Extracted text exceeds the character limit")
                section = ParsedSection(text, source_locator=section.source_locator)
            output.append(section)
        return tuple(output)
