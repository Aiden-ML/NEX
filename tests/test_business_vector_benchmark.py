"""Prevent cached vectors from disguising changed models or corrupt local outputs."""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "business_vectors", ROOT / "scripts/benchmark_business_vectors.py"
)
BENCHMARK = importlib.util.module_from_spec(SPEC)
with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    SPEC.loader.exec_module(BENCHMARK)


class BusinessVectorBenchmarkTests(unittest.TestCase):
    def test_cached_vectors_keep_input_order_and_different_model_is_rejected(self):
        provider = Mock()
        provider.embed.return_value = [
            [1.0, *([0.0] * 1023)],
            [0.0, 1.0, *([0.0] * 1022)],
        ]
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(BENCHMARK, "HttpEmbeddingProvider", return_value=provider),
        ):
            root = Path(folder)
            cache = BENCHMARK.LocalEmbeddingCache(root, "actual-model-digest")
            original = cache.embed(["income", "revenue"])
            self.assertEqual(
                [original[1], original[0]], cache.embed(["revenue", "income"])
            )
            provider.embed.assert_called_once_with(["income", "revenue"])
            cache.close()
            with self.assertRaisesRegex(ValueError, "model changed"):
                BENCHMARK.LocalEmbeddingCache(root, "different-weights")

    def test_nonfinite_and_wrong_dimension_cache_cannot_be_reused(self):
        import hashlib

        key = hashlib.sha256(b"income").hexdigest()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(BENCHMARK, "HttpEmbeddingProvider"),
        ):
            root = Path(folder)
            for vector in ([float("nan"), *([0.0] * 1023)], [1.0, 0.0], [0.0] * 1024):
                (root / "bge-m3-vectors.json").write_text(
                    json.dumps({"model_digest": "weights", "vectors": {key: vector}})
                )
                cache = BENCHMARK.LocalEmbeddingCache(root, "weights")
                try:
                    with self.assertRaises(ValueError):
                        cache.embed(["income"])
                finally:
                    cache.close()


if __name__ == "__main__":
    unittest.main()
