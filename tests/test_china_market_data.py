"""Verify dated China market inputs, exact unit conversion and bounded HTTP calls."""

import copy
import unittest
from datetime import UTC, date, datetime

import httpx

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.financial_data.china_market import normalize_china_market
from agentic_rag.providers.china_finance import AktoolsFinancialClient, ChinaMarketBatch


class ChinaMarketTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rows = {
            "quotes": [{"date": "2026-11-26T00:00:00.000", "close": 1469}],
            "capital": [
                {
                    "证券代码": "600519",
                    "变动日期": "2026-06-30",
                    "公告日期": "2026-08-15",
                    "总股本": 125008.1601,
                }
            ],
            "yields": [
                {"曲线名称": "中债国债收益率曲线", "日期": "2026-11-26", "10年": 1.5912}
            ],
        }
        self.fetched = datetime(2026, 11, 27, tzinfo=UTC)

    def normalize(self):
        return normalize_china_market(
            "600519.SH", ChinaMarketBatch(self.rows, self.fetched), date(2026, 11, 27)
        )

    def test_units_and_dates_remain_separate_and_raw_rows_retained(self):
        snapshot = self.normalize()
        self.assertEqual(snapshot.price_date, date(2026, 11, 26))
        self.assertEqual(snapshot.shares_outstanding, 1_250_081_601)
        self.assertEqual(snapshot.closing_price_cny, 1469)
        self.assertAlmostEqual(snapshot.treasury_10y_rate, 0.015912)
        self.assertEqual(snapshot.capital_effective_date, date(2026, 6, 30))
        self.assertEqual(snapshot.capital_announcement_date, date(2026, 8, 15))
        self.assertEqual(snapshot.fetched_at, self.fetched)
        self.assertEqual(snapshot.source_rows["capital"]["总股本"], 125008.1601)

    def test_missing_source_batch_is_a_safe_domain_error(self):
        self.rows.pop("quotes")
        with self.assertRaises(CapabilityError) as error:
            self.normalize()
        self.assertEqual(error.exception.code, "invalid_response")

    def test_future_announcements_quotes_and_non_treasury_curves_are_excluded(self):
        self.rows["capital"].append(
            {
                "证券代码": "600519",
                "变动日期": "2026-11-25",
                "公告日期": "2026-11-27",
                "总股本": 1,
            }
        )
        self.rows["quotes"].append({"date": "2026-11-28", "close": 9999})
        self.rows["yields"].extend(
            [
                {
                    "曲线名称": "中债商业银行普通债收益率曲线(AAA)",
                    "日期": "2026-11-26",
                    "10年": 9,
                },
                {"曲线名称": "中债国债收益率曲线", "日期": "2026-11-27", "10年": 9},
            ]
        )
        self.assertEqual(self.normalize().shares_outstanding, 1_250_081_601)
        self.assertAlmostEqual(self.normalize().treasury_10y_rate, 0.015912)

    def test_ambiguous_latest_capital_and_wrong_identity_fail_closed(self):
        self.rows["capital"].append({**self.rows["capital"][0], "总股本": 1})
        with self.assertRaises(CapabilityError) as error:
            self.normalize()
        self.assertEqual(error.exception.code, "invalid_response")
        self.rows["capital"] = [{**self.rows["capital"][0], "证券代码": "000001"}]
        with self.assertRaises(CapabilityError) as error:
            self.normalize()
        self.assertEqual(error.exception.code, "data_unavailable")

    def test_undated_disclosures_are_excluded_without_inventing_publication_dates(self):
        self.rows["capital"].append(
            {
                "证券代码": "600519",
                "变动日期": "2001-06-30",
                "公告日期": None,
                "总股本": 17850,
            }
        )
        self.assertEqual(self.normalize().shares_outstanding, 1_250_081_601)
        self.rows["capital"] = self.rows["capital"][1:]
        with self.assertRaises(CapabilityError) as error:
            self.normalize()
        self.assertEqual(error.exception.code, "data_unavailable")

    def test_stale_invalid_and_inexact_amounts_are_not_fabricated(self):
        original = copy.deepcopy(self.rows)
        for key, field, value in (
            ("quotes", "close", float("nan")),
            ("quotes", "date", "2026-10-01"),
            ("capital", "总股本", 0),
            ("capital", "总股本", 0.00001),
            ("yields", "10年", None),
            ("yields", "日期", "2026-10-01"),
        ):
            self.rows = copy.deepcopy(original)
            self.rows[key][0][field] = value
            with self.assertRaises(CapabilityError):
                self.normalize()

    async def test_adapter_calls_only_three_selected_sources_without_adjustment(self):
        calls = []

        async def respond(request):
            calls.append(request)
            key = {
                "stock_zh_a_hist_tx": "quotes",
                "stock_share_change_cninfo": "capital",
                "bond_china_yield": "yields",
            }[request.url.path.rsplit("/", 1)[-1]]
            return httpx.Response(200, json=self.rows[key])

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            client = AktoolsFinancialClient(
                "https://private.example", token="private-key", client=http
            )
            batch = await client.market_data("600519", date(2026, 11, 27))
            await client.close()
            self.assertFalse(http.is_closed)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0].url.params["adjust"], "")
        self.assertEqual(calls[0].url.params["start_date"], "20261113")
        self.assertEqual(calls[1].url.params["symbol"], "600519")
        self.assertEqual(calls[2].url.params["end_date"], "20261127")
        self.assertEqual(
            normalize_china_market(
                "600519", batch, date(2026, 11, 27)
            ).shares_outstanding,
            1_250_081_601,
        )

    async def test_rate_limit_stops_without_fallback_or_raw_error_leak(self):
        calls = []

        async def respond(request):
            calls.append(request)
            return httpx.Response(429, json={"error": "private-provider-message"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            client = AktoolsFinancialClient("https://private.example", client=http)
            with self.assertRaises(CapabilityError) as error:
                await client.market_data("600519", date(2026, 11, 27))
        self.assertEqual(len(calls), 1)
        self.assertNotIn("private-provider-message", str(error.exception))
