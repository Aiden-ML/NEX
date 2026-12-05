"""Evaluation orchestration and full-chain data ingestion."""

from dataclasses import replace
from typing import Any

from agentic_rag.contracts import Principal, ToolTrace
from agentic_rag.data_platform.contracts import new_id
from agentic_rag.evaluation.contracts import (
    EvaluationCase,
    EvaluationDataset,
    EvaluationResult,
    EvaluationRun,
    ExpectedStatus,
    HumanReview,
    MetricResult,
    QualityGate,
    TraceRun,
    TraceStep,
    TraceStepKind,
    new_dataset,
)
from agentic_rag.evaluation.metrics import score_trace
from agentic_rag.evaluation.rules import score_answer_rules
from agentic_rag.evaluation.store import EvaluationStore


class EvaluationService:
    """Own dataset versions, trace ingestion, scoring and quality gates."""

    def __init__(self, store: EvaluationStore) -> None:
        self._store = store

    def create_dataset(
        self, principal: Principal, *, name: str, version: int, description: str = ""
    ) -> EvaluationDataset:
        dataset = new_dataset(principal.tenant_id, name, version)
        dataset = replace(dataset, description=description)
        self._store.save_dataset(dataset)
        return dataset

    def list_datasets(self, principal: Principal) -> list[EvaluationDataset]:
        """List evaluation dataset versions visible to one tenant."""

        return self._store.list_datasets(principal.tenant_id)

    def list_cases(
        self, principal: Principal, *, dataset_id: str
    ) -> list[EvaluationCase]:
        """List cases after checking that the dataset belongs to the tenant."""

        self._store.get_dataset(principal.tenant_id, dataset_id)
        return self._store.list_cases(principal.tenant_id, dataset_id)

    def get_case(self, principal: Principal, case_id: str) -> EvaluationCase:
        """Return the case used to execute and score a tenant's evaluation."""

        return self._store.get_case(principal.tenant_id, case_id)

    def get_trace(self, principal: Principal, trace_id: str) -> TraceRun:
        """Read an imported tenant trace or the caller's own Agent trace."""

        trace = self._store.get_trace(principal.tenant_id, trace_id)
        _require_owner(principal, trace.owner_id)
        return trace

    def get_run(self, principal: Principal, run_id: str) -> EvaluationRun:
        """Read a run and its exact set of scored trace IDs."""

        run = self._store.get_run(principal.tenant_id, run_id)
        _require_owner(principal, run.owner_id)
        return run

    def list_results(
        self, principal: Principal, run_id: str, *, offset: int, limit: int
    ) -> list[EvaluationResult]:
        """Return original scores; legacy summaries reconstruct under the current scorer."""

        run = self.get_run(principal, run_id)
        snapshot = self.result_snapshot(principal, run_id)
        if snapshot is not None:
            return list(snapshot[offset : offset + limit])
        results = []
        for trace_id in run.trace_ids[offset : offset + limit]:
            trace = self.get_trace(principal, trace_id)
            case = self.get_case(principal, trace.case_id)
            results.append(
                EvaluationResult(
                    case.id,
                    trace.id,
                    trace.status,
                    trace.error,
                    _score_case(case, trace),
                )
            )
        return results

    def result_snapshot(self, principal: Principal, run_id: str):
        """Read original score provenance after owner checks; old store extensions remain optional."""
        run = self.get_run(principal, run_id)
        reader = getattr(type(self._store), "get_run_results", None)
        return reader(self._store, run) if reader else None

    def list_runs(
        self, principal: Principal, *, dataset_id: str | None = None
    ) -> list[EvaluationRun]:
        """List evaluation runs with an optional dataset filter."""

        if dataset_id is not None:
            self._store.get_dataset(principal.tenant_id, dataset_id)
        return [
            run
            for run in self._store.list_runs(principal.tenant_id, dataset_id)
            if run.owner_id in (None, principal.user_id)
        ]

    def add_case(
        self,
        principal: Principal,
        *,
        dataset_id: str,
        prompt: str,
        expected_answer: str = "",
        expected_evidence_ids: tuple[str, ...] = (),
        metadata: dict[str, Any] | None = None,
        expected_status: ExpectedStatus | None = None,
    ) -> EvaluationCase:
        self._store.get_dataset(principal.tenant_id, dataset_id)
        if not prompt.strip():
            raise ValueError("evaluation prompt must not be empty")
        case_metadata = dict(metadata or {})
        if expected_status is not None:
            case_metadata["expected_status"] = expected_status
        case = EvaluationCase(
            id=new_id("evalcase"),
            dataset_id=dataset_id,
            tenant_id=principal.tenant_id,
            prompt=prompt,
            expected_answer=expected_answer,
            expected_evidence_ids=tuple(dict.fromkeys(expected_evidence_ids)),
            metadata=case_metadata,
        )
        self._store.save_case(case)
        return case

    def update_case(
        self,
        principal: Principal,
        case_id: str,
        *,
        dataset_id: str,
        prompt: str,
        expected_answer: str,
        expected_evidence_ids: tuple[str, ...],
    ) -> EvaluationCase:
        """Replace a case after the caller's version manager has locked and validated its draft."""
        case = self.get_case(principal, case_id)
        if case.dataset_id != dataset_id:
            raise PermissionError("Case belongs to a different dataset")
        if not prompt.strip():
            raise ValueError("Evaluation prompt must not be empty")
        updated = replace(
            case,
            prompt=prompt,
            expected_answer=expected_answer,
            expected_evidence_ids=tuple(dict.fromkeys(expected_evidence_ids)),
        )
        self._store.save_case(updated)
        return updated

    def record_trace(self, principal: Principal, trace: TraceRun) -> TraceRun:
        """Persist one complete Agent/RAG trace after tenant and case checks."""

        case = self._store.get_case(principal.tenant_id, trace.case_id)
        if trace.tenant_id != principal.tenant_id or not trace.prompt.strip():
            raise PermissionError("trace identity or prompt is invalid")
        if trace.prompt != case.prompt:
            raise ValueError("trace prompt does not match the evaluation case")
        _require_owner(principal, trace.owner_id)
        self._store.save_trace(trace)
        return trace

    def evaluate_dataset(
        self,
        principal: Principal,
        *,
        dataset_id: str,
        target_version: str,
        gate: QualityGate | None = None,
        trace_ids: tuple[str, ...] | None = None,
        evaluators: tuple[dict, ...] = (),
    ) -> EvaluationRun:
        """Score an exact cohort, or the latest visible attempt per case."""

        dataset = self._store.get_dataset(principal.tenant_id, dataset_id)
        cases = {
            case.id: case
            for case in self._store.list_cases(principal.tenant_id, dataset.id)
        }
        if trace_ids is None:
            read_scoring_traces = getattr(
                type(self._store), "list_scoring_traces", None
            )
            candidates = (
                read_scoring_traces(
                    self._store,
                    principal.tenant_id,
                    dataset.id,
                    target_version,
                    principal.user_id,
                )
                if read_scoring_traces
                else self._store.list_traces(principal.tenant_id)
            )
            latest: dict[str, TraceRun] = {}
            for trace in candidates:
                if (
                    trace.case_id in cases
                    and trace.target_version == target_version
                    and trace.owner_id in (None, principal.user_id)
                    and (
                        trace.case_id not in latest
                        or trace.created_at >= latest[trace.case_id].created_at
                    )
                ):
                    latest[trace.case_id] = trace
            traces = list(latest.values())
        else:
            traces = [self.get_trace(principal, trace_id) for trace_id in trace_ids]
            if any(
                trace.case_id not in cases or trace.target_version != target_version
                for trace in traces
            ):
                raise ValueError(
                    "trace does not match the evaluation dataset and target"
                )
            if len({trace.case_id for trace in traces}) != len(traces):
                raise ValueError("an evaluation run can use only one trace per case")
        if not traces:
            raise ValueError("no recorded traces for evaluation target")
        scores = [
            (
                *_score_case(cases[trace.case_id], trace),
                *score_answer_rules(trace, evaluators),
            )
            for trace in traces
        ]
        successful = sum(trace.status == "success" for trace in traces)
        matched = sum(
            trace.status == _expected_status(cases[trace.case_id]) for trace in traces
        )
        metrics = (
            MetricResult(
                "case_coverage",
                len(traces) / len(cases),
                "recorded_cases",
                {
                    "case_count": len(cases),
                    "covered_case_count": len(traces),
                    "successful_case_count": successful,
                    "expected_status_match_count": matched,
                },
            ),
            *_average_metrics(scores),
        )
        passed = (
            None
            if gate is None
            else matched == len(cases) and _passes_gate(metrics, gate)
        )
        run = EvaluationRun(
            id=new_id("evalrun"),
            tenant_id=principal.tenant_id,
            dataset_id=dataset.id,
            target_version=target_version,
            trace_ids=tuple(trace.id for trace in traces),
            metrics=metrics,
            gate=gate,
            passed=passed,
            owner_id=principal.user_id
            if any(trace.owner_id for trace in traces)
            else None,
        )
        results = tuple(
            EvaluationResult(
                trace.case_id,
                trace.id,
                trace.status,
                trace.error,
                score,
                "stored_snapshot",
            )
            for trace, score in zip(traces, scores, strict=True)
        )
        writer = getattr(type(self._store), "save_scored_run", None)
        if writer:
            writer(self._store, run, results)
        else:
            self._store.save_run(run)
        return run

    def submit_human_review(
        self,
        principal: Principal,
        *,
        trace_id: str,
        reviewer_id: str,
        label: str,
        comment: str = "",
    ) -> HumanReview:
        self.get_trace(principal, trace_id)
        review = HumanReview(
            id=new_id("review"),
            tenant_id=principal.tenant_id,
            trace_id=trace_id,
            reviewer_id=reviewer_id,
            label=label,
            comment=comment,
        )
        self._store.save_review(review)
        return review

    def list_human_reviews(
        self, principal: Principal, trace_id: str
    ) -> list[HumanReview]:
        """Read reviews newest first after checking tenant and Trace ownership."""

        self.get_trace(principal, trace_id)
        return self._store.list_reviews(principal.tenant_id, trace_id)


def _average_metrics(
    scores: list[tuple[MetricResult, ...]],
) -> tuple[MetricResult, ...]:
    grouped: dict[str, list[MetricResult]] = {}
    for score_set in scores:
        for score in score_set:
            grouped.setdefault(score.name, []).append(score)
    return tuple(
        MetricResult(
            name=name,
            value=sum(item.value for item in values) / len(values),
            method=values[0].method,
            metadata={
                "sample_count": len(values),
                **(
                    {"evaluator": values[0].metadata["evaluator"]}
                    if "evaluator" in values[0].metadata
                    else {}
                ),
            },
        )
        for name, values in sorted(grouped.items())
    )


def _passes_gate(metrics: tuple[MetricResult, ...], gate: QualityGate) -> bool:
    values = {metric.name: metric.value for metric in metrics}
    return all(
        name in values and values[name] >= minimum
        for name, minimum in gate.minimums.items()
    )


def _require_owner(principal: Principal, owner_id: str | None) -> None:
    if owner_id is not None and owner_id != principal.user_id:
        raise PermissionError("evaluation record is private to the executing user")


def _score_case(case: EvaluationCase, trace: TraceRun) -> tuple[MetricResult, ...]:
    scores = score_trace(case, trace)
    if trace.status not in ("success", "partial"):
        scores = tuple(score for score in scores if score.method == "observed_trace")
    if "expected_status" in case.metadata:
        expected = _expected_status(case)
        return (
            *scores,
            MetricResult(
                "expected_status_match",
                float(trace.status == expected),
                "exact_status",
                {"expected": expected, "observed": trace.status},
            ),
        )
    return scores


def _expected_status(case: EvaluationCase) -> str:
    status = case.metadata.get("expected_status")
    if status in ("success", "partial", "error", "timeout", "cancelled"):
        return status
    return "success"


class TraceCollector:
    """Collect Agent, retrieval, tool, generation and operation observations."""

    def __init__(
        self, *, tenant_id: str, case_id: str, target_version: str, prompt: str
    ) -> None:
        self._tenant_id = tenant_id
        self._case_id = case_id
        self._target_version = target_version
        self._prompt = prompt
        self._steps: list[TraceStep] = []

    def add_step(self, step: TraceStep) -> None:
        self._steps.append(step)

    def add_tool_trace(self, trace: ToolTrace) -> None:
        self.add_step(
            TraceStep(
                id=new_id("step"),
                kind=TraceStepKind.RETRIEVAL
                if trace.tool_name == "rag_search"
                else TraceStepKind.TOOL,
                name=trace.tool_name,
                input=dict(trace.input),
                retrieved_evidence_ids=trace.evidence_ids,
                latency_ms=trace.latency_ms,
                prompt_tokens=trace.prompt_tokens,
                completion_tokens=trace.completion_tokens,
                cost_usd=trace.cost_usd,
                status=trace.status,
                error=trace.error,
                metadata=dict(trace.metadata),
            )
        )

    def add_generation_step(
        self,
        *,
        input: Any,
        output: Any,
        cited_evidence_ids: tuple[str, ...] = (),
        latency_ms: float | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        cost_usd: float | None = None,
        status: str = "success",
        error: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Add the model-generation observation that closes the RAG trace."""

        self.add_step(
            TraceStep(
                id=new_id("step"),
                kind=TraceStepKind.GENERATION,
                name="model_generation",
                input=input,
                output=output,
                cited_evidence_ids=cited_evidence_ids,
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                status=status,
                error=error,
                metadata=metadata or {},
            )
        )

    def finish(
        self,
        *,
        answer: str,
        latency_ms: float | None = None,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        cost_usd: float | None = None,
        status: str = "success",
        error: str | None = None,
        owner_id: str | None = None,
    ) -> TraceRun:
        return TraceRun(
            id=new_id("trace"),
            tenant_id=self._tenant_id,
            case_id=self._case_id,
            target_version=self._target_version,
            prompt=self._prompt,
            answer=answer,
            steps=tuple(self._steps),
            status=status,
            latency_ms=latency_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            error=error,
            owner_id=owner_id,
        )
