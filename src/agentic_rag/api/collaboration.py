"""Authenticated organization messaging and consent HTTP endpoints."""

from collections.abc import Callable
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from agentic_rag.api.file_body import read_file_body
from agentic_rag.contracts import Principal
from agentic_rag.runtime.collaboration import FILE_BYTES, Collaboration


class Input(BaseModel):
    """Reject caller-supplied identity and unknown mutation fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ChannelInput(Input):
    """Same-organization recipients; private chats start pending."""

    kind: Literal["direct", "group"]
    name: str = Field(default="", max_length=120)
    members: list[str] = Field(min_length=1, max_length=49)


class DecisionInput(Input):
    """Recipient's explicit consent or refusal."""

    accepted: StrictBool


class MessageInput(Input):
    """Bounded text and references; nonce makes retries idempotent."""

    content: str = Field(default="", max_length=10000)
    mentions: list[str] = Field(default_factory=list, max_length=50)
    files: list[str] = Field(default_factory=list, max_length=4)
    nonce: str = Field(min_length=1, max_length=100)


class ShareInput(Input):
    """Share selected readable contents as a channel-only viewable copy."""

    kind: Literal["personal", "knowledge", "personal_folder", "knowledge_base"]
    resource_id: str = Field(min_length=1, max_length=160)


def create_collaboration_router(
    service: Collaboration, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Resolve actors from authentication and recheck membership on every endpoint."""
    router = APIRouter(prefix="/v1/workspace/collaboration", tags=["collaboration"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("/members")
    def directory(principal: Caller):
        return service.directory(principal)

    @router.get("/channels")
    def channels(principal: Caller):
        return service.channels(principal)

    @router.post("/channels", status_code=201)
    def create(payload: ChannelInput, principal: Caller):
        return service.create(principal, payload.kind, payload.name, payload.members)

    @router.post("/channels/{channel_id}/decision")
    def decide(channel_id: str, payload: DecisionInput, principal: Caller):
        return service.decide(principal, channel_id, payload.accepted)

    @router.get("/channels/{channel_id}/messages")
    def messages(
        channel_id: str,
        principal: Caller,
        before: Annotated[float | None, Query(gt=0)] = None,
        before_id: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    ):
        return service.messages(principal, channel_id, before, before_id=before_id)

    @router.post("/channels/{channel_id}/messages", status_code=201)
    def send(channel_id: str, payload: MessageInput, principal: Caller):
        return service.send(
            principal,
            channel_id,
            payload.content,
            payload.mentions,
            payload.files,
            payload.nonce,
        )

    @router.post("/channels/{channel_id}/files", status_code=201)
    async def upload(
        channel_id: str,
        request: Request,
        principal: Caller,
        name: Annotated[str, Query(min_length=1, max_length=255)],
    ):
        await run_in_threadpool(service.require_active_channel, principal, channel_id)
        body = await read_file_body(request, FILE_BYTES)
        content_type = request.headers.get("content-type", "application/octet-stream")
        if len(content_type) > 200 or any(ord(char) < 32 for char in content_type):
            raise ValueError("Invalid attachment content type")
        return await run_in_threadpool(
            service.upload, principal, channel_id, name, content_type, body
        )

    @router.post("/channels/{channel_id}/shares", status_code=201)
    def share(channel_id: str, payload: ShareInput, principal: Caller):
        return service.share(principal, channel_id, payload.kind, payload.resource_id)

    @router.get("/channels/{channel_id}/files/{file_id}")
    def download(channel_id: str, file_id: str, principal: Caller):
        name, content_type, body = service.download(principal, channel_id, file_id)
        return Response(
            body,
            media_type=content_type,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
            },
        )

    @router.get("/channels/{channel_id}/files/{file_id}/entries")
    def entries(channel_id: str, file_id: str, principal: Caller):
        return service.bundle_entries(principal, channel_id, file_id)

    @router.get("/channels/{channel_id}/files/{file_id}/entries/{index}")
    def entry(channel_id: str, file_id: str, index: int, principal: Caller):
        name, content_type, body = service.bundle_entry(
            principal, channel_id, file_id, index
        )
        return Response(
            body,
            media_type=content_type,
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
            },
        )

    return router
