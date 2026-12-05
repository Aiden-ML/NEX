"""Persistence boundary for evaluation datasets, traces and results."""

from typing import Protocol

from agentic_rag.evaluation.contracts import (
    EvaluationCase,
    EvaluationDataset,
    EvaluationRun,
    HumanReview,
    TraceRun,
)


class EvaluationStore(Protocol):
    """Persistence contract for tenant-scoped evaluation records."""

    def save_dataset(self, dataset: EvaluationDataset) -> None: ...

    def get_dataset(self, tenant_id: str, dataset_id: str) -> EvaluationDataset: ...

    def list_datasets(self, tenant_id: str) -> list[EvaluationDataset]: ...

    def save_case(self, case: EvaluationCase) -> None: ...

    def get_case(self, tenant_id: str, case_id: str) -> EvaluationCase: ...

    def list_cases(self, tenant_id: str, dataset_id: str) -> list[EvaluationCase]: ...

    def save_trace(self, trace: TraceRun) -> None: ...

    def get_trace(self, tenant_id: str, trace_id: str) -> TraceRun: ...

    def list_traces(
        self, tenant_id: str, case_id: str | None = None
    ) -> list[TraceRun]: ...

    def save_run(self, run: EvaluationRun) -> None: ...

    def get_run(self, tenant_id: str, run_id: str) -> EvaluationRun: ...

    def list_runs(
        self, tenant_id: str, dataset_id: str | None = None
    ) -> list[EvaluationRun]: ...

    def save_review(self, review: HumanReview) -> None: ...

    def list_reviews(self, tenant_id: str, trace_id: str) -> list[HumanReview]: ...


class InMemoryEvaluationStore:
    """Tenant-scoped local store for evaluation development and tests."""

    def __init__(self) -> None:
        self.datasets: dict[str, EvaluationDataset] = {}
        self.cases: dict[str, EvaluationCase] = {}
        self.traces: dict[str, TraceRun] = {}
        self.runs: dict[str, EvaluationRun] = {}
        self.reviews: dict[str, HumanReview] = {}
        self.result_snapshots = {}

    def save_dataset(self, dataset: EvaluationDataset) -> None:
        self.datasets[dataset.id] = dataset

    def get_dataset(self, tenant_id: str, dataset_id: str) -> EvaluationDataset:
        dataset = self.datasets[dataset_id]
        _require_tenant(tenant_id, dataset.tenant_id)
        return dataset

    def list_datasets(self, tenant_id: str) -> list[EvaluationDataset]:
        return sorted(
            (
                dataset
                for dataset in self.datasets.values()
                if dataset.tenant_id == tenant_id
            ),
            key=lambda dataset: dataset.created_at,
        )

    def save_case(self, case: EvaluationCase) -> None:
        self.cases[case.id] = case

    def get_case(self, tenant_id: str, case_id: str) -> EvaluationCase:
        case = self.cases[case_id]
        _require_tenant(tenant_id, case.tenant_id)
        return case

    def list_cases(self, tenant_id: str, dataset_id: str) -> list[EvaluationCase]:
        return [
            case
            for case in self.cases.values()
            if case.tenant_id == tenant_id and case.dataset_id == dataset_id
        ]

    def save_trace(self, trace: TraceRun) -> None:
        self.traces[trace.id] = trace

    def get_trace(self, tenant_id: str, trace_id: str) -> TraceRun:
        trace = self.traces[trace_id]
        _require_tenant(tenant_id, trace.tenant_id)
        return trace

    def list_traces(self, tenant_id: str, case_id: str | None = None) -> list[TraceRun]:
        return [
            trace
            for trace in self.traces.values()
            if trace.tenant_id == tenant_id
            and (case_id is None or trace.case_id == case_id)
        ]

    def save_run(self, run: EvaluationRun) -> None:
        self.runs[run.id] = run

    def save_scored_run(self, run, results):
        """Keep original per-case scores alongside the immutable run definition."""
        from agentic_rag.persistence.evaluation_results import result_signature

        if run.id in self.result_snapshots:
            raise ValueError("Scored evaluation runs are immutable")
        self.save_run(run)
        self.result_snapshots[run.id] = (result_signature(run), tuple(results))

    def get_run_results(self, run):
        """Legacy summaries are readable but cannot claim original case scores."""
        from agentic_rag.persistence.evaluation_results import result_signature

        snapshot = self.result_snapshots.get(run.id)
        if snapshot is None:
            return None
        if snapshot[0] != result_signature(run):
            raise ValueError("Evaluation summary no longer matches its score snapshot")
        return snapshot[1]

    def get_run(self, tenant_id: str, run_id: str) -> EvaluationRun:
        run = self.runs[run_id]
        _require_tenant(tenant_id, run.tenant_id)
        return run

    def list_runs(
        self, tenant_id: str, dataset_id: str | None = None
    ) -> list[EvaluationRun]:
        return sorted(
            (
                run
                for run in self.runs.values()
                if run.tenant_id == tenant_id
                and (dataset_id is None or run.dataset_id == dataset_id)
            ),
            key=lambda run: run.created_at,
        )

    def save_review(self, review: HumanReview) -> None:
        self.reviews[review.id] = review

    def list_reviews(self, tenant_id: str, trace_id: str) -> list[HumanReview]:
        return sorted(
            (
                review
                for review in self.reviews.values()
                if review.tenant_id == tenant_id and review.trace_id == trace_id
            ),
            key=lambda review: (review.created_at, review.id),
            reverse=True,
        )


def _require_tenant(request_tenant: str, resource_tenant: str) -> None:
    if request_tenant != resource_tenant:
        raise PermissionError("evaluation resource belongs to another tenant")
