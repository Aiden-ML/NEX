"""Prevent missing finance samples or calculations from appearing complete."""

import unittest

from agentic_rag.capabilities.financial_quality import financial_result_warnings


class FinancialQualityTests(unittest.TestCase):
    def test_empty_earnings_are_not_observed_zero_percent_beat_rate(self):
        data = {
            "earnings_data": {"surprises": [], "beat_rate": 0},
            "financial_context": {"revenue": 1},
        }
        self.assertIn(
            "no observed quarters",
            " ".join(financial_result_warnings("earnings_analysis", data)),
        )
        self.assertEqual(data["earnings_data"]["beat_rate"], 0)
        data["earnings_data"]["surprises"] = [{"eps_actual": 1, "eps_estimated": 2}]
        self.assertEqual(financial_result_warnings("earnings_analysis", data), ())

    def test_missing_calculation_and_empty_peers_are_incomplete(self):
        self.assertIn(
            "dcf_calc",
            " ".join(
                financial_result_warnings(
                    "valuation_analysis",
                    {"historical_data": {"revenue": 1}, "dcf_calc": None},
                )
            ),
        )
        data = {"target_data": {"revenue": 1}, "statistical_bench": {"peers": []}}
        self.assertIn(
            "no observed peer",
            " ".join(financial_result_warnings("peer_comparison", data)),
        )

    def test_negative_returns_are_valid_but_undefined_returns_are_incomplete(self):
        data = {
            "data_collection": {"revenue": 1},
            "lbo_calculation": {"irr": -0.1, "moic": 0.5},
        }
        self.assertEqual(financial_result_warnings("buyout_analysis", data), ())
        data["lbo_calculation"]["irr"] = None
        self.assertIn(
            "undefined", " ".join(financial_result_warnings("buyout_analysis", data))
        )

    def test_nested_native_warnings_survive_without_duplication(self):
        data = {
            "financial_analysis": {
                "dcf_result": {"warnings": ["source_missing"]},
                "lbo_result": {"warnings": ["source_missing"]},
            }
        }
        self.assertEqual(
            financial_result_warnings("investment_committee_memo", data),
            ("source_missing",),
        )


if __name__ == "__main__":
    unittest.main()
