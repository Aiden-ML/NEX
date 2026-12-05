"""Live evaluation and dashboard read endpoints."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from agentic_rag.contracts import Principal
from agentic_rag.evaluation.comparison import compare_runs
from agentic_rag.evaluation.contracts import (
    EvaluationCase,
    EvaluationResult,
    EvaluationRun,
    HumanReview,
    QualityGate,
    TraceRun,
)
from agentic_rag.evaluation.service import EvaluationService
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.evaluation_presets import EvaluationPresets
from agentic_rag.runtime.evaluation_runner import EvaluationRunner
from agentic_rag.runtime.models import ModelServices


class CaseExecutionRequest(BaseModel):
    """Label a real Agent execution with the target version under evaluation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    target_version: str = Field(min_length=1, max_length=200)
    prompt_preset_id: str | None = Field(default=None, max_length=160)
    model_connection_id: str | None = Field(default=None, max_length=160)


class DatasetExecutionRequest(CaseExecutionRequest):
    """Run every case of a small dataset and optionally apply a gate."""

    gate: QualityGate | None = None
    gate_preset_id: str | None = Field(default=None, max_length=160)


def create_evaluation_router(
    service: EvaluationService,
    runtime: BusinessRuntime,
    principal_dependency: Callable[..., Principal],
    *,
    models: ModelServices | None = None,
    presets: EvaluationPresets | None = None,
    datasets=None,
) -> APIRouter:
    """Expose persisted traces and scores using the platform's auth dependency."""

    router = APIRouter(prefix="/v1/evaluations", tags=["evaluation"])

    @router.get("/comparisons")
    def comparison(
        principal: Annotated[Principal, Depends(principal_dependency)],
        baseline_run_id: Annotated[str, Query(min_length=1, max_length=200)],
        candidate_run_id: Annotated[str, Query(min_length=1, max_length=200)],
    ):
        """Compare authorized stored results without executing or changing gates."""
        try:
            return compare_runs(service, principal, baseline_run_id, candidate_run_id)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error

    runner = EvaluationRunner(service, runtime, models, presets, datasets)

    @router.post("/datasets/{dataset_id}/execute", status_code=status.HTTP_201_CREATED)
    async def execute_dataset(
        dataset_id: str,
        payload: DatasetExecutionRequest,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ) -> EvaluationRun:
        """Execute a complete cohort of up to five cases through the same Agent."""

        return await runner.dataset(principal, dataset_id, payload)

    @router.get("/cases/{case_id}")
    def get_case(
        case_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ) -> EvaluationCase:
        """Read the stored prompt and reference data for a result's case ID."""

        return service.get_case(principal, case_id)

    @router.post("/cases/{case_id}/execute", status_code=status.HTTP_201_CREATED)
    async def execute_case(
        case_id: str,
        payload: CaseExecutionRequest,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ) -> TraceRun:
        """Run the stored question and return the persisted execution, including failures."""

        return await runner.case(principal, case_id, payload)

    @router.get("/runs/{run_id}", response_model=EvaluationRun)
    def get_run(
        run_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ) -> JSONResponse:
        """Read one evaluation run with scores, gate and trace IDs."""

        return JSONResponse(jsonable_encoder(service.get_run(principal, run_id)))

    @router.get("/runs/{run_id}/results")
    def list_results(
        run_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> list[EvaluationResult]:
        """Page through the cases in this run in the stored trace order."""

        return service.list_results(principal, run_id, offset=offset, limit=limit)

    @router.get("/traces/{trace_id}")
    def get_trace(
        trace_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ) -> TraceRun:
        """Read a trace with the ordered observations needed by a dashboard."""

        return service.get_trace(principal, trace_id)

    @router.get("/traces/{trace_id}/reviews")
    def list_reviews(
        trace_id: str,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ) -> list[HumanReview]:
        """List persisted reviews visible to a reader of the Trace."""

        return service.list_human_reviews(principal, trace_id)

    return router
