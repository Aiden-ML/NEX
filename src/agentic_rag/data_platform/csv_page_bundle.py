"""Package exact CSV page bodies and extract page-local CSV sections."""

from __future__ import annotations

import csv
import io
import stat
import struct
import zipfile
from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agentic_rag.data_platform.office_package import SectionBuilder
    from agentic_rag.data_platform.parsing import ParseLimits

CSV_PAGE_BUNDLE_TYPE = "application/vnd.agentic-rag.csv-pages+zip"
_MAX_PAGES = 32
_END_SIGNATURE = b"PK\x05\x06"
_END_RECORD = struct.Struct("<4x4H2IH")
_CENTRAL_HEADER = struct.Struct("<4s24x3H12x")
_LOCAL_HEADER = struct.Struct("<4s2xHH4xIIIHH")
_UTF8_FILENAME_FLAG = 0x800
_PAGE_NAME = "pages/{:04d}.csv"
_NAME_SIZE = len(_PAGE_NAME.format(1))
_CENTRAL_ENTRY_SIZE = _CENTRAL_HEADER.size + _NAME_SIZE


def build_csv_page_bundle(pages: Sequence[bytes]) -> bytes:
    """Package one to 32 ordered page bodies byte-for-byte in a stable ZIP.

    Raise ValueError for an invalid page count or a ZIP exceeding the default
    ParseLimits byte limit. CSV content is validated separately by the worker.
    """
    from agentic_rag.data_platform.parsing import ParseLimits

    if not 1 <= len(pages) <= _MAX_PAGES:
        raise ValueError("CSV page bundle requires one to 32 pages")
    max_bytes = ParseLimits().max_bytes
    entry_overhead = _LOCAL_HEADER.size + _NAME_SIZE + _CENTRAL_ENTRY_SIZE
    if _END_RECORD.size + sum(len(page) + entry_overhead for page in pages) > max_bytes:
        raise ValueError("CSV page bundle exceeds the byte limit")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", allowZip64=False) as archive:
        for page_number, page in enumerate(pages, 1):
            entry = zipfile.ZipInfo(
                _PAGE_NAME.format(page_number), (1980, 1, 1, 0, 0, 0)
            )
            entry.create_system = 3  # Fixed Unix metadata on all platforms.
            entry.external_attr = (stat.S_IFREG | 0o600) << 16
            archive.writestr(entry, page, compress_type=zipfile.ZIP_STORED)
    if buffer.tell() > max_bytes:
        raise ValueError("CSV page bundle exceeds the byte limit")
    return buffer.getvalue()


def _directory_offset(content: bytes, page_limit: int) -> int:
    """Bound central-directory records before ZipFile allocates entry objects."""
    from agentic_rag.data_platform.office_package import OfficeError

    end = len(content) - _END_RECORD.size
    if end < 0 or not content.startswith(_END_SIGNATURE, end):
        raise zipfile.BadZipFile
    disk, central_disk, disk_count, count, size, offset, comment_size = (
        _END_RECORD.unpack_from(content, end)
    )
    if (
        disk != 0
        or central_disk != 0
        or disk_count != count
        or offset + size != end
        or comment_size != 0
    ):
        raise zipfile.BadZipFile
    if not 1 <= count <= page_limit:
        raise OfficeError("archive")
    if size != count * _CENTRAL_ENTRY_SIZE:
        raise zipfile.BadZipFile
    for cursor in range(offset, end, _CENTRAL_ENTRY_SIZE):
        fields = _CENTRAL_HEADER.unpack_from(content, cursor)
        if fields != (b"PK\x01\x02", _NAME_SIZE, 0, 0):
            raise zipfile.BadZipFile
    return offset


def _validate_local_entries(
    content: bytes, entries: list[zipfile.ZipInfo], directory_offset: int
) -> None:
    """Verify that the local ZIP records match the directory and fill the archive."""
    offset = 0
    for entry in sorted(entries, key=lambda item: item.header_offset):
        if (
            entry.header_offset != offset
            or offset + _LOCAL_HEADER.size > directory_offset
        ):
            raise zipfile.BadZipFile
        signature, flags, method, crc, packed_size, size, name_size, extra_size = (
            _LOCAL_HEADER.unpack_from(content, offset)
        )
        name_start = offset + _LOCAL_HEADER.size
        name_end = name_start + name_size
        data_end = name_end + entry.file_size
        if (
            signature != b"PK\x03\x04"
            or flags != entry.flag_bits
            or method != zipfile.ZIP_STORED
            or (crc, packed_size, size) != (entry.CRC, entry.file_size, entry.file_size)
            or extra_size != 0
            or data_end > directory_offset
            or name_size != _NAME_SIZE
            or content[name_start:name_end] != entry.filename.encode("ascii")
        ):
            raise zipfile.BadZipFile
        offset = data_end
    if offset != directory_offset:
        raise zipfile.BadZipFile


def _page_entries(
    archive: zipfile.ZipFile, limits: ParseLimits
) -> list[zipfile.ZipInfo]:
    """Require the exact page names and only ordinary stored files."""
    from agentic_rag.data_platform.office_package import OfficeError

    entries = sorted(archive.infolist(), key=lambda entry: entry.orig_filename)
    for page_number, entry in enumerate(entries, 1):
        file_type = stat.S_IFMT(entry.external_attr >> 16)
        if (
            entry.orig_filename != _PAGE_NAME.format(page_number)
            or entry.compress_type != zipfile.ZIP_STORED
            or entry.flag_bits & ~_UTF8_FILENAME_FLAG
            or entry.file_size != entry.compress_size
            or entry.volume != 0
            or entry.external_attr & 0x10
            or file_type not in (0, stat.S_IFREG)
        ):
            raise OfficeError("unsafe")
    if sum(entry.file_size for entry in entries) > limits.max_expanded_bytes:
        raise OfficeError("archive")
    return entries


def _remaining_limits(builder: SectionBuilder) -> ParseLimits:
    """Give the existing CSV parser only the still-available bundle budget."""
    from agentic_rag.data_platform.office_package import OfficeError

    limits = builder.limits
    rows = limits.max_rows - builder.rows
    cells = limits.max_cells - builder.cells
    sections = limits.max_sections - len(builder.sections)
    characters = limits.max_chars - builder.characters
    if min(rows, cells, sections) <= 0:
        raise OfficeError("structure")
    if characters <= 0:
        raise OfficeError("characters")
    return replace(
        limits,
        max_rows=rows,
        max_cells=cells,
        max_sections=sections,
        max_chars=characters,
    )


def parse_csv_page_bundle(content: bytes, limits: ParseLimits) -> dict:
    """Validate a stored ZIP and return the CSV worker payload for all pages.

    The bundle uses plain ZIP records with sizes in both headers and no extra
    fields or comments. Entries are read in page order without file extraction.
    Each page begins with the same parsed header and uses the same row width.
    Only a single-page bundle can contain a header without data. Every record
    counts toward the bundle limits and retains its page-local row and lines.
    Raise OfficeError with a fixed worker error code on invalid input.
    """
    from agentic_rag.data_platform.office_package import OfficeError, SectionBuilder
    from agentic_rag.data_platform.spreadsheet_parsing import parse_csv

    if not content or len(content) > limits.max_bytes:
        raise OfficeError("archive")
    builder = SectionBuilder(limits)
    header = None
    try:
        directory_offset = _directory_offset(
            content, min(_MAX_PAGES, limits.max_pages, limits.max_archive_entries)
        )
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = _page_entries(archive, limits)
            _validate_local_entries(content, entries, directory_offset)

            for page_number, entry in enumerate(entries, 1):
                page_limits = _remaining_limits(builder)
                sections = parse_csv(archive.read(entry), page_limits)["sections"]
                columns = sections[0]["source_locator"]["columns"]
                page_header = sections[0]["text"]
                if (
                    not columns
                    or (header is not None and page_header != header)
                    or (len(entries) > 1 and len(sections) < 2)
                ):
                    raise OfficeError("invalid")
                header = page_header
                for section in sections:
                    locator = section["source_locator"]
                    if locator["columns"] != columns:
                        raise OfficeError("invalid")
                    builder.count_row(columns)
                    builder.add(
                        section["text"],
                        {
                            **locator,
                            "csv_page": page_number,
                            "archive_entry": entry.filename,
                        },
                    )
    except (csv.Error, UnicodeDecodeError, zipfile.BadZipFile, NotImplementedError):
        raise OfficeError("invalid") from None
    return builder.finish()
