"""Bounded, non-extracting OOXML package inspection shared by Office parsers.

ZIP expanded bytes, XML bytes/nodes, row/cell counts and emitted text have
independent budgets. These checks plus a process deadline reduce resource use;
they do not constitute an operating-system memory sandbox.
"""

import base64
import io
import json
import re
import zipfile
from collections.abc import Iterable
from pathlib import PurePosixPath
from xml.etree.ElementTree import Element

from defusedxml.ElementTree import iterparse

from agentic_rag.data_platform.parsing import DOCX_TYPE, XLSX_TYPE, ParseLimits

NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\Z")
CHART_PART = re.compile(r"(?:word|xl)/charts/chart[\w-]{0,64}\.xml", re.ASCII)
DRAWING_PART = re.compile(r"xl/drawings/drawing[\w-]{0,64}\.xml", re.ASCII)
CHART_WORKBOOK = re.compile(r"(?:word|xl)/embeddings/[\w .-]{1,120}\.xlsx", re.ASCII)
CHART_RELS = re.compile(
    r"(?:(?:word|xl)/charts/_rels/chart[\w-]{0,64}|xl/drawings/_rels/drawing[\w-]{0,64})"
    r"\.xml\.rels",
    re.ASCII,
)
MEDIA_PART = re.compile(
    r"(?:word|xl)/media/[\w .-]{1,120}\.(?i:png|jpeg|jpg)", re.ASCII
)
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
IMAGE_REL = REL_NS + "/image"
_MEDIA_FORMATS = {
    "png": ("image/png", "PNG", b"\x00\x00\x00\x00IEND\xaeB\x60\x82"),
    "jpg": ("image/jpeg", "JPEG", b"\xff\xd9"),
    "jpeg": ("image/jpeg", "JPEG", b"\xff\xd9"),
}
_MAX_IMAGE_PIXELS = 8_000_000
_MAX_MEDIA_PIXELS = 24_000_000

OFFICE_ERRORS = {
    "invalid": "Office/CSV file is invalid or cannot be extracted",
    "archive": "Office archive exceeds the entry or expanded-byte limit",
    "media": "Office images exceed the count, expanded-byte or pixel limit",
    "image": "Office contains invalid embedded image data",
    "xml": "Office XML exceeds the byte or node limit",
    "unsafe": "Office package contains unsafe XML or archive entries",
    "unsupported": "Office contains unsupported content; image/chart/OCR or document review is required",
    "structure": "Office/CSV exceeds the row, column, cell or section limit",
    "characters": "Extracted text exceeds the character limit",
    "utf8": "CSV file must use UTF-8 encoding",
    "empty": "Office/CSV file has no extractable content",
    "html_empty": "HTML file has no extractable text",
    "html_structure": "HTML is incomplete or exceeds the structure limit",
    "html_utf8": "HTML file must use UTF-8 encoding",
}


class OfficeError(ValueError):
    """Internal safe error code; no document or library exception details."""


def join_bounded(parts: Iterable[str], separator: str, max_chars: int) -> str:
    """Join text lazily, counting separators before retaining each fragment."""
    fragments = []
    characters = 0
    for part in parts:
        characters += len(part) + (len(separator) if fragments else 0)
        if characters > max_chars:
            raise OfficeError("characters")
        fragments.append(part)
    return separator.join(fragments)


class SectionBuilder:
    """Track aggregate structural/output limits before adding source sections."""

    def __init__(self, limits: ParseLimits) -> None:
        self.limits = limits
        self.sections: list[dict] = []
        self.characters = 0
        self.rows = 0
        self.cells = 0
        self.images: dict[str, bytes] = {}
        self.image_placements = 0

    def count_row(self, columns: int) -> None:
        """Count emitted rectangular cells, including explicit nulls."""
        self.rows += 1
        self.cells += columns
        if (
            columns > self.limits.max_columns
            or self.rows > self.limits.max_rows
            or self.cells > self.limits.max_cells
        ):
            raise OfficeError("structure")

    def add(self, text: str, locator: dict[str, str | int]) -> None:
        """Append nonempty text; reject the whole file on any exceeded budget."""
        if not text.strip():
            return
        self.characters += len(text)
        if self.characters > self.limits.max_chars:
            raise OfficeError("characters")
        self._append(text, locator)

    def add_joined(
        self,
        parts: Iterable[str],
        separator: str,
        locator: dict[str, str | int],
        *,
        empty: str = "",
    ) -> None:
        """Append a section only after its fragments fit the remaining character budget."""
        value = join_bounded(parts, separator, self.limits.max_chars - self.characters)
        self.add(value or empty, locator)

    def add_image(self, part: str, data: bytes, locator: dict[str, str | int]) -> None:
        """Reserve an ordered OCR section and store its validated bytes once."""
        self.image_placements += 1
        if self.image_placements > self.limits.max_media_count:
            raise OfficeError("media")
        self.images[part] = data
        self._append("", {**locator, "image_part": part})

    def _append(self, text: str, locator: dict[str, str | int]) -> None:
        if len(self.sections) >= self.limits.max_sections:
            raise OfficeError("structure")
        self.sections.append({"text": text, "source_locator": locator})

    def finish(self) -> dict:
        """Return all sections or reject an entirely empty document."""
        if not self.sections:
            raise OfficeError("empty")
        payload = {"sections": self.sections}
        if self.images:
            payload["images"] = {
                part: base64.b64encode(data).decode("ascii")
                for part, data in self.images.items()
            }
        return payload


def cell_text(value: object) -> str:
    """Quote text/control characters so column boundaries survive cleaning."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def is_chart_package_part(name: str, mime: str) -> bool:
    """Identify candidate chart parts that the format parser must account for."""
    prefix = {DOCX_TYPE: "word/", XLSX_TYPE: "xl/"}.get(mime)
    return bool(
        prefix
        and name.startswith(prefix)
        and any(
            pattern.fullmatch(name)
            for pattern in (CHART_PART, DRAWING_PART, CHART_WORKBOOK, CHART_RELS)
        )
    )


def office_image_mime(name: str, mime: str) -> str | None:
    """Return the expected MIME for a canonical PNG/JPEG part of this Office type."""
    prefix = {DOCX_TYPE: "word/", XLSX_TYPE: "xl/"}.get(mime)
    if prefix and name.startswith(prefix) and MEDIA_PART.fullmatch(name):
        return _MEDIA_FORMATS[name.rsplit(".", 1)[1].lower()][0]
    return None


def read_package(
    content: bytes, limits: ParseLimits, mime: str, *, include_images: bool = False
) -> dict[str, bytes]:
    """Inspect every entry without filesystem extraction, then return its bytes.

    Duplicates, path aliases, encrypted entries, DTD/entities, macros, embedded
    objects and external data relationships fail closed. Raster media are
    opt-in. Drawings, images and charts need subsequent graph validation.
    """
    result: dict[str, bytes] = {}
    total = 0
    media_parts: dict[str, str] = {}
    media_bytes = media_pixels = 0
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        entries = package.infolist()
        if len(entries) > limits.max_archive_entries:
            raise OfficeError("archive")
        for entry in entries:
            name = entry.filename
            path = PurePosixPath(name)
            if (
                not name
                or "\\" in name
                or name.startswith("/")
                or ".." in path.parts
                or str(path) != name.rstrip("/")
                or name in result
                or entry.flag_bits & 1
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            ):
                raise OfficeError("unsafe")
            if entry.is_dir():
                continue
            lowered = name.lower()
            image_mime = office_image_mime(name, mime) if include_images else None
            if (
                not image_mime
                and not is_chart_package_part(name, mime)
                and any(
                    part in lowered
                    for part in (
                        "vbaproject",
                        "vbasignature",
                        "/activex/",
                        "/embeddings/",
                        "/charts/",
                        "/drawings/",
                        "/media/",
                        "/externallinks/",
                        "/pivot",
                        "/slicers/",
                        "/ctrlprops/",
                        "/diagrams/",
                    )
                )
            ):
                raise OfficeError("unsupported")
            is_xml = lowered.endswith((".xml", ".rels"))
            bound = min(
                limits.max_expanded_bytes - total,
                limits.max_xml_bytes if is_xml else limits.max_expanded_bytes,
            )
            if image_mime and (
                len(media_parts) >= limits.max_media_count
                or entry.file_size > limits.max_media_bytes - media_bytes
            ):
                raise OfficeError("media")
            if entry.file_size > bound:
                raise OfficeError(
                    "xml"
                    if is_xml and entry.file_size <= limits.max_expanded_bytes - total
                    else "archive"
                )
            if image_mime:
                bound = min(bound, limits.max_media_bytes - media_bytes)
            with package.open(entry) as stream:
                data = stream.read(bound + 1)
            if len(data) > bound:
                raise OfficeError("media" if image_mime else "archive")
            total += len(data)
            result[name] = data
            if image_mime:
                media_parts[name] = image_mime
                media_bytes += len(data)
                media_pixels += _validate_image(
                    name, data, _MAX_MEDIA_PIXELS - media_pixels
                )
            if is_xml:
                root = safe_xml(data, limits)
                if lowered == "[content_types].xml":
                    for item in root:
                        value = item.attrib.get("ContentType", "").lower()
                        if any(
                            word in value
                            for word in ("macroenabled", "vba", "oleobject")
                        ):
                            raise OfficeError("unsupported")
                if lowered.endswith(".rels"):
                    for relationship in root:
                        kind = relationship.get("Type", "")
                        if (
                            (
                                relationship.get("TargetMode") == "External"
                                and not kind.endswith("/hyperlink")
                            )
                            or (kind == IMAGE_REL and not include_images)
                            or (
                                kind.endswith(("/package", "/oleObject"))
                                and not CHART_RELS.fullmatch(name)
                            )
                        ):
                            raise OfficeError("unsupported")
    if "[Content_Types].xml" not in result:
        raise OfficeError("invalid")
    if media_parts:
        _check_media_types(result["[Content_Types].xml"], media_parts, limits)
    return result


def _validate_image(name: str, data: bytes, pixels_left: int) -> int:
    # Pillow is installed by the backend's required fast-agent dependency.
    from PIL import Image

    _, image_format, end = _MEDIA_FORMATS[name.rsplit(".", 1)[1].lower()]
    if not data.endswith(end):
        raise OfficeError("image")
    try:
        with Image.open(io.BytesIO(data), formats=(image_format,)) as image:
            pixels = image.width * image.height
            if not 0 < pixels <= min(_MAX_IMAGE_PIXELS, pixels_left):
                raise OfficeError("media")
            if image.format != image_format or getattr(image, "n_frames", 1) != 1:
                raise OfficeError("image")
            image.verify()
        # verify() checks PNG chunks. Decoding also catches malformed pixel data.
        with Image.open(io.BytesIO(data), formats=(image_format,)) as image:
            image.load()
    except Image.DecompressionBombError:
        raise OfficeError("media") from None
    except OfficeError:
        raise
    except (OSError, SyntaxError, ValueError):
        raise OfficeError("image") from None
    return pixels


def _check_media_types(data: bytes, media: dict[str, str], limits: ParseLimits) -> None:
    types = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    root = safe_xml(data, limits)
    if root.tag != types + "Types":
        raise OfficeError("invalid")
    defaults = {}
    overrides = {}
    for item in root:
        if item.tag == types + "Default":
            key, entries = item.attrib["Extension"].lower(), defaults
        elif item.tag == types + "Override":
            key, entries = item.attrib["PartName"], overrides
        else:
            raise OfficeError("invalid")
        if key in entries:
            raise OfficeError("invalid")
        entries[key] = item.attrib["ContentType"].lower()
    for part, mime in media.items():
        extension = part.rsplit(".", 1)[1].lower()
        if overrides.get("/" + part, defaults.get(extension)) != mime:
            raise OfficeError("image")


def safe_xml(data: bytes, limits: ParseLimits) -> Element:
    """Parse XML with DTD/entities forbidden and an independent node budget."""
    if len(data) > limits.max_xml_bytes:
        raise OfficeError("xml")
    parser = iterparse(
        io.BytesIO(data),
        events=("start",),
        forbid_dtd=True,
        forbid_entities=True,
        forbid_external=True,
    )
    for count, _ in enumerate(parser, 1):
        if count > limits.max_xml_nodes:
            raise OfficeError("xml")
    return parser.root
