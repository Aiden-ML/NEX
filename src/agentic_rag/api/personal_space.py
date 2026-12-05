"""Authenticated personal file originals and versioned directory HTTP contracts."""

import re
from collections.abc import Callable
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.concurrency import run_in_threadpool

from agentic_rag.api.file_body import read_file_body
from agentic_rag.api.json_body import read_json_body
from agentic_rag.contracts import Principal
from agentic_rag.persistence.personal_space import (
    ENTRY_LIMIT,
    UPLOAD_BYTES,
    PersonalSpaceConflict,
    PersonalSpaceStore,
)

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
_CATALOGUE_REQUEST_BYTES = 25 * 1024 * 1024


class PersonalEntryInput(BaseModel):
    """One folder or a reference to an immutable original owned by the caller."""

    model_config = ConfigDict(extra="forbid")
    id: Identifier
    name: str = Field(min_length=1, max_length=255)
    kind: Literal["file", "folder"]
    parent_id: Identifier | None = Field(default=None, alias="parentId")
    size: int = Field(ge=0, le=UPLOAD_BYTES, strict=True)
    type: str = Field(max_length=200)
    trashed: StrictBool = False
    trash_root: Identifier | None = Field(default=None, alias="trashRoot")
    storage_id: Identifier | None = Field(default=None, alias="storageId")
    updated_at: str | None = Field(default=None, max_length=40, alias="updatedAt")


class PersonalCatalogueInput(BaseModel):
    """Replace a bounded directory only if its current revision still matches."""

    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    entries: list[PersonalEntryInput] = Field(max_length=ENTRY_LIMIT)


def create_personal_space_router(
    store: PersonalSpaceStore, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Expose only the authenticated caller's originals and directory tree."""
    router = APIRouter(prefix="/v1/workspace/personal-space", tags=["personal-space"])
    Caller = Annotated[Principal, Depends(principal_dependency)]
    FileId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
    catalogue_schema = PersonalCatalogueInput.model_json_schema()
    # Inline the nested item model because this schema lives inside requestBody.
    catalogue_schema["properties"]["entries"]["items"] = catalogue_schema.pop("$defs")[
        "PersonalEntryInput"
    ]

    @router.get("")
    def catalogue(principal: Caller, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return store.snapshot(principal)

    @router.put(
        "",
        responses={
            413: {"description": "JSON body exceeds the byte limit"},
            422: {
                "description": "Invalid personal directory",
                "content": {
                    "application/json": {
                        "schema": {"$ref": "#/components/schemas/HTTPValidationError"}
                    }
                },
            },
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {"application/json": {"schema": catalogue_schema}},
            }
        },
    )
    async def replace(request: Request, principal: Caller):
        """Authenticate, validate a bounded directory, and apply its current revision."""
        catalogue_input = await read_json_body(
            request, _CATALOGUE_REQUEST_BYTES, PersonalCatalogueInput
        )
        try:
            return await run_in_threadpool(
                store.replace_catalogue,
                principal,
                catalogue_input.revision,
                [
                    {
                        **entry.model_dump(exclude_none=True, by_alias=True),
                        "parentId": entry.parent_id,
                    }
                    for entry in catalogue_input.entries
                ],
            )
        except PersonalSpaceConflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @router.put("/files/{file_id}", status_code=201)
    async def upload(
        file_id: FileId,
        request: Request,
        principal: Caller,
        name: str = Query(min_length=1, max_length=255),
    ):
        # Authenticate before reading and enforce the same byte limit for streamed requests.
        body = await read_file_body(request, UPLOAD_BYTES)
        content_type = request.headers.get("content-type", "application/octet-stream")
        if len(content_type) > 200 or not re.fullmatch(
            r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+(?:;[\x20-\x7e]*)?",
            content_type,
        ):
            raise HTTPException(422, "Invalid file content type")
        try:
            await run_in_threadpool(
                store.save_file, principal, file_id, name, content_type, body
            )
        except PersonalSpaceConflict as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        return {"id": file_id, "size_bytes": len(body)}

    @router.get("/files/{file_id}")
    def download(file_id: FileId, principal: Caller):
        name, content_type, body = store.read_file(principal, file_id)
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
