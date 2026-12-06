"""Expose the existing Taskboard under NEX authentication and organization scope."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.api.file_body import read_file_body
from agentic_rag.contracts import Principal
from agentic_rag.runtime.taskboard import TaskboardGateway, TaskboardUnavailable
from agentic_rag.runtime.taskboard_jobs import (
    TaskboardExtractionConflict,
    TaskboardJobs,
)


class ImportProject(BaseModel):
    """Select one operator-approved project for administrator import into this tenant."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")


class ExtractTasks(BaseModel):
    """Extract issue tasks and optionally enqueue them; enqueue defaults to true."""

    model_config = ConfigDict(extra="forbid")
    enqueue: StrictBool = True


class QueuePolicy(BaseModel):
    """Set a project schedule with a 1-60 minute interval and optional immediate execution."""

    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    interval_minutes: int = Field(default=1, ge=1, le=60, strict=True)
    run_once: StrictBool = True


def create_taskboard_router(
    service: TaskboardGateway,
    principal_dependency: Callable[..., Principal],
    jobs: TaskboardJobs,
):
    """Publish a scoped adapter, never a transparent proxy to machine-local APIs."""
    router = APIRouter(prefix="/v1/workspace/taskboard", tags=["taskboard"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("/projects")
    async def projects(principal: Caller):
        payload = await service.json(principal, "GET", "/api/projects")
        allowed = service.projects(principal)
        return [
            {"id": item["id"], "name": item["name"]}
            for item in payload["projects"]
            if item["id"] in allowed
        ]

    @router.get("/projects/{project_id}/issues")
    async def issues(project_id: str, principal: Caller):
        service.require_project(principal, project_id)
        payload = await service.json(
            principal, "GET", "/api/tasks?projectId=" + project_id
        )
        return [
            {key: item[key] for key in ("id", "identifier", "title", "status")}
            for item in payload["tasks"]
        ]

    @router.get("/projects/{project_id}/runs")
    def runs(project_id: str, principal: Caller):
        return jobs.runs(principal, project_id)

    @router.get("/projects/{project_id}/policy")
    def policy(project_id: str, principal: Caller):
        return jobs.policy(principal, project_id)

    @router.put("/projects/{project_id}/policy")
    def save_policy(project_id: str, payload: QueuePolicy, principal: Caller):
        return jobs.save_policy(principal, project_id, **payload.model_dump())

    @router.post("/issues/{task_id}/extract")
    async def extract(task_id: str, payload: ExtractTasks, principal: Caller):
        try:
            return await jobs.extract(principal, task_id, enqueue=payload.enqueue)
        except TaskboardExtractionConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.post("/issues/{task_id}/execute")
    async def execute(task_id: str, principal: Caller):
        return await jobs.execute(principal, task_id)

    @router.post("/projects/import", status_code=201)
    async def import_project(payload: ImportProject, principal: Caller):
        try:
            return await service.import_project(principal, payload.project_id)
        except TaskboardUnavailable as error:
            raise HTTPException(502, str(error)) from None

    async def bridge(path: str, request: Request, principal: Caller):
        body = (
            await read_file_body(request, 26 * 1024 * 1024)
            if request.method not in {"GET", "HEAD"}
            else b""
        )
        try:
            status, headers, content = await service.bridge(
                principal,
                request.method,
                path,
                request.url.query,
                body,
                dict(request.headers),
            )
        except TaskboardUnavailable as error:
            raise HTTPException(502, str(error)) from None
        headers.update(
            {"cache-control": "private, no-store", "x-content-type-options": "nosniff"}
        )
        response = Response(
            content if request.method != "HEAD" else None,
            status_code=status,
            headers=headers,
        )
        if request.method == "HEAD":
            # The proxy can rewrite the GET representation, so omit its length.
            del response.headers["content-length"]
        return response

    # FastAPI otherwise assigns the same operation ID to every bridge method.
    for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
        router.add_api_route(
            "/bridge/{path:path}",
            bridge,
            methods=[method],
            operation_id=f"taskboard_bridge_{method.lower()}",
        )
    return router
