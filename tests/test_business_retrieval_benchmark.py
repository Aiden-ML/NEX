"""Catch optimistic scoring, source confusion and input snapshot drift."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from agentic_rag.contracts import Evidence

MODULE_PATH = (
    Path(__file__).resolve().parents[1] / "scripts/benchmark_business_retrieval.py"
)
SPEC = importlib.util.spec_from_file_location(
    "business_retrieval_benchmark", MODULE_PATH
)
BENCHMARK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BENCHMARK)


class BusinessRetrievalBenchmarkTests(unittest.TestCase):
    def test_same_number_wrong_source_or_missing_label_does_not_count(self):
        case = {
            "access": "owner",
            "evidence": [
                {"source_id": "income", "anchor": "Net income | 101,832 | 88,136"}
            ],
        }
        wrong = Evidence(
            "a",
            "Income",
            "Total revenue | 101,832 | 88,136",
            metadata={"document_version_id": "v1"},
        )
        foreign = Evidence(
            "b",
            "Income",
            "Net income | 101,832 | 88,136",
            metadata={"document_version_id": "v2"},
        )
        score = BENCHMARK.score_evidence(
            case, [wrong, foreign], {"v1": "income", "v2": "another"}
        )
        self.assertEqual(0, score["reference_span_recall_at_10"])
        correct = Evidence(
            "c",
            "Income",
            "Net income | 101,832 |\n 88,136",
            metadata={"document_version_id": "v1"},
        )
        score = BENCHMARK.score_evidence(case, [wrong, correct], {"v1": "income"})
        self.assertEqual(1, score["reference_span_recall_at_10"])
        self.assertEqual(0.5, score["reciprocal_first_reference_rank"])

    def test_no_answer_is_not_scored_as_quality_and_denied_return_is_a_leak(self):
        item = Evidence("a", "Nearby statement", "Some related passage")
        owner = BENCHMARK.score_evidence(
            {"access": "owner", "evidence": []}, [item], {}
        )
        self.assertIsNone(owner["reference_span_recall_at_10"])
        self.assertIsNone(owner["all_reference_spans_at_10"])
        denied = BENCHMARK.score_evidence(
            {"access": "denied", "evidence": []}, [item], {}
        )
        self.assertTrue(denied["acl_leak"])

    def test_tampered_download_fails_before_running(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs, cache = root / "inputs", root / "cache"
            inputs.mkdir()
            cache.mkdir()
            (inputs / "sources-v1.json").write_text(
                json.dumps(
                    {
                        "sources": [
                            {
                                "id": "one",
                                "filename": "one.pdf",
                                "url": "https://example.invalid/one.pdf",
                            }
                        ]
                    }
                )
            )
            (inputs / "cases-v1.jsonl").write_text(
                json.dumps(
                    {
                        "id": "one",
                        "access": "denied",
                        "answerable": False,
                        "evidence": [],
                    }
                )
            )
            (cache / "one.pdf").write_bytes(b"first original")
            BENCHMARK.load_inputs(inputs, cache)
            (cache / "one.pdf").write_bytes(b"different original")
            with self.assertRaisesRegex(ValueError, "snapshot changed"):
                BENCHMARK.load_inputs(inputs, cache)


if __name__ == "__main__":
    unittest.main()
