"""Manage durable model evaluation tasks and their real execution receipts."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.api.evaluation import CaseExecutionRequest
from agentic_rag.contracts import Principal
from agentic_rag.runtime.evaluation_ci import EvaluationCi, EvaluationCiConflict
from agentic_rag.runtime.evaluation_tasks import EvaluationTasks
from agentic_rag.runtime.workspace_schedule import ScheduleRule


class TaskExecutionInput(CaseExecutionRequest):
    """A task pins a specific model connection and saved gate/prompt versions."""

    model_connection_id: str = Field(min_length=1, max_length=160)
    gate_preset_id: str | None = Field(default=None, max_length=160)


class EvaluationTaskInput(BaseModel):
    """Manual or scheduled evaluation with one immutable execution definition per attempt."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    dataset_id: str = Field(min_length=1, max_length=160)
    execution: TaskExecutionInput
    schedule: ScheduleRule | None = None
    enabled: StrictBool = True
    ci_enabled: StrictBool = False
    revision: int | None = Field(default=None, ge=1)


class EnabledInput(BaseModel):
    """Pause/resume future attempts without erasing history."""

    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class CiTriggerInput(BaseModel):
    """Caller-supplied build labels; never override a task's model, dataset or gate."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=1, strict=True)
    request_key: str = Field(
        min_length=16, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
    )
    external_run_id: str = Field(min_length=1, max_length=160, pattern=r"^[^\r\n]+$")
    source_ref: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=r"^[A-Za-z0-9._:/@+\-]+$"
    )


def create_evaluation_tasks_router(
    service: EvaluationTasks, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Expose tasks only through the evaluation administrator dependency."""
    router = APIRouter(prefix="/v1/evaluations/tasks", tags=["evaluation-tasks"])
    Caller = Annotated[Principal, Depends(principal_dependency)]
    ci = EvaluationCi(service)

    @router.get("")
    def tasks(principal: Caller):
        return service.list(principal)

    @router.post("", status_code=201)
    def create(payload: EvaluationTaskInput, principal: Caller):
        if payload.revision is not None:
            raise ValueError("New tasks do not have a revision")
        return service.save(
            principal, payload.model_dump(mode="json", exclude={"revision"})
        )

    @router.put("/{task_id}")
    def update(task_id: str, payload: EvaluationTaskInput, principal: Caller):
        if payload.revision is None:
            raise ValueError("Task updates require their current revision")
        return service.save(
            principal,
            payload.model_dump(mode="json", exclude={"revision"}),
            task_id,
            payload.revision,
        )

    @router.put("/{task_id}/enabled")
    def enable(task_id: str, payload: EnabledInput, principal: Caller):
        return service.availability(principal, task_id, payload.enabled)

    @router.post("/{task_id}/execute")
    async def execute(task_id: str, principal: Caller):
        return await service.execute(principal, task_id)

    @router.get("/{task_id}/attempts")
    def attempts(task_id: str, principal: Caller):
        return service.attempts(principal, task_id)

    @router.post("/{task_id}/ci-trigger", status_code=202)
    def trigger_ci(
        task_id: str,
        payload: CiTriggerInput,
        background: BackgroundTasks,
        response: Response,
        principal: Caller,
    ):
        """Accept one durable CI build, then execute through the existing model/lease runner."""
        try:
            receipt, claim = ci.claim(principal, task_id, payload.model_dump())
        except EvaluationCiConflict as error:
            raise HTTPException(409, str(error)) from error
        if claim:
            background.add_task(service.execute_claim, principal, task_id, *claim)
        else:
            response.status_code = 200
        return receipt

    @router.get("/{task_id}/ci-requests/{request_key}")
    def ci_receipt(
        task_id: str,
        request_key: Annotated[
            str,
            Path(
                min_length=16, max_length=128, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
            ),
        ],
        principal: Caller,
    ):
        """Return the existing attempt and explicit quality-gate decision without executing."""
        return ci.receipt(principal, task_id, request_key)

    return router
