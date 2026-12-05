"""Actual Office/CSV extraction, provenance and fail-closed resource boundaries."""

import base64
import hashlib
import io
import json
import subprocess
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from docx import Document
from office_fixtures import (
    alter_zip,
    chart_sheet_fixture,
    chart_word_fixture,
    image_word_fixture,
    raster_fixture,
    sheet_fixture,
    word_fixture,
)
from openpyxl import Workbook
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, TwoCellAnchor

from agentic_rag.contracts import Principal
from agentic_rag.data_platform import parsing, remote_ocr
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    RawObject,
    SourceKind,
)
from agentic_rag.data_platform.office_package import OfficeError, join_bounded
from agentic_rag.data_platform.office_worker import extract
from agentic_rag.data_platform.parsing import (
    DOCX_TYPE,
    XLSX_TYPE,
    ParseLimits,
    ParsingError,
    StandardDocumentParser,
)
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.remote_ocr import RemoteOCRConfig, RemoteOCRParser
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.runtime.ocr import OcrFallbackParser


class OfficeImageOCRTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.png, cls.jpeg = raster_fixture("PNG"), raster_fixture("JPEG")
        cls.docx = image_word_fixture(cls.png, cls.jpeg)
        cls.xlsx = chart_sheet_fixture(
            pictures=(
                (cls.png, "F6"),
                (
                    cls.jpeg,
                    TwoCellAnchor(
                        _from=AnchorMarker(col=6, row=7), to=AnchorMarker(col=7, row=9)
                    ),
                ),
            ),
        )

    @staticmethod
    def raw(content, mime):
        return RawObject(
            "raw",
            "tenant",
            "source",
            "office fixture",
            mime,
            content,
            hashlib.sha256(content).hexdigest(),
        )

    def parser(self, handler=None, **limits):
        self.requests = []

        def handle(request):
            self.assertEqual(str(request.url), "https://ocr.example.test/v1/ocr")
            payload = json.loads(request.content)
            prefix, data = payload["document"]["image_url"].split(",", 1)
            self.assertEqual(payload["document"]["type"], "image_url")
            image = base64.b64decode(data, validate=True)
            self.assertEqual(
                image,
                {
                    "data:image/png;base64": self.png,
                    "data:image/jpeg;base64": self.jpeg,
                }[prefix],
            )
            self.requests.append(request)
            if handler:
                return handler(request)
            return httpx.Response(
                200,
                json={
                    "model": "test-ocr",
                    "pages": [{"index": 0, "markdown": f"recognized {prefix}"}],
                    "usage_info": {"pages_processed": 1},
                },
            )

        config = RemoteOCRConfig("test-key", endpoint="https://ocr.example.test/v1/ocr")
        ocr = RemoteOCRParser(config, transport=httpx.MockTransport(handle))
        with patch("agentic_rag.runtime.ocr.RemoteOCRParser", return_value=ocr):
            parser = OcrFallbackParser(config)
        parser.limits = ParseLimits(**limits)
        return parser

    def test_word_ocr_retains_paragraph_nested_cell_header_and_chart_sequence(self):
        parsed = self.parser().parse(self.raw(self.docx, DOCX_TYPE))
        self.assertEqual(parsed.parser, "python-docx-v1+mistral-ocr-v1")
        body, picture, chart = parsed.sections[:3]
        self.assertEqual(body.text, "Quarterly revenue summary")
        self.assertEqual(picture.text, "recognized data:image/png;base64")
        self.assertTrue(chart.text.startswith("chart_title="))
        nested, header = [
            section
            for section in parsed.sections
            if "image_part" in section.source_locator
        ][1:]
        self.assertEqual(
            picture.source_locator,
            {
                "format": "docx",
                "part": "word/document.xml",
                "region": "body",
                "paragraph": 1,
                "drawing": 1,
                "drawing_type": "inline",
                "image_part": "word/media/image1.png",
            },
        )
        self.assertEqual(nested.source_locator["cell_path"], "C1/T1/R1/C1")
        self.assertEqual(nested.source_locator["paragraph"], 1)
        self.assertEqual(nested.source_locator["drawing"], 2)
        self.assertEqual(header.source_locator["part"], "word/header1.xml")
        self.assertEqual(header.source_locator["word_section"], 1)
        self.assertEqual(
            header.source_locator["image_part"], picture.source_locator["image_part"]
        )
        self.assertTrue(all(section.page_number is None for section in parsed.sections))
        self.assertEqual(len(self.requests), 2)

    def test_xlsx_ocr_keeps_sheet_rows_and_mixed_anchor_order(self):
        raw = self.raw(self.xlsx, XLSX_TYPE)
        parsed = self.parser().parse(raw)
        self.assertEqual(parsed.parser, "openpyxl-v1+mistral-ocr-v1")
        rows, jpeg, chart, png = (
            parsed.sections[:4],
            parsed.sections[4],
            parsed.sections[5:-1],
            parsed.sections[-1],
        )
        native = (
            StandardDocumentParser()
            .parse(self.raw(chart_sheet_fixture(), XLSX_TYPE))
            .sections
        )
        self.assertEqual(rows, native[:4])
        self.assertEqual(
            [
                (section.text, section.source_locator["anchor_cell"])
                for section in chart
            ],
            [
                (section.text, section.source_locator["anchor_cell"])
                for section in native[4:]
            ],
        )
        self.assertTrue(
            all(section.source_locator["drawing_anchor"] == 2 for section in chart)
        )
        self.assertEqual(png.text, "recognized data:image/png;base64")
        self.assertEqual(
            png.source_locator,
            {
                "format": "xlsx",
                "part": "xl/worksheets/sheet1.xml",
                "sheet": "Quarterly revenue",
                "sheet_state": "visible",
                "region": "image",
                "drawing_part": "xl/drawings/drawing1.xml",
                "drawing_anchor": 3,
                "anchor_type": "oneCellAnchor",
                "anchor_cell": "F6",
                "image_part": "xl/media/image1.png",
            },
        )
        self.assertEqual(jpeg.text, "recognized data:image/jpeg;base64")
        self.assertEqual(jpeg.source_locator["drawing_anchor"], 1)
        self.assertEqual(jpeg.source_locator["anchor_cell"], "G8")
        self.assertEqual(jpeg.source_locator["anchor_end_cell"], "H10")
        self.assertIsNone(jpeg.page_number)
        self.assertEqual(len(self.requests), 2)

    def test_default_rejects_both_formats_and_configured_ocr_skips_native_documents(
        self,
    ):
        for content, mime, native in (
            (self.docx, DOCX_TYPE, word_fixture()),
            (self.xlsx, XLSX_TYPE, sheet_fixture()),
        ):
            raw = self.raw(native, mime)
            with self.subTest(mime=mime):
                with self.assertRaisesRegex(ParsingError, "OCR or document review"):
                    StandardDocumentParser().parse(self.raw(content, mime))
                self.assertEqual(
                    self.parser().parse(raw), StandardDocumentParser().parse(raw)
                )
                self.assertEqual(self.requests, [])

    def test_entire_document_rejects_missing_invalid_or_unsupported_media_before_ocr(
        self,
    ):
        word_media = "word/media/image2.jpg"
        sheet_rels = "xl/drawings/_rels/drawing1.xml.rels"
        for content, mime in (
            (
                alter_zip(
                    self.docx,
                    replacements={
                        word_media: lambda _: b"\xff\xd8\xffbad image\xff\xd9",
                    },
                ),
                DOCX_TYPE,
            ),
            (
                alter_zip(
                    self.xlsx,
                    replacements={
                        sheet_rels: lambda data: data.replace(
                            b"/xl/media/image2.jpeg", b"/xl/media/missing.jpeg"
                        ),
                    },
                ),
                XLSX_TYPE,
            ),
            (
                alter_zip(
                    self.xlsx,
                    replacements={
                        sheet_rels: lambda data: data.replace(
                            b'Target="/xl/media/image2.jpeg"',
                            b'TargetMode="External" Target="https://untrusted.example.test/image.jpeg"',
                        ),
                    },
                ),
                XLSX_TYPE,
            ),
            (
                alter_zip(self.docx, added={"word/media/unsupported.gif": b"GIF89a"}),
                DOCX_TYPE,
            ),
            (
                alter_zip(self.docx, added={"word/media/unclaimed.png": self.png}),
                DOCX_TYPE,
            ),
            (
                alter_zip(
                    self.docx,
                    replacements={
                        "word/document.xml": lambda data: data.replace(
                            b"r:embed=", b"r:link="
                        ),
                    },
                ),
                DOCX_TYPE,
            ),
        ):
            with self.subTest(mime=mime):
                with self.assertRaises(ParsingError):
                    self.parser().parse(self.raw(content, mime))
                self.assertEqual(self.requests, [])

    def test_shared_media_count_and_expanded_byte_budget_precede_ocr(self):
        for limits in (
            {"max_media_count": 2},  # two parts but three Word placements
            {"max_media_bytes": len(self.png) + len(self.jpeg) - 1},
        ):
            with (
                self.subTest(limits=limits),
                self.assertRaisesRegex(ParsingError, "images exceed the count"),
            ):
                self.parser(**limits).parse(self.raw(self.docx, DOCX_TYPE))
            self.assertEqual(self.requests, [])

    def test_image_only_document_is_extractable_and_ocr_text_counts_toward_limit(self):
        document = Document()
        document.add_picture(io.BytesIO(self.png))
        output = io.BytesIO()
        document.save(output)
        raw = self.raw(output.getvalue(), DOCX_TYPE)
        (section,) = self.parser().parse(raw).sections
        self.assertEqual(section.text, "recognized data:image/png;base64")
        self.assertEqual(section.source_locator["paragraph"], 1)

        with self.assertRaisesRegex(ParsingError, "character limit"):
            self.parser(max_chars=len(section.text) - 1).parse(raw)
        self.assertEqual(len(self.requests), 1)

    def test_provider_failure_in_second_image_rejects_the_whole_document(self):
        def handle(_):
            if len(self.requests) == 2:
                return httpx.Response(502, text="private provider response")
            return httpx.Response(
                200,
                json={
                    "model": "test-ocr",
                    "pages": [{"index": 0, "markdown": "first image"}],
                    "usage_info": {"pages_processed": 1},
                },
            )

        with self.assertRaisesRegex(
            ParsingError, r"Remote OCR HTTP request failed \(502\)"
        ):
            self.parser(handle).parse(self.raw(self.docx, DOCX_TYPE))
        self.assertEqual(len(self.requests), 2)

    def test_ocr_requests_share_the_remaining_time_after_office_extraction(self):
        now = 100.0
        timeouts = []
        run = subprocess.run

        def run_worker(*args, **kwargs):
            nonlocal now
            result = run(*args, **kwargs)
            now += 4
            return result

        def handle(request):
            nonlocal now
            timeouts.append(request.extensions["timeout"]["read"])
            now += 4
            return httpx.Response(
                200,
                json={
                    "model": "test-ocr",
                    "pages": [{"index": 0, "markdown": "image text"}],
                    "usage_info": {"pages_processed": 1},
                },
            )

        with (
            patch.object(parsing, "monotonic", lambda: now),
            patch.object(remote_ocr, "monotonic", lambda: now),
            patch.object(parsing.subprocess, "run", side_effect=run_worker),
            self.assertRaisesRegex(ParsingError, "timed out"),
        ):
            self.parser(handle, timeout_seconds=10).parse(
                self.raw(self.xlsx, XLSX_TYPE)
            )
        self.assertEqual(timeouts, [6, 2])


class OfficeParsingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docx, cls.xlsx = word_fixture(), sheet_fixture()

    def parse(self, content, mime, **limits):
        raw = RawObject(
            "raw",
            "tenant",
            "source",
            "fixture",
            mime,
            content,
            hashlib.sha256(content).hexdigest(),
        )
        return StandardDocumentParser(ParseLimits(**limits)).parse(raw)

    def test_actual_docx_paragraph_table_header_footer_order_and_locators(self):
        parsed = self.parse(self.docx, DOCX_TYPE)
        self.assertEqual(parsed.parser, "python-docx-v1")
        texts = [section.text for section in parsed.sections]
        self.assertIn("财务分析", texts[0])
        self.assertIn('C2="170,899,152,276.34"', texts[2])
        self.assertIn('C3=""', texts[2])
        self.assertIn("表格后面的分析", texts[3])
        self.assertTrue(any("页眉" in value for value in texts))
        self.assertTrue(any("页脚" in value for value in texts))
        self.assertEqual(parsed.sections[2].source_locator["row"], 2)
        self.assertTrue(all(section.page_number is None for section in parsed.sections))

    def test_actual_xlsx_financial_lexemes_formulas_nulls_hidden_and_merges(self):
        parsed = self.parse(self.xlsx, XLSX_TYPE)
        self.assertEqual(parsed.parser, "openpyxl-v1")
        text = "\n".join(section.text for section in parsed.sections)
        for expected in (
            "170899152276.34",
            "C2=null",
            'number_format="0.00%"',
            "=B2*2",
            "not_calculated",
            "cache_unverified",
            "merged_cells=A5:C5",
            "不能静默丢失隐藏表内容",
            "报表页眉",
        ):
            self.assertIn(expected, text)
        row = next(
            section
            for section in parsed.sections
            if section.source_locator.get("row") == 3
            and section.source_locator.get("sheet") == "利润表"
        )
        self.assertEqual(row.source_locator["row_state"], "hidden")
        self.assertEqual(row.source_locator["cell_range"], "A3:C3")

    def test_formula_cache_is_labelled_unverified_and_stored_precision_is_retained(
        self,
    ):
        content = alter_zip(
            self.xlsx,
            replacements={
                "xl/worksheets/sheet1.xml": lambda data: data.replace(
                    b"<f>B2*2</f><v></v>", b"<f>B2*2</f><v>341798304552.68</v>"
                ).replace(b"170899152276.34", b"170899152276.340001")
            },
        )
        text = "\n".join(
            section.text for section in self.parse(content, XLSX_TYPE).sections
        )
        self.assertIn("170899152276.340001", text)
        self.assertIn('cached="341798304552.68"', text)

    def test_xlsx_chart_cache_retains_precision_sparse_indices_and_anchor(self):
        parsed = self.parse(chart_sheet_fixture(), XLSX_TYPE)
        chart = [
            section
            for section in parsed.sections
            if "chart_part" in section.source_locator
        ]
        self.assertEqual(chart[0].text, 'chart_title="Revenue by quarter"')
        points = chart[1:]
        self.assertEqual(
            [point.source_locator["chart_point"] for point in points], [0, 1, 2]
        )
        self.assertIn(
            'chart_data=cache_unverified | series="Revenue" | cat="Q1" | val="100.250000000000001"; number_format="0.00"',
            points[0].text,
        )
        self.assertIn('cat="Q2" | val=null', points[1].text)
        self.assertIn('cat="Q3" | val="101.25"', points[2].text)
        self.assertEqual(
            points[0].source_locator,
            {
                "format": "xlsx",
                "part": "xl/worksheets/sheet1.xml",
                "sheet": "Quarterly revenue",
                "sheet_state": "visible",
                "region": "chart",
                "drawing_part": "xl/drawings/drawing1.xml",
                "drawing_anchor": 1,
                "anchor_cell": "E5",
                "chart_part": "xl/charts/chart1.xml",
                "chart_series": 1,
                "chart_point": 0,
            },
        )
        self.assertIsNone(points[0].page_number)

    def test_word_chart_locates_paragraph_nested_cell_and_header(self):
        parsed = self.parse(chart_word_fixture(), DOCX_TYPE)
        titles = [
            section
            for section in parsed.sections
            if section.text.startswith("chart_title=")
        ]
        self.assertEqual(len(titles), 3)
        body, cell, header = (section.source_locator for section in titles)
        self.assertEqual(body["part"], "word/document.xml")
        self.assertEqual(body["paragraph"], 1)
        self.assertEqual(body["drawing"], 1)
        self.assertEqual(cell["table"], 1)
        self.assertEqual(cell["row"], 1)
        self.assertEqual(cell["cell_path"], "C1/T1/R1/C1")
        self.assertEqual(header["part"], "word/header1.xml")
        self.assertEqual(header["region"], "header")
        self.assertEqual(header["word_section"], 1)
        self.assertTrue(
            all(
                section.source_locator["chart_part"] == "word/charts/chart1.xml"
                for section in titles
            )
        )

    def test_charts_without_saved_data_or_with_external_data_fail_closed(self):
        external = alter_zip(
            chart_word_fixture(),
            replacements={
                "word/charts/_rels/chart1.xml.rels": lambda data: data.replace(
                    b'Target="../embeddings/chart-data.xlsx"',
                    b'TargetMode="External" Target="https://example.invalid/chart-data.xlsx"',
                ),
            },
        )
        for content, mime in (
            (chart_sheet_fixture(save_cache=False), XLSX_TYPE),
            (external, DOCX_TYPE),
        ):
            with (
                self.subTest(mime=mime),
                self.assertRaisesRegex(ParsingError, "unsupported"),
            ):
                self.parse(content, mime)

    def test_chart_rows_count_against_the_same_budget_as_worksheet_rows(self):
        with self.assertRaisesRegex(ParsingError, "row, column, cell or section limit"):
            self.parse(chart_sheet_fixture(), XLSX_TYPE, max_rows=6)

    def test_structured_csv_quoted_multiline_empty_ragged_and_unicode(self):
        content = '\ufeff季度,营收,说明\r\n一季度,"1,234.50","第一行\n第二行"\r\n二季度,,\r\n额外\r\n'.encode()
        parsed = self.parse(content, "text/csv")
        self.assertEqual(parsed.parser, "csv-v1")
        self.assertEqual(len(parsed.sections), 4)
        self.assertIn('C2="1,234.50"', parsed.sections[1].text)
        self.assertIn("第一行\\n第二行", parsed.sections[1].text)
        self.assertEqual(parsed.sections[1].source_locator["line_start"], 2)
        self.assertEqual(parsed.sections[1].source_locator["line_end"], 3)
        self.assertIn('C2=""', parsed.sections[2].text)
        self.assertEqual(parsed.sections[3].source_locator["columns"], 1)

    def test_invalid_csv_encoding_unclosed_quote_and_nul_fail_safely(self):
        for content in (
            b"\xff,raw-secret",
            b'"raw-secret,unclosed',
            b"a\x00raw-secret",
        ):
            with (
                self.subTest(content=content),
                self.assertRaises(ParsingError) as error,
            ):
                self.parse(content, "text/csv")
            self.assertNotIn("raw-secret", str(error.exception))

    def test_empty_office_and_zip_mime_mismatch_fail(self):
        empty = io.BytesIO()
        Document().save(empty)
        for content, mime in (
            (empty.getvalue(), DOCX_TYPE),
            (b"PK\x03\x04not-valid", XLSX_TYPE),
            (self.xlsx, DOCX_TYPE),
            (self.docx, XLSX_TYPE),
        ):
            with self.subTest(mime=mime), self.assertRaises(ParsingError):
                self.parse(content, mime)

    def test_old_binary_macro_and_nonzip_types_are_not_accepted(self):
        parser = StandardDocumentParser()
        for mime in (
            "application/msword",
            "application/vnd.ms-excel",
            "application/vnd.ms-excel.sheet.macroEnabled.12",
        ):
            with self.assertRaises(ParsingError):
                parser.validate_input(self.xlsx, mime)
        with self.assertRaises(ParsingError):
            parser.validate_input(b"binary secret", DOCX_TYPE)

    def test_macro_media_orphan_chart_embedding_and_external_data_reject_before_publish(
        self,
    ):
        for name, value in (
            ("word/vbaProject.bin", b"synthetic-private"),
            ("word/media/image.png", b"synthetic-private"),
            ("word/embeddings/a.bin", b"synthetic-private"),
            ("word/embeddings/unlinked.xlsx", b"synthetic-private"),
            ("word/charts/chart1.xml", b"<chartSpace/>"),
        ):
            content = alter_zip(self.docx, added={name: value})
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ParsingError, "unsupported"),
            ):
                self.parse(content, DOCX_TYPE)
        content = alter_zip(
            self.docx,
            replacements={
                "word/_rels/document.xml.rels": lambda data: data.replace(
                    b"</Relationships>",
                    b'<Relationship Id="rExternal" Type="external-data" TargetMode="External" Target="http://169.254.169.254"/></Relationships>',
                )
            },
        )
        with self.assertRaises(ParsingError):
            self.parse(content, DOCX_TYPE)

    def test_word_fields_revisions_math_and_unsupported_text_fail_closed(self):
        for element in (
            b"<w:fldSimple/>",
            b"<w:ins/>",
            b"<w:footnoteReference/>",
            b'<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"/>',
        ):
            content = alter_zip(
                self.docx,
                replacements={
                    "word/document.xml": lambda data, element=element: data.replace(
                        b"<w:body>", b"<w:body>" + element
                    )
                },
            )
            with self.subTest(element=element), self.assertRaises(ParsingError):
                self.parse(content, DOCX_TYPE)

    def test_xml_dtd_entities_and_path_traversal_reject_without_fetch_or_extraction(
        self,
    ):
        for addition in (
            {"../private.xml": b"x"},
            {
                "word/private.xml": b'<!DOCTYPE a [<!ENTITY secret SYSTEM "file:///private">]><a>&secret;</a>'
            },
        ):
            content = alter_zip(self.docx, added=addition)
            with self.subTest(names=list(addition)), self.assertRaises(ParsingError):
                self.parse(content, DOCX_TYPE)

    def test_archive_expansion_entry_xml_node_and_character_limits(self):
        for limits in (
            {"max_archive_entries": 1},
            {"max_expanded_bytes": 512},
            {"max_xml_bytes": 256},
            {"max_xml_nodes": 2},
            {"max_chars": 1},
            {"max_sections": 1},
        ):
            with self.subTest(limits=limits), self.assertRaises(ParsingError):
                self.parse(self.docx, DOCX_TYPE, **limits)

    def test_joined_text_budget_counts_separators_and_stops_consuming(self):
        self.assertEqual(join_bounded(iter(("甲", "乙")), " | ", 5), "甲 | 乙")

        def fragments():
            yield "甲"
            yield "乙"
            self.fail("Fragments after the limit must not be produced")

        with self.assertRaisesRegex(OfficeError, "^characters$"):
            join_bounded(fragments(), " | ", 4)

    def test_tabular_text_fits_exact_character_budget(self):
        for mime, content in (
            (DOCX_TYPE, self.docx),
            (XLSX_TYPE, self.xlsx),
            ("text/csv", b'quarter,"plain value"\nQ1,42\n'),
        ):
            with self.subTest(mime=mime):
                expected = extract(content, mime, ParseLimits())
                character_count = sum(
                    len(section["text"]) for section in expected["sections"]
                )
                self.assertEqual(
                    extract(content, mime, ParseLimits(max_chars=character_count)),
                    expected,
                )
                with self.assertRaisesRegex(OfficeError, "^characters$"):
                    extract(content, mime, ParseLimits(max_chars=character_count - 1))

    def test_row_column_cell_and_sparse_dimension_limits(self):
        for limits in ({"max_rows": 1}, {"max_columns": 1}, {"max_cells": 1}):
            with self.subTest(limits=limits), self.assertRaises(ParsingError):
                self.parse(self.xlsx, XLSX_TYPE, **limits)
        content = alter_zip(
            self.xlsx,
            replacements={
                "xl/worksheets/sheet1.xml": lambda data: data.replace(
                    b'ref="A1:C5"', b'ref="A1:XFD1048576"'
                )
            },
        )
        with self.assertRaises(ParsingError):
            self.parse(content, XLSX_TYPE)

    def test_docx_budgets_merged_row_before_expanding_cells(self):
        document = Document()
        table = document.add_table(rows=1, cols=3)
        table.cell(0, 0).merge(table.cell(0, 2)).text = "季度说明"
        payload = io.BytesIO()
        document.save(payload)
        content = payload.getvalue()

        parsed = self.parse(content, DOCX_TYPE, max_columns=3, max_cells=3)
        self.assertEqual(parsed.sections[0].source_locator["columns"], 3)
        self.assertIn('C3="季度说明"', parsed.sections[0].text)
        with (
            patch("agentic_rag.data_platform.office_parsing._Cell") as materialize,
            self.assertRaisesRegex(OfficeError, "^structure$"),
        ):
            extract(content, DOCX_TYPE, ParseLimits(max_columns=2))
        materialize.assert_not_called()

    def test_docx_reuses_vertical_merge_content_across_rows(self):
        document = Document()
        table = document.add_table(rows=3, cols=2)
        table.cell(0, 0).merge(table.cell(2, 1)).text = "季度说明"
        content = io.BytesIO()
        document.save(content)

        parsed = self.parse(content.getvalue(), DOCX_TYPE, max_rows=3, max_cells=6)
        self.assertEqual(len(parsed.sections), 3)
        for number, section in enumerate(parsed.sections, 1):
            self.assertEqual(section.source_locator["row"], number)
            self.assertEqual(section.text, 'C1="季度说明" | C2="季度说明"')

    def test_xlsx_budgets_all_worksheets_before_loading(self):
        workbook = Workbook()
        for worksheet in (workbook.active, workbook.create_sheet("Second")):
            worksheet["A1"] = "季度说明"
            worksheet.merge_cells("A1:B2")
        payload = io.BytesIO()
        workbook.save(payload)
        workbook.close()
        content = payload.getvalue()

        parsed = self.parse(content, XLSX_TYPE, max_rows=4, max_columns=2, max_cells=8)
        self.assertEqual(
            sum("merged_cells=A1:B2" in section.text for section in parsed.sections), 2
        )
        with (
            patch(
                "agentic_rag.data_platform.spreadsheet_parsing.load_workbook"
            ) as load,
            self.assertRaisesRegex(OfficeError, "^structure$"),
        ):
            extract(
                content, XLSX_TYPE, ParseLimits(max_rows=4, max_columns=2, max_cells=7)
            )
        load.assert_not_called()

    def test_xlsx_keeps_hyperlink_text_in_bounded_worksheet(self):
        workbook = Workbook()
        cell = workbook.active["A1"]
        cell.value = "季度说明"
        cell.hyperlink = "#Sheet!A2"
        content = io.BytesIO()
        workbook.save(content)
        workbook.close()

        parsed = self.parse(content.getvalue(), XLSX_TYPE, max_cells=1)
        self.assertEqual(parsed.sections[0].text, 'A1="季度说明"')

    def test_timeout_and_failed_child_never_expose_private_errors(self):
        with (
            patch(
                "agentic_rag.data_platform.parsing.subprocess.run",
                side_effect=subprocess.TimeoutExpired("private", 1),
            ),
            self.assertRaisesRegex(ParsingError, "timed out"),
        ):
            self.parse(self.docx, DOCX_TYPE)
        with (
            patch(
                "agentic_rag.data_platform.parsing.subprocess.run",
                return_value=subprocess.CompletedProcess([], 1, b"", b"private"),
            ),
            self.assertRaisesRegex(ParsingError, "process failed"),
        ):
            self.parse(self.xlsx, XLSX_TYPE)

    def test_actual_timeout_terminates_and_reaps_only_the_owned_child(self):
        children = []
        create_process = subprocess.Popen

        def record_process(*args, **kwargs):
            child = create_process(*args, **kwargs)
            children.append(child)
            return child

        with (
            patch("subprocess.Popen", side_effect=record_process),
            self.assertRaisesRegex(ParsingError, "timed out"),
        ):
            self.parse(self.docx, DOCX_TYPE, timeout_seconds=0.001)
        self.assertEqual(len(children), 1)
        self.assertIsNotNone(children[0].poll())

    def test_locator_and_scalar_validation_rejects_invalid_child_output(self):
        for payload in (
            {"sections": []},
            {"sections": [{"text": "a", "source_locator": {"x": []}}]},
            {"sections": [{"text": 3, "source_locator": {}}]},
        ):
            with (
                patch(
                    "agentic_rag.data_platform.parsing.subprocess.run",
                    return_value=subprocess.CompletedProcess(
                        [], 0, json.dumps(payload).encode()
                    ),
                ),
                self.assertRaises(ParsingError),
            ):
                self.parse(self.docx, DOCX_TYPE)


class OfficeLifecycleTests(unittest.TestCase):
    def test_actual_sqlite_office_pipeline_reopen_rebuild_preserves_raw_and_locators(
        self,
    ):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "office.db"
            owner = Principal("tenant", "owner")
            for name, mime, content in (
                ("word", DOCX_TYPE, word_fixture()),
                ("sheet", XLSX_TYPE, sheet_fixture()),
                ("chart", XLSX_TYPE, chart_sheet_fixture()),
                ("csv", "text/csv", b"quarter,revenue\nQ1,1234.50\nQ2,1234.50"),
            ):
                with self.subTest(name=name), ExitStack() as resources:
                    database = SQLiteDatabase(path)
                    resources.callback(database.close)
                    store = SQLiteDataPlatformStore(database)
                    service = DataPlatformService(store, InMemoryIndexPublisher())
                    source = service.register_source(
                        owner, name="Office", kind=SourceKind.FILE
                    )
                    version, job = service.ingest_file(
                        owner,
                        source_id=source.id,
                        document_key=name,
                        name=name,
                        content=content,
                        content_type=mime,
                    )
                    published = service.process_document(owner, version.id, job)
                    self.assertEqual(published.status, DocumentStatus.PUBLISHED)
                    self.assertEqual(
                        store.get_raw_object("tenant", version.raw_object_id).content,
                        content,
                    )
                    chunks = store.list_chunks("tenant", version.id)
                    self.assertTrue(chunks)
                    if name == "chart":
                        self.assertTrue(
                            any(
                                chunk.metadata["source_locator"].get("chart_part")
                                == "xl/charts/chart1.xml"
                                and chunk.metadata["source_locator"].get("anchor_cell")
                                == "E5"
                                for chunk in chunks
                            )
                        )
                    self.assertTrue(
                        all(
                            chunk.metadata["source_locator"]["format"]
                            in {"docx", "xlsx", "csv"}
                            for chunk in chunks
                        )
                    )
                    self.assertTrue(
                        all(
                            chunk.metadata["offset_basis"] == "cleaned_section"
                            for chunk in chunks
                        )
                    )
                    database.close()
                    database = SQLiteDatabase(path)
                    resources.callback(database.close)
                    try:
                        store = SQLiteDataPlatformStore(database)
                        service = DataPlatformService(store, InMemoryIndexPublisher())
                        rebuilt, next_job = service.rebuild_document(owner, version.id)
                        result = service.process_document(owner, rebuilt.id, next_job)
                        self.assertEqual(result.raw_object_id, published.raw_object_id)
                        self.assertEqual(result.cleaned_text, published.cleaned_text)
                        rebuilt_chunks = store.list_chunks("tenant", rebuilt.id)
                        self.assertEqual(
                            [
                                chunk.metadata["source_locator"]
                                for chunk in rebuilt_chunks
                            ],
                            [chunk.metadata["source_locator"] for chunk in chunks],
                        )
                        self.assertEqual(
                            service.get_job(owner, next_job).status, JobStatus.SUCCEEDED
                        )
                    finally:
                        database.close()
