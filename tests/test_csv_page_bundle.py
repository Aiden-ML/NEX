"""Verify exact packaged originals and bounded CSV page extraction."""

import io
import unittest
import warnings
import zipfile
from unittest.mock import patch

from agentic_rag.data_platform.csv_page_bundle import (
    CSV_PAGE_BUNDLE_TYPE,
    build_csv_page_bundle,
    parse_csv_page_bundle,
)
from agentic_rag.data_platform.office_package import OfficeError
from agentic_rag.data_platform.parsing import ParseLimits
from agentic_rag.data_platform.spreadsheet_parsing import parse_csv


def make_archive(entries, compression=zipfile.ZIP_STORED):
    """Write a seekable ZIP so fixtures can exercise noncanonical page names."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for name, page in entries:
            archive.writestr(name, page)
    return buffer.getvalue()


class CsvPageBundleTests(unittest.TestCase):
    def test_packaging_is_stable_and_preserves_every_original_byte(self):
        pages = (
            '\ufeffid,说明\r\n1,"甲\r\n乙"\r\n'.encode(),
            '"id",说明\n2,丙'.encode(),
        )
        bundle = build_csv_page_bundle(pages)
        self.assertEqual(
            CSV_PAGE_BUNDLE_TYPE, "application/vnd.agentic-rag.csv-pages+zip"
        )
        self.assertEqual(bundle, build_csv_page_bundle(list(pages)))
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            self.assertEqual(archive.namelist(), ["pages/0001.csv", "pages/0002.csv"])
            self.assertEqual(
                tuple(archive.read(entry) for entry in archive.infolist()), pages
            )
            self.assertTrue(
                all(
                    entry.compress_type == zipfile.ZIP_STORED
                    for entry in archive.infolist()
                )
            )

        result = parse_csv_page_bundle(bundle, ParseLimits())
        self.assertEqual(result, parse_csv_page_bundle(bundle, ParseLimits()))
        expected = []
        for page_number, page in enumerate(pages, 1):
            for section in parse_csv(page, ParseLimits())["sections"]:
                section["source_locator"].update(
                    csv_page=page_number, archive_entry=f"pages/{page_number:04d}.csv"
                )
                expected.append(section)
        self.assertEqual(result, {"sections": expected})
        self.assertEqual(
            result["sections"][1]["source_locator"],
            {
                "format": "csv",
                "row": 2,
                "line_start": 2,
                "line_end": 3,
                "columns": 2,
                "csv_page": 1,
                "archive_entry": "pages/0001.csv",
            },
        )

    def test_build_checks_page_count_and_counts_zip_overhead(self):
        page = b"header\nvalue\n"
        for pages in ((), (page,) * 33):
            with self.subTest(count=len(pages)), self.assertRaises(ValueError):
                build_csv_page_bundle(pages)
        with self.assertRaises(ValueError):
            build_csv_page_bundle((b"a" * ParseLimits().max_bytes,))

        exact_size = len(build_csv_page_bundle((page,)))
        with patch(
            "agentic_rag.data_platform.parsing.ParseLimits",
            return_value=ParseLimits(max_bytes=exact_size),
        ):
            self.assertEqual(len(build_csv_page_bundle((page,))), exact_size)
            with self.assertRaises(ValueError):
                build_csv_page_bundle((page + b"\n",))

        result = parse_csv_page_bundle(
            build_csv_page_bundle((page,) * 32), ParseLimits()
        )
        self.assertEqual(result["sections"][-1]["source_locator"]["csv_page"], 32)
        oversized = make_archive(
            [(f"pages/{number:04d}.csv", page) for number in range(1, 34)]
        )
        with self.assertRaisesRegex(OfficeError, "^archive$"):
            parse_csv_page_bundle(oversized, ParseLimits())

    def test_budget_is_shared_across_pages_including_headers(self):
        pages = (b"code,amount\na,1\n", b"code,amount\nb,2\n")
        bundle = build_csv_page_bundle(pages)
        payload = parse_csv_page_bundle(bundle, ParseLimits())
        characters = sum(len(section["text"]) for section in payload["sections"])
        exact = {
            "max_bytes": len(bundle),
            "max_expanded_bytes": sum(map(len, pages)),
            "max_pages": 2,
            "max_archive_entries": 2,
            "max_rows": 4,
            "max_columns": 2,
            "max_cells": 8,
            "max_sections": 4,
            "max_chars": characters,
        }
        self.assertEqual(parse_csv_page_bundle(bundle, ParseLimits(**exact)), payload)
        for field, limit in exact.items():
            with self.subTest(field=field), self.assertRaises(OfficeError):
                parse_csv_page_bundle(bundle, ParseLimits(**{field: limit - 1}))

    def test_single_header_only_page(self):
        result = parse_csv_page_bundle(
            build_csv_page_bundle((b"code,amount",)), ParseLimits()
        )
        self.assertEqual(len(result["sections"]), 1)
        self.assertEqual(result["sections"][0]["source_locator"]["row"], 1)

    def test_rejects_an_incomplete_or_inconsistent_page(self):
        first = b"code,amount\na,1\n"
        for partial in (
            b"",
            b"\n",
            b"code,amount\n",
            b"amount,code\n2,b\n",
            b"code,amount\nb\n",
            b"code,amount\nb,2,extra\n",
            b'code,amount\nb,"unterminated',
            b"code,amount\nb,\xff\n",
            b"code,amount\nb,\x00\n",
        ):
            with self.subTest(partial=partial), self.assertRaises(OfficeError):
                parse_csv_page_bundle(
                    build_csv_page_bundle((first, partial)), ParseLimits()
                )

    def test_accepts_seekable_stored_zip_and_orders_pages_by_name(self):
        archive = make_archive(
            [("pages/0002.csv", b"code\nb\n"), ("pages/0001.csv", b"code\na\n")]
        )
        result = parse_csv_page_bundle(archive, ParseLimits())
        self.assertEqual(
            [section["text"] for section in result["sections"]],
            ['C1="code"', 'C1="a"', 'C1="code"', 'C1="b"'],
        )

    def test_rejects_extra_duplicate_missing_and_unsafe_entries(self):
        names_cases = (
            ("pages/0002.csv",),
            ("pages/0001.csv", "pages/0003.csv"),
            ("pages/0001.csv", "pages/0001.csv"),
            ("pages/0001.csv", "pages/"),
            ("pages/0001.csv", "extra.csv"),
            ("../pg/0001.csv",),
        )
        for names in names_cases:
            with self.subTest(names=names), self.assertRaises(OfficeError):
                with warnings.catch_warnings():
                    warnings.filterwarnings(
                        "ignore", message="Duplicate name:", category=UserWarning
                    )
                    archive = make_archive([(name, b"h\nv\n") for name in names])
                parse_csv_page_bundle(archive, ParseLimits())
        compressed = make_archive([("pages/0001.csv", b"h\nv\n")], zipfile.ZIP_DEFLATED)
        with self.assertRaisesRegex(OfficeError, "^unsafe$"):
            parse_csv_page_bundle(compressed, ParseLimits())

    def test_rejects_inconsistent_archive_metadata_and_corrupt_data(self):
        bundle = build_csv_page_bundle((b"label\nvalue\n",))
        central_offset = bundle.index(b"PK\x01\x02")
        encrypted = bytearray(bundle)
        encrypted[6] |= 1
        encrypted[central_offset + 8] |= 1
        local_method = bytearray(bundle)
        local_method[8] = zipfile.ZIP_DEFLATED
        bad_crc = bundle.replace(b"value", b"other")
        for archive in (
            bytes(encrypted),
            bytes(local_method),
            bad_crc,
            bundle + b"trailing",
            bundle[:-1],
        ):
            with self.subTest(archive=archive), self.assertRaises(OfficeError):
                parse_csv_page_bundle(archive, ParseLimits())

    def test_rejects_backslash_in_both_raw_zip_names(self):
        bundle = build_csv_page_bundle((b"label\nvalue\n",))
        canonical_name = b"pages/0001.csv"
        alias = b"pages\\0001.csv"
        # On Windows ZipFile's writer normalizes backslashes to slashes.
        self.assertEqual(bundle.count(canonical_name), 2)
        archive = bundle.replace(canonical_name, alias, 2)
        self.assertEqual(archive.count(alias), 2)
        with self.assertRaisesRegex(OfficeError, "^unsafe$"):
            parse_csv_page_bundle(archive, ParseLimits())
