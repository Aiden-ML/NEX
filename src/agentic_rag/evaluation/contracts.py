"""Versioned evaluation records and full-chain observation contracts."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from agentic_rag.data_platform.contracts import new_id

ExpectedStatus = Literal["success", "partial", "error", "timeout", "cancelled"]


def utc_now() -> datetime:
    """Return an aware UTC wall-clock timestamp for persisted evaluation observations."""

    return datetime.now(UTC)


class TraceStepKind(StrEnum):
    """Stable labels for agent, retrieval, tool, generation, guardrail and error observations."""

    AGENT = "agent"
    RETRIEVAL = "retrieval"
    TOOL = "tool"
    GENERATION = "generation"
    GUARDRAIL = "guardrail"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class EvaluationDataset:
    """Immutable dataset version used by one reproducible evaluation run."""

    id: str
    tenant_id: str
    name: str
    version: int
    description: str = ""
    created_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True, slots=True)
class EvaluationCase:
    """Question, reference answer and reference evidence for one case."""

    id: str
    dataset_id: str
    tenant_id: str
    prompt: str
    expected_answer: str = ""
    expected_evidence_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TraceStep:
    """One observable step from the Agent/RAG execution chain."""

    id: str
    kind: TraceStepKind
    name: str
    input: Any = None
    output: Any = None
    retrieved_evidence_ids: tuple[str, ...] = ()
    cited_evidence_ids: tuple[str, ...] = ()
    latency_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None
    status: str = "success"
    error: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TraceRun:
    """Complete input/output and ordered steps for one Agent execution."""

    id: str
    tenant_id: str
    case_id: str
    target_version: str
    prompt: str
    answer: str
    steps: tuple[TraceStep, ...] = ()
    status: str = "success"
    latency_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    owner_id: str | None = None


@dataclass(frozen=True, slots=True)
class MetricResult:
    """One score with an explicit method and supporting details."""

    name: str
    value: float
    method: str
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class QualityGate:
    """Threshold policy for a quality decision."""

    name: str
    minimums: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class EvaluationRun:
    """Scores and gate decision for a dataset/target combination."""

    id: str
    tenant_id: str
    dataset_id: str
    target_version: str
    trace_ids: tuple[str, ...]
    metrics: tuple[MetricResult, ...]
    gate: QualityGate | None = None
    passed: bool | None = None
    created_at: datetime = field(default_factory=utc_now)
    owner_id: str | None = None


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """One evaluated case with links to its prompt and execution details."""

    case_id: str
    trace_id: str
    status: str
    error: str | None
    metrics: tuple[MetricResult, ...]
    score_source: str = "current_scorer_reconstruction"


@dataclass(frozen=True, slots=True)
class HumanReview:
    """Human decision kept separate from automated judge scores."""

    id: str
    tenant_id: str
    trace_id: str
    reviewer_id: str
    label: str
    comment: str = ""
    created_at: datetime = field(default_factory=utc_now)


def new_dataset(tenant_id: str, name: str, version: int) -> EvaluationDataset:
    """Construct an unsaved dataset with a new ID and the supplied tenant, name and version."""

    return EvaluationDataset(
        id=new_id("evalset"), tenant_id=tenant_id, name=name, version=version
    )
