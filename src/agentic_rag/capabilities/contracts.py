"""Provider-independent contracts for directly callable business capabilities."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from agentic_rag.contracts import Evidence, Principal, ToolTrace


class CapabilityInput(BaseModel):
    """Base for capability-specific inputs; identity is never a model argument."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    """Trusted request identity and correlation identifiers, supplied by the host."""

    principal: Principal
    run_id: str
    model_connection_id: str | None = None


@dataclass(frozen=True, slots=True)
class CapabilityOutput:
    """Business output; partial means evidence or analysis remains incomplete."""

    summary: str = ""
    evidence: tuple[Evidence, ...] = ()
    structured_data: Mapping[str, Any] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    status: Literal["success", "partial"] = "success"


@dataclass(frozen=True, slots=True)
class CapabilityExecution:
    """One completed call, including evidence and its execution observation."""

    run_id: str
    capability: str
    output: CapabilityOutput
    trace: ToolTrace


class CapabilityError(RuntimeError):
    """Safe public failure. Provider exception bodies must not be copied here."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.run_id: str | None = None
        self.trace: ToolTrace | None = None


CapabilityHandler = Callable[
    [CapabilityInput, ExecutionContext], Awaitable[CapabilityOutput]
]


@dataclass(frozen=True, slots=True)
class CapabilityRegistration:
    """Explicit registration of an input schema and its business implementation."""

    name: str
    description: str
    input_model: type[CapabilityInput]
    handler: CapabilityHandler
    # Opt in only when completed answers must cite returned source evidence.
    requires_evidence: bool = False
