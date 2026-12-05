"""HTTP input models for core data and evaluation routes.

These schemas describe request shape only. Authentication, current resource
permissions and lifecycle checks remain in the route/service boundary. Keep
field defaults and constraints stable when reorganizing these models.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field

from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.evaluation.contracts import ExpectedStatus, TraceStepKind


class SourceRequest(BaseModel):
    """Create an owned source; enterprise scope also enrolls it for access requests."""

    name: str = Field(min_length=1, max_length=200)
    kind: SourceKind
    scope: Literal["personal", "enterprise"] = "personal"
    endpoint: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TextIngestRequest(BaseModel):
    """Text intake for an authorized source; the service returns a version and job ID."""

    source_id: str
    document_key: str = Field(min_length=1, max_length=500)
    name: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1)
    content_type: str = "text/plain"
    metadata: dict[str, Any] = Field(default_factory=dict)
    deduplicate: bool = False


class ProcessRequest(BaseModel):
    """Identify the reserved job for a document; stale or foreign jobs are rejected."""

    job_id: str


class DatasetRequest(BaseModel):
    """Create a named dataset with an explicit positive version number."""

    name: str = Field(min_length=1, max_length=200)
    version: int = Field(ge=1)
    description: str = ""


class CaseRequest(BaseModel):
    """Store a prompt, optional expected answer/evidence and expected execution status."""

    prompt: str = Field(min_length=1)
    expected_answer: str = ""
    expected_evidence_ids: tuple[str, ...] = ()
    metadata: dict[str, Any] = Field(default_factory=dict)
    expected_status: ExpectedStatus | None = None


class TraceStepRequest(BaseModel):
    """Record one tool/model step; missing usage and cost remain unknown, never zero."""

    kind: TraceStepKind
    name: str = Field(min_length=1, max_length=200)
    input: Any = None
    output: Any = None
    retrieved_evidence_ids: tuple[str, ...] = ()
    cited_evidence_ids: tuple[str, ...] = ()
    latency_ms: float | None = Field(default=None, ge=0)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)
    status: str = "success"
    error: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class TraceRequest(BaseModel):
    """Store a case execution; nonnegative timing and usage fields are optional."""

    case_id: str
    target_version: str = Field(min_length=1, max_length=200)
    prompt: str = Field(min_length=1)
    answer: str = ""
    steps: tuple[TraceStepRequest, ...] = ()
    status: str = "success"
    latency_ms: float | None = Field(default=None, ge=0)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0)
    error: str | None = None


class GateRequest(BaseModel):
    """Map metric names to minimum scores for an explicitly named quality gate."""

    name: str = Field(min_length=1, max_length=200)
    minimums: dict[str, float] = Field(default_factory=dict)


class EvaluationRunRequest(BaseModel):
    """Aggregate visible case traces; omitted trace IDs select recent visible runs."""

    dataset_id: str
    target_version: str = Field(min_length=1, max_length=200)
    gate: GateRequest | None = None
    trace_ids: tuple[str, ...] | None = None


class ReviewRequest(BaseModel):
    """Label a trace; any supplied reviewer must match the authenticated user."""

    reviewer_id: str | None = Field(default=None, min_length=1, max_length=200)
    label: str = Field(min_length=1, max_length=100)
    comment: str = ""
