"""Stable contracts shared by retrieval adapters, tools and the Agent layer."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Principal:
    """Caller identity forwarded to permission-aware data services."""

    tenant_id: str
    user_id: str
    token: str | None = field(default=None, repr=False)
    is_system: bool = field(default=False, repr=False)


@dataclass(frozen=True, slots=True)
class RetrievalRequest:
    """Validated semantic-search request sent to a retrieval adapter."""

    query: str
    limit: int = 5
    filters: Mapping[str, Any] = field(default_factory=dict)
    rewrite_query: bool = False

    def __post_init__(self) -> None:
        if not self.query.strip():
            raise ValueError("query must not be empty")
        if not 1 <= self.limit <= 100:
            raise ValueError("limit must be between 1 and 100")


@dataclass(frozen=True, slots=True)
class Evidence:
    """A citable passage or a computed snapshot identified by metadata kind."""

    id: str
    title: str
    content: str
    source_url: str | None = None
    score: float | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    """Normalized retrieval result independent of the upstream provider."""

    query: str
    evidence: tuple[Evidence, ...]
    status: str = "success"
    message: str | None = None


@dataclass(frozen=True, slots=True)
class ToolTrace:
    """Small, serializable record of one tool invocation."""

    tool_name: str
    input: Mapping[str, Any]
    status: str
    evidence_ids: tuple[str, ...] = ()
    error: str | None = None
    latency_ms: float | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AgentResponse:
    """Agent output plus evidence and tool activity for later evaluation."""

    answer: str
    evidence: tuple[Evidence, ...] = ()
    trace: tuple[ToolTrace, ...] = ()
    stop_reason: str = "model_complete"
