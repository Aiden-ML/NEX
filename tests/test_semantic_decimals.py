"""Protect financial aggregates against implicit Decimal context rounding."""

import unittest

from agentic_rag.runtime.semantic_models import _metric_value


class SemanticDecimalTests(unittest.TestCase):
    def test_large_amount_and_small_fraction_are_both_retained(self):
        metric = {"operation": "sum", "column": "amount"}
        self.assertEqual(
            "9000000000000000000000000000.01",
            _metric_value(
                metric, [{"amount": "9000000000000000000000000000"}, {"amount": "0.01"}]
            ),
        )
        self.assertEqual(
            "0.3", _metric_value(metric, [{"amount": "0.1"}, {"amount": "0.2"}])
        )

    def test_nonfinite_invalid_and_excessive_values_do_not_become_totals(self):
        for value in ("NaN", "Infinity", "not a number", "1e100000", "9" * 101):
            with self.assertRaises(ValueError):
                _metric_value(
                    {"operation": "sum", "column": "amount"}, [{"amount": value}]
                )

    def test_empty_numeric_group_is_null_but_row_count_is_zero(self):
        self.assertIsNone(_metric_value({"operation": "sum", "column": "amount"}, []))
        self.assertEqual("0", _metric_value({"operation": "count"}, []))
