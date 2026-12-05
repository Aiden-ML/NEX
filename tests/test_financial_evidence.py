"""Verify calculation citations preserve values and do not invent primary sources."""

import json
import unittest

from agentic_rag.capabilities.financial_evidence import build_financial_evidence


class FinancialEvidenceTests(unittest.TestCase):
    def test_citation_preserves_native_numbers_and_reports_source_attribution(self):
        data = {
            "historical_data": {
                "data_source": "yfinance",
                "ticker": "KO",
                "timestamp": "2026-11-27",
                "fiscal_period_end": "2025-12-31",
            },
            "dcf_calc": {
                "implied_price": 61.234567,
                "wacc": 0.08,
                "currency": "USD",
                "sensitivity_table": {"rows": list(range(100))},
            },
        }
        first = build_financial_evidence("valuation_analysis", "KO", data, "run-1")[0]
        second = build_financial_evidence("valuation_analysis", "KO", data, "run-1")[0]
        payload = json.loads(first.content)
        self.assertEqual(payload["selected_result_fields"]["implied_price"], 61.234567)
        self.assertNotIn("sensitivity_table", payload["selected_result_fields"])
        self.assertNotEqual(first.id, second.id)
        self.assertEqual(first.metadata["kind"], "computed_result")
        self.assertIsNone(first.source_url)
        self.assertEqual(
            first.metadata["reported_input_sources"][0]["fiscal_period_end"],
            "2025-12-31",
        )

    def test_missing_calculation_and_empty_earnings_cannot_be_cited_as_measurements(
        self,
    ):
        self.assertEqual(
            build_financial_evidence(
                "valuation_analysis", "KO", {"dcf_calc": None}, "run"
            ),
            (),
        )
        self.assertEqual(
            build_financial_evidence(
                "earnings_analysis",
                "KO",
                {"earnings_data": {"surprises": [], "beat_rate": 0}},
                "run",
            ),
            (),
        )

    def test_nested_ic_results_are_citable_without_converting_negative_returns(self):
        data = {
            "financial_analysis": {
                "dcf_result": {"implied_price": 30},
                "lbo_result": {"irr": -0.1, "moic": 0.5},
            }
        }
        evidence = build_financial_evidence(
            "investment_committee_memo", "KO", data, "run"
        )[0]
        self.assertEqual(
            json.loads(evidence.content)["selected_result_fields"]["lbo_result"]["irr"],
            -0.1,
        )


if __name__ == "__main__":
    unittest.main()
