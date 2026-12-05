"""Financial table rows must keep labels beside values through HTML parsing."""

import unittest

from agentic_rag.data_platform.html_parsing import parse_html
from agentic_rag.data_platform.parsing import ParseLimits


class HtmlTableRowsTests(unittest.TestCase):
    def test_body_rows_keep_their_own_explicit_table_header_context(self):
        # Regression: separately indexed HTML rows lost their year/period/unit context.
        # Found by /qa on 2026-12-03; financial context evidence is recorded in docs.
        source = b"""<table><thead>
        <tr><th>USD thousands</th><th>Year ended March 31</th></tr>
        <tr><th>Metric</th><th>2022</th><th>2021</th></tr></thead><tbody>
        <tr><th>Operating income</th><td>937</td><td>812</td></tr>
        </tbody></table><table><thead>
        <tr><th>EUR millions</th><th>Quarter ended December 31</th></tr>
        <tr><th>Metric</th><th>2020</th><th>2019</th></tr></thead><tbody>
        <tr><th>Revenue</th><td>64</td><td>59</td></tr></tbody></table>"""
        sections = parse_html(source, ParseLimits())["sections"]
        annual = next(item for item in sections if "Operating income" in item["text"])
        self.assertEqual(
            "USD thousands | Year ended March 31\n"
            "Metric | 2022 | 2021\nOperating income | 937 | 812",
            annual["text"],
        )
        self.assertEqual(4, annual["source_locator"]["line"])
        self.assertEqual(2, annual["source_locator"]["table_header_start_line"])
        quarterly = next(item for item in sections if "Revenue" in item["text"])
        self.assertIn("EUR millions | Quarter ended December 31", quarterly["text"])
        self.assertIn("Metric | 2020 | 2019\nRevenue | 64 | 59", quarterly["text"])
        self.assertNotIn("USD", quarterly["text"])
        self.assertNotIn("March", quarterly["text"])

    def test_nested_blocks_and_line_breaks_preserve_financial_row(self):
        source = b"""<h1>Income</h1><table>
        <tr><th>Metric</th><th>2025</th><th>2024</th></tr>
        <tr><td><div>Net<br>income</div></td>
        <td><p><span>101,832</span></p></td><td><div>88,136</div></td></tr>
        </table><p>Footnote</p>"""
        sections = parse_html(source, ParseLimits())["sections"]
        rows = [item["text"] for item in sections]
        self.assertEqual(
            [
                "Income",
                "Metric | 2025 | 2024",
                "Net income | 101,832 | 88,136",
                "Footnote",
            ],
            rows,
        )
        self.assertEqual(3, sections[2]["source_locator"]["line"])

    def test_empty_cells_keep_columns_and_hidden_content_is_omitted(self):
        source = b"""<table><tr><td></td><td>Revenue
        <script>do_not_index()</script><div>net</div></td><td></td><td>281,724</td>
        </tr></table>"""
        result = parse_html(source, ParseLimits())["sections"]
        self.assertEqual(1, len(result))
        self.assertEqual("| Revenue net | | 281,724", result[0]["text"])
        self.assertEqual("html", result[0]["source_locator"]["format"])

    def test_hidden_xbrl_and_nested_hidden_markup_do_not_pollute_financial_rows(self):
        source = b"""<table><tr><th><span aria-hidden="true">us-gaap:NetIncomeLoss
        <span>nested metadata</span>remaining hidden text</span></th>
        <th>Net income</th><td><span hidden>not visible</span>101,832</td>
        <td><span style="display: none !important">technical metadata</span>88,136</td>
        </tr></table><p>Visible note <img hidden src="x">still visible</p>
        <div style="visibility: hidden">hidden footer</div>"""
        rows = [item["text"] for item in parse_html(source, ParseLimits())["sections"]]
        self.assertEqual(
            ["| Net income | 101,832 | 88,136", "Visible note still visible"], rows
        )


if __name__ == "__main__":
    unittest.main()
