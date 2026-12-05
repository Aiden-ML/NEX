"""Check the live probe cannot accept missing, nonfinite or empty vectors."""

import importlib.util
import unittest
from pathlib import Path

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "scripts" / "verify_embedding_api.py"
)
SPEC = importlib.util.spec_from_file_location("verify_embedding_api", SCRIPT_PATH)
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)


class EmbeddingProbeTests(unittest.TestCase):
    def test_repeated_input_and_vector_shape_are_checked(self):
        self.assertTrue(
            all(PROBE.check_embedding_vectors([[1, 2], [2, 3], [1, 2]], 2).values())
        )
        for vectors in (
            [],
            [[1, 2]],
            [[0, 0], [0, 0], [0, 0]],
            [[1, 1], [1, 1], [1, 1]],
            [[1, 2], [2, 3], [9, 8]],
            [[float("nan"), 1]] * 3,
        ):
            self.assertFalse(all(PROBE.check_embedding_vectors(vectors, 2).values()))

    def test_unconfigured_or_credential_bearing_endpoint_is_rejected_before_network(
        self,
    ):
        for config in (
            {
                "endpoint": "https://example.com/v1",
                "model": "model",
                "dimension": 1024,
                "api_key": "",
            },
            {
                "endpoint": "https://example.com/v1?key=private",
                "model": "model",
                "dimension": 1024,
                "api_key": "key",
            },
        ):
            with self.assertRaises(ValueError):
                PROBE.verify(config)


if __name__ == "__main__":
    unittest.main()
