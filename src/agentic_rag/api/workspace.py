"""Authenticated chat history, personal todos and scheduled Agent tasks."""

from collections.abc import Callable
from time import time
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from starlette.concurrency import run_in_threadpool

from agentic_rag.api.file_body import read_file_body
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.catalog_contracts import CatalogPage, CatalogQuery
from agentic_rag.data_platform.contracts import DocumentStatus
from agentic_rag.long_horizon.contracts import Reference
from agentic_rag.persistence.chat_files import ChatFile
from agentic_rag.persistence.workspace import WorkspaceRecord, WorkspaceRun
from agentic_rag.runtime.chat_references import (
    ATTACHMENT_BYTES,
    ChatReferences,
    ChatTurnInput,
)
from agentic_rag.runtime.workspace import WorkspaceService
from agentic_rag.runtime.workspace_schedule import ScheduleRule


class WorkspaceInput(BaseModel):
    """Reject unknown fields and resolve identity exclusively from authentication."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ChatInput(WorkspaceInput):
    """Display name of a persisted conversation."""

    title: str = Field(min_length=1, max_length=160)


class ChatBranchInput(WorkspaceInput):
    """The last owned reply to include; later replies are excluded from the new branch."""

    through_run_id: Reference


class TodoInput(WorkspaceInput):
    """A personal checklist item, independent of the shared task board."""

    title: str = Field(min_length=1, max_length=160)
    notes: str = Field(default="", max_length=3000)
    completed: StrictBool = False
    starts_at: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    ends_at: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    remind_at: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    color: Literal["indigo", "teal", "amber", "rose"] = "indigo"

    @model_validator(mode="after")
    def validate_calendar(self):
        """Calendar spans need ordered endpoints; reminders cannot follow their start."""
        if (self.starts_at is None) != (self.ends_at is None):
            raise ValueError("Calendar start and end must be supplied together")
        if self.starts_at is not None and self.ends_at <= self.starts_at:
            raise ValueError("Calendar end must be after start")
        if self.remind_at is not None and (
            self.starts_at is None or self.remind_at > self.starts_at
        ):
            raise ValueError("Reminder must be at or before the calendar start")
        return self


class AutomationInput(WorkspaceInput):
    """A named prompt and when to run it under the schedule owner's identity."""

    name: str = Field(min_length=1, max_length=160)
    prompt: str = Field(min_length=1, max_length=20000)
    schedule: ScheduleRule
    enabled: StrictBool = True

    def next_due(self) -> float | None:
        """Return the next UTC epoch, rejecting enabled schedules in the past."""

        if not self.enabled:
            return None
        due = self.schedule.next_due(time())
        if due is None:
            raise ValueError("the next execution time must be in the future")
        return due


PageOffset = Annotated[int, Query(ge=0)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def create_workspace_router(
    service: WorkspaceService,
    references: ChatReferences,
    principal_dependency: Callable[..., Principal],
) -> APIRouter:
    """Expose persisted workspace features using the platform's auth dependency."""

    router = APIRouter(prefix="/v1/workspace", tags=["workspace"])
    store = service.store
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("/reference-documents")
    def reference_documents(
        principal: Caller,
        query: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        source_id: Annotated[str | None, Query(min_length=1, max_length=256)] = None,
        after_key: Annotated[str | None, Query(min_length=1, max_length=500)] = None,
        limit: PageSize = 50,
    ) -> CatalogPage:
        """List published references in the caller's resource scope."""

        return references.data.catalog.documents(
            principal,
            CatalogQuery(
                status=DocumentStatus.PUBLISHED,
                source_id=source_id,
                query=query,
                after_key=after_key,
                limit=limit,
            ),
        )

    @router.get("/chats")
    def list_chats(
        principal: Caller, offset: PageOffset = 0, limit: PageSize = 50
    ) -> list[WorkspaceRecord]:
        return store.list_records(principal, "chat", offset=offset, limit=limit)

    @router.post("/chats", status_code=201)
    def create_chat(payload: ChatInput, principal: Caller) -> WorkspaceRecord:
        return store.create(principal, "chat", payload.model_dump())

    @router.get("/chats/{chat_id}")
    def get_chat(chat_id: Reference, principal: Caller) -> WorkspaceRecord:
        return store.get(principal, "chat", chat_id)

    @router.post("/chats/{chat_id}/branches", status_code=201)
    def branch_chat(
        chat_id: Reference, payload: ChatBranchInput, principal: Caller
    ) -> WorkspaceRecord:
        """Create an independent conversation snapshot, without running or billing a model."""
        return store.branch_chat(principal, chat_id, payload.through_run_id)

    @router.put("/chats/{chat_id}")
    def rename_chat(
        chat_id: Reference, payload: ChatInput, principal: Caller
    ) -> WorkspaceRecord:
        return store.update(principal, "chat", chat_id, payload.model_dump())

    @router.delete("/chats/{chat_id}", status_code=204)
    def delete_chat(chat_id: Reference, principal: Caller) -> None:
        store.delete(principal, "chat", chat_id)

    @router.get("/chats/{chat_id}/turns")
    def list_chat_turns(
        chat_id: Reference,
        principal: Caller,
        offset: PageOffset = 0,
        limit: PageSize = 50,
    ) -> list[WorkspaceRun]:
        return store.runs(principal, "chat", chat_id, offset=offset, limit=limit)

    @router.post("/chats/{chat_id}/turns", status_code=201)
    async def send_message(
        chat_id: Reference, payload: ChatTurnInput, principal: Caller
    ) -> WorkspaceRun:
        """Persist a message and return its final attempt status and actual Agent output."""

        await run_in_threadpool(store.get, principal, "chat", chat_id)
        evidence = await run_in_threadpool(
            references.resolve, principal, chat_id, payload
        )
        return await service.send(
            principal,
            chat_id,
            payload.message or "请根据所附资料作简要说明。",
            evidence=evidence,
            skill_ids=payload.skill_ids,
            model_connection_id=payload.model_connection_id,
            mcp_ids=payload.mcp_ids,
            subagent_ids=payload.subagent_ids,
            execution_permission=payload.execution_permission,
        )

    @router.post("/chats/{chat_id}/stop")
    def stop_message(chat_id: Reference, principal: Caller):
        """Stop only the caller's current reply; already completed tools are not rolled back."""
        return {"requested": store.request_cancel(principal, chat_id)}

    @router.get("/chats/{chat_id}/attachments")
    def list_attachments(chat_id: Reference, principal: Caller) -> list[ChatFile]:
        """Read attachment metadata from a private chat."""

        return references.files.list_files(principal, chat_id)

    @router.post("/chats/{chat_id}/attachments", status_code=201)
    async def upload_attachment(
        chat_id: Reference,
        principal: Caller,
        request: Request,
        name: Annotated[str, Query(min_length=1, max_length=250)],
    ) -> ChatFile:
        """Store a bounded, text-readable file under the caller's chat."""

        await run_in_threadpool(store.get, principal, "chat", chat_id)
        body = await read_file_body(request, ATTACHMENT_BYTES)
        mime = request.headers.get("content-type", "application/octet-stream")
        return await run_in_threadpool(
            references.upload, principal, chat_id, name, mime, body
        )

    @router.get("/chats/{chat_id}/attachments/{file_id}")
    def download_attachment(
        chat_id: Reference, file_id: Reference, principal: Caller
    ) -> Response:
        """Download the original with private caching and attachment handling."""

        file, content = references.files.read(
            principal, chat_id, file_id, original=True
        )
        assert isinstance(content, bytes)
        return Response(
            content,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file.name, safe='')}",
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/todos")
    def list_todos(
        principal: Caller, offset: PageOffset = 0, limit: PageSize = 50
    ) -> list[WorkspaceRecord]:
        return store.list_records(principal, "todo", offset=offset, limit=limit)

    @router.post("/todos", status_code=201)
    def create_todo(payload: TodoInput, principal: Caller) -> WorkspaceRecord:
        return store.create(
            principal,
            "todo",
            payload.model_dump(exclude_none=True),
            next_due=None if payload.completed else payload.remind_at,
        )

    @router.get("/todos/{todo_id}")
    def get_todo(todo_id: Reference, principal: Caller) -> WorkspaceRecord:
        """Open an exact notification target after current account ownership checks."""
        return store.get(principal, "todo", todo_id)

    @router.put("/todos/{todo_id}")
    def update_todo(
        todo_id: Reference, payload: TodoInput, principal: Caller
    ) -> WorkspaceRecord:
        return store.update(
            principal,
            "todo",
            todo_id,
            payload.model_dump(),
            next_due=None if payload.completed else payload.remind_at,
        )

    @router.delete("/todos/{todo_id}", status_code=204)
    def delete_todo(todo_id: Reference, principal: Caller) -> None:
        store.delete(principal, "todo", todo_id)

    @router.get("/automations")
    def list_automations(
        principal: Caller,
        offset: PageOffset = 0,
        limit: PageSize = 50,
    ) -> list[WorkspaceRecord]:
        return store.list_records(principal, "automation", offset=offset, limit=limit)

    @router.post("/automations", status_code=201)
    def create_automation(
        payload: AutomationInput, principal: Caller
    ) -> WorkspaceRecord:
        if payload.enabled:
            service.require_agent(principal)
        return store.create(
            principal,
            "automation",
            payload.model_dump(mode="json"),
            next_due=payload.next_due(),
        )

    @router.put("/automations/{automation_id}")
    def update_automation(
        automation_id: Reference,
        payload: AutomationInput,
        principal: Caller,
    ) -> WorkspaceRecord:
        if payload.enabled:
            service.require_agent(principal)
        return store.update(
            principal,
            "automation",
            automation_id,
            payload.model_dump(mode="json"),
            next_due=payload.next_due(),
        )

    @router.delete("/automations/{automation_id}", status_code=204)
    def delete_automation(automation_id: Reference, principal: Caller) -> None:
        store.delete(principal, "automation", automation_id)

    @router.get("/automations/{automation_id}/runs")
    def list_automation_runs(
        automation_id: Reference,
        principal: Caller,
        offset: PageOffset = 0,
        limit: PageSize = 50,
    ) -> list[WorkspaceRun]:
        return store.runs(
            principal, "automation", automation_id, offset=offset, limit=limit
        )

    return router
