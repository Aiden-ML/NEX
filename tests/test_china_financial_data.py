"""Check A-share identity, period/basis safety and the remote statement boundary."""

import unittest
from datetime import date

import httpx

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.financial_data.china import ChinaSecurity, normalize_statements, number
from agentic_rag.providers.china_finance import AktoolsFinancialClient


def income_row(**changes):
    return {
        "报告日": "20250930",
        "币种": "CNY",
        "类型": "合并期末",
        "营业收入": 100,
        "营业总收入": 110,
        "净利润": 0,
        "公告日期": "20251030",
        "更新日期": "2025-10-30T12:00:00",
        **changes,
    }


class ChinaNormalizationTests(unittest.TestCase):
    def test_security_forms_keep_exchange_and_leading_zeros(self):
        for value in ("000001", "sz000001", "000001.SZ"):
            self.assertEqual(ChinaSecurity.parse(value).ticker, "000001.SZ")
        self.assertEqual(ChinaSecurity.parse("600519.SS").sina_symbol, "sh600519")
        self.assertEqual(ChinaSecurity.parse("920001.BJ").exchange, "BJ")
        for value in ("600519.SZ", "SH000001", "900901", "00700", "AAPL", "../600519"):
            with self.assertRaises(CapabilityError):
                ChinaSecurity.parse(value)

    def test_ytd_is_distinct_from_annual_and_balance_stocks(self):
        rows = {
            "income": [income_row(), income_row(报告日="20251231")],
            "balance": [income_row(资产总计=200)],
        }
        result = normalize_statements(rows)
        quarter = result["income"][date(2025, 9, 30)]
        self.assertEqual(quarter.period_basis, "year_to_date")
        self.assertEqual(quarter.values["revenue"], 100)
        self.assertEqual(quarter.values["total_revenue"], 110)
        self.assertEqual(quarter.values["net_profit"], 0)
        self.assertIsNone(quarter.values["cost_of_revenue"])
        self.assertEqual(result["income"][date(2025, 12, 31)].period_basis, "annual")
        self.assertEqual(
            result["balance"][date(2025, 9, 30)].period_basis, "point_in_time"
        )

    def test_revision_selection_and_conflicts(self):
        old = income_row(营业收入=90)
        new = income_row(营业收入=100, 更新日期="2026-03-01T12:00:00")
        for source in ([old, new], [new, old]):
            result = normalize_statements({"income": source})
            self.assertEqual(result["income"][date(2025, 9, 30)].values["revenue"], 100)
        with self.assertRaises(CapabilityError):
            normalize_statements({"income": [old, income_row(营业收入=101)]})

    def test_parent_company_currency_and_missing_numbers(self):
        self.assertFalse(
            normalize_statements({"income": [income_row(类型="母公司")]})["income"]
        )
        for change in ({"币种": "USD"}, {"报告日": "20250929"}):
            with self.assertRaises(CapabilityError):
                normalize_statements({"income": [income_row(**change)]})
        for value in (None, "--", True, float("nan"), "Infinity"):
            self.assertIsNone(number(value))
        self.assertEqual(number("1,000.50"), 1000.5)


class ChinaProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_three_statement_calls_and_owned_client_boundary(self):
        calls = []

        async def respond(request):
            calls.append(request)
            return httpx.Response(200, json=[income_row()])

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            client = AktoolsFinancialClient(
                "https://data.example", token="private-key", client=http
            )
            batch = await client.statements("600519.SH")
            await client.close()
            self.assertFalse(http.is_closed)
        self.assertEqual(set(batch.rows), {"income", "balance", "cashflow"})
        self.assertEqual(len(calls), 3)
        self.assertTrue(
            all(
                call.url.path == "/api/public/stock_financial_report_sina"
                for call in calls
            )
        )
        self.assertTrue(all(call.url.params["symbol"] == "sh600519" for call in calls))
        self.assertTrue(
            all(call.headers["Authorization"] == "Bearer private-key" for call in calls)
        )

    async def test_rejections_are_not_retried_or_exposed(self):
        for status in (403, 429, 502):
            calls = []

            async def respond(request, calls=calls, status=status):
                calls.append(request)
                return httpx.Response(
                    status, json={"error": "private-provider-message"}
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(respond)
            ) as http:
                client = AktoolsFinancialClient("https://data.example", client=http)
                with self.assertRaises(CapabilityError) as error:
                    await client.statements("600519.SH")
            self.assertEqual(len(calls), 1)
            self.assertNotIn("private-provider-message", str(error.exception))

    async def test_invalid_and_oversized_responses_fail_closed(self):
        for body in (
            b'{"error":"private-message"}',
            b"not-json",
            b"x" * (4 * 1024 * 1024 + 1),
        ):

            async def respond(request, body=body):
                return httpx.Response(200, content=body)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(respond)
            ) as http:
                client = AktoolsFinancialClient("https://data.example", client=http)
                with self.assertRaises(CapabilityError) as error:
                    await client.statements("600519.SH")
            self.assertEqual(error.exception.code, "invalid_response")
            self.assertNotIn("private-message", str(error.exception))


if __name__ == "__main__":
    unittest.main()
