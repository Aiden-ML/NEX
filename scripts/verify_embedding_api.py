"""Probe an API embedding connection without loading local model weights.

Read an ignored JSON config file with endpoint, model, dimension and api_key.
Send only the fixed, non-sensitive test texts below. Print metadata and checks,
never the key, vectors, request bodies or provider error payloads. This verifies
API availability and vector shape; it does not qualify live PipesHub retrieval.
"""

import argparse
import json
import math
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from agentic_rag.data_platform.qdrant import HttpEmbeddingProvider

SAMPLES = (
    "企业差旅报销需要附上发票。",
    "Business travel reimbursement requires an invoice.",
    "企业差旅报销需要附上发票。",
)


def check_embedding_vectors(
    vectors: list[list[float]], dimension: int
) -> dict[str, bool]:
    """Check finite, nonzero vectors and consistent results for repeated input."""

    shape_matches = len(vectors) == len(SAMPLES) and all(
        len(item) == dimension for item in vectors
    )
    finite = shape_matches and all(
        math.isfinite(value) for item in vectors for value in item
    )
    return {
        "batch_count_and_dimension": shape_matches,
        "finite_values": finite,
        "nonzero_vectors": finite
        and all(any(value != 0 for value in item) for item in vectors),
        "distinct_inputs_not_identical": finite
        and any(
            not math.isclose(left, right, rel_tol=1e-7, abs_tol=1e-8)
            for left, right in zip(vectors[0], vectors[1], strict=True)
        ),
        "repeated_input_consistent": finite
        and all(
            math.isclose(left, right, rel_tol=1e-5, abs_tol=1e-6)
            for left, right in zip(vectors[0], vectors[2], strict=True)
        ),
    }


def verify(config: dict[str, Any]) -> dict[str, Any]:
    """Use the existing embedding adapter and return a credential-free report."""

    endpoint, model, dimension, api_key = (
        config.get(name) for name in ("endpoint", "model", "dimension", "api_key")
    )
    if not all(
        isinstance(item, str) and item.strip() for item in (endpoint, model, api_key)
    ):
        raise ValueError("Embedding endpoint, model and API key are required")
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or any((parsed.username, parsed.password, parsed.query, parsed.fragment))
    ):
        raise ValueError("Invalid embedding endpoint")
    if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension < 1:
        raise ValueError("A positive embedding dimension is required")
    provider = HttpEmbeddingProvider(
        endpoint, model, dimension=dimension, api_key=api_key
    )
    try:
        vectors = provider.embed(SAMPLES)
    finally:
        provider.close()
    checks = check_embedding_vectors(vectors, dimension)
    return {
        "passed": all(checks.values()),
        "model": model,
        "dimension": len(vectors[0]) if vectors else None,
        "input_count": len(SAMPLES),
        "checks": checks,
        "scope": "embedding_api_only",
        "local_model_loaded": False,
    }


def main() -> None:
    """Exit nonzero for missing configuration, provider failure or invalid vectors."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        result = verify(json.loads(arguments.config.read_text(encoding="utf-8")))
    except Exception as exc:  # noqa: BLE001 - do not expose credential-bearing configuration or provider bodies
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}))
        raise SystemExit(1) from None
    print(json.dumps(result))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
