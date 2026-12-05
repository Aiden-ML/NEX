"""Deterministic baseline metrics for retrieval, generation and operations."""

import re
from collections import Counter
from collections.abc import Iterable
from decimal import Decimal

from agentic_rag.evaluation.contracts import (
    EvaluationCase,
    MetricResult,
    TraceRun,
    TraceStepKind,
)

_NUMBER = re.compile(
    r"(?<![A-Za-z0-9])[-+−]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?%?"
)
_CITATION = re.compile(r"\[证据:[^\]]+\]")


def score_trace(
    case: EvaluationCase, trace: TraceRun, *, k: int = 5
) -> tuple[MetricResult, ...]:
    """Score one trace with auditable deterministic baselines.

    LLM-judge implementations can be added behind the same metric contract.
    The baseline deliberately reports its method instead of presenting token
    overlap as a human-quality judgment.
    """

    retrieved = _ordered_unique(
        evidence_id
        for step in trace.steps
        if step.kind == TraceStepKind.RETRIEVAL
        for evidence_id in step.retrieved_evidence_ids
    )[:k]
    cited = _ordered_unique(
        evidence_id for step in trace.steps for evidence_id in step.cited_evidence_ids
    )
    expected = set(case.expected_evidence_ids)
    retrieved_set = set(retrieved)
    available_evidence = {
        evidence_id
        for step in trace.steps
        if step.kind in (TraceStepKind.RETRIEVAL, TraceStepKind.TOOL)
        for evidence_id in step.retrieved_evidence_ids
    }
    cited_set = set(cited)
    results = [
        _bounded_metric(
            "recall_at_k",
            _ratio(len(expected & retrieved_set), len(expected)),
            "deterministic_evidence_overlap",
            {"k": k, "retrieved": len(retrieved), "expected": len(expected)},
        ),
        _bounded_metric(
            "precision_at_k",
            _ratio(len(expected & retrieved_set), len(retrieved_set)),
            "deterministic_evidence_overlap",
            {"k": k},
        ),
        _bounded_metric(
            "context_relevance",
            _ratio(len(expected & retrieved_set), len(retrieved_set)),
            "deterministic_evidence_overlap_proxy",
            {"k": k},
        ),
        _bounded_metric(
            "citation_precision",
            _ratio(len(cited_set & available_evidence), len(cited_set)),
            "deterministic_citation_support",
            {},
        ),
        _bounded_metric(
            "citation_recall",
            _ratio(len(cited_set & expected), len(expected)),
            "deterministic_citation_support",
            {},
        ),
        _bounded_metric(
            "groundedness",
            _ratio(len(cited_set & available_evidence), len(cited_set)),
            "citation_support_proxy",
            {"note": "replace with claim-level judge when configured"},
        ),
        _bounded_metric(
            "answer_relevance",
            _token_overlap(case.prompt, trace.answer),
            "deterministic_token_overlap_proxy",
            {},
        ),
        _bounded_metric(
            "correctness",
            _text_with_numbers(case.expected_answer, trace.answer),
            "deterministic_signed_numbers_and_token_f1",
            {},
        ),
    ]
    if trace.latency_ms is not None:
        results.append(
            MetricResult("latency_ms", max(trace.latency_ms, 0), "observed_trace", {})
        )
    if trace.prompt_tokens is not None:
        results.append(
            MetricResult(
                "prompt_tokens", max(trace.prompt_tokens, 0), "observed_trace", {}
            )
        )
    if trace.completion_tokens is not None:
        results.append(
            MetricResult(
                "completion_tokens",
                max(trace.completion_tokens, 0),
                "observed_trace",
                {},
            )
        )
    if trace.cost_usd is not None:
        results.append(
            MetricResult("cost_usd", max(trace.cost_usd, 0), "observed_trace", {})
        )
    return tuple(results)


def _bounded_metric(
    name: str, value: float, method: str, metadata: dict
) -> MetricResult:
    return MetricResult(name, min(max(value, 0.0), 1.0), method, metadata)


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _ordered_unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _tokens(value: str) -> set[str]:
    return set(re.findall(r"[\u4e00-\u9fff]|[a-z0-9]+", value.lower()))


def _number_values(value: str) -> Counter[tuple[Decimal, bool]]:
    normalized = _CITATION.sub("", value).replace("−", "-").replace("％", "%")
    return Counter(
        (Decimal(number.removesuffix("%").replace(",", "")), number.endswith("%"))
        for number in _NUMBER.findall(normalized)
    )


def _text_with_numbers(reference: str, candidate: str) -> float:
    if _number_values(reference) - _number_values(candidate):
        return 0.0
    return _token_f1(reference, candidate)


def _token_overlap(left: str, right: str) -> float:
    return _ratio(len(_tokens(left) & _tokens(right)), len(_tokens(left)))


def _token_f1(reference: str, candidate: str) -> float:
    reference_tokens = _tokens(reference)
    candidate_tokens = _tokens(candidate)
    if not reference_tokens or not candidate_tokens:
        return 0.0
    common = len(reference_tokens & candidate_tokens)
    precision = common / len(candidate_tokens)
    recall = common / len(reference_tokens)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0
