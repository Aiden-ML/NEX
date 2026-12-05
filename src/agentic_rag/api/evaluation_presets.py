"""Administrator management of real prompt versions and applied gate definitions."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from agentic_rag.contracts import Principal
from agentic_rag.evaluation.rules import CUSTOM_METRIC, AnswerRule
from agentic_rag.runtime.evaluation_presets import QUALITY_METRICS, EvaluationPresets


class PromptInput(BaseModel):
    """Append an evaluation-only instruction version; it does not alter general chat."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1, le=1000000, strict=True)
    instruction: str = Field(min_length=1, max_length=8000)


class GateInput(BaseModel):
    """Minimums for implemented quality scores; proxy metrics remain explicitly labeled."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1, le=1000000, strict=True)
    minimums: dict[str, Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]] = (
        Field(min_length=1, max_length=29)
    )

    @field_validator("minimums")
    @classmethod
    def supported_metrics(cls, value):
        if any(
            metric not in QUALITY_METRICS and not CUSTOM_METRIC.fullmatch(metric)
            for metric in value
        ):
            raise ValueError("Gate references an unsupported quality metric")
        if sum(metric.startswith("custom:") for metric in value) > 20:
            raise ValueError("A gate supports at most twenty custom rules")
        return value


class EvaluatorInput(BaseModel):
    """Create an immutable, bounded literal/JSON answer-check version."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1, le=1000000, strict=True)
    rule: AnswerRule


class AvailabilityInput(BaseModel):
    """Only enable/disable mutable availability; definition changes require a new version."""

    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


def create_evaluation_presets_router(
    store: EvaluationPresets, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Require the same administrator scope as evaluation execution."""
    router = APIRouter(prefix="/v1/evaluations/presets", tags=["evaluation-presets"])
    Caller = Annotated[Principal, Depends(principal_dependency)]
    Kind = Literal["prompt", "gate", "evaluator"]

    @router.get("/metrics")
    def metrics(principal: Caller):
        return {
            "quality_metrics": QUALITY_METRICS,
            "method": "deterministic scoring; relevance and groundedness are proxies, not an LLM judge",
        }

    @router.get("/{kind}")
    def presets(kind: Kind, principal: Caller):
        return store.list(principal, kind)

    @router.post("/prompt", status_code=201)
    def create_prompt(payload: PromptInput, principal: Caller):
        return store.create(
            principal,
            "prompt",
            payload.name,
            payload.version,
            {"instruction": payload.instruction},
        )

    @router.post("/gate", status_code=201)
    def create_gate(payload: GateInput, principal: Caller):
        return store.create_gate(
            principal, payload.name, payload.version, payload.minimums
        )

    @router.post("/evaluator", status_code=201)
    def create_evaluator(payload: EvaluatorInput, principal: Caller):
        return store.create(
            principal,
            "evaluator",
            payload.name,
            payload.version,
            payload.rule.model_dump(),
        )

    @router.put("/{kind}/{preset_id}")
    def availability(
        kind: Kind, preset_id: str, payload: AvailabilityInput, principal: Caller
    ):
        return store.enable(principal, kind, preset_id, payload.enabled)

    return router
