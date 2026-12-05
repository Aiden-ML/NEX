"""Authenticated personal settings; editable fields cannot set identity or grants."""

import base64
import binascii
from collections.abc import Callable
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from agentic_rag.contracts import Principal
from agentic_rag.runtime.usage import UsageMeter
from agentic_rag.runtime.user_settings import UserSettings, UserSettingsConflict


def _image(value: str) -> str:
    if not value:
        return value
    prefix, separator, encoded = value.partition(",")
    mime = {
        "data:image/png;base64": "png",
        "data:image/jpeg;base64": "jpeg",
        "data:image/webp;base64": "webp",
    }.get(prefix)
    if not mime or not separator:
        raise ValueError("Use a PNG, JPEG or WebP image data URL")
    try:
        body = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError("Invalid image encoding") from error
    matches = (
        (mime == "png" and body.startswith(b"\x89PNG\r\n\x1a\n"))
        or (mime == "jpeg" and body.startswith(b"\xff\xd8\xff"))
        or (mime == "webp" and body.startswith(b"RIFF") and body[8:12] == b"WEBP")
    )
    if not matches or len(body) > 2 * 1024 * 1024:
        raise ValueError("Image must match its format and be at most 2 MiB")
    return value


class ProfileInput(BaseModel):
    """Public display fields; username, role and account ID are never editable here."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    bio: str = Field(default="", max_length=1000)
    position: str = Field(default="", max_length=120)
    avatar: str = Field(default="", max_length=2800000)
    status: str = Field(default="在线", max_length=20)
    statusMessage: str = Field(default="", max_length=80)
    _avatar = field_validator("avatar")(_image)


class PreferencesInput(BaseModel):
    """Persist actual personal defaults; these fields grant no resource permissions."""

    model_config = ConfigDict(extra="forbid")
    notifications: StrictBool = False
    messageQueueMode: Literal["queue", "immediate"] = "queue"
    executionPermission: Literal["read_only", "confirm_write", "auto_write"] = (
        "confirm_write"
    )
    memory: StrictBool = True
    memoryContent: str = Field(default="", max_length=8000)
    prompt: str = Field(default="", max_length=8000)
    agentInstructions: str = Field(default="", max_length=8000)
    background: str = Field(default="", max_length=2800000)
    language: Literal["zh-CN", "en"] = "zh-CN"
    _background = field_validator("background")(_image)


class SettingsInput(BaseModel):
    """Replace only an up-to-date validated personal settings snapshot."""

    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    profile: ProfileInput
    preferences: PreferencesInput


def create_user_settings_router(
    store: UserSettings, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Read/write current personal settings and safe same-organization display profiles."""
    router = APIRouter(prefix="/v1/workspace", tags=["user-settings"])
    Caller = Annotated[Principal, Depends(principal_dependency)]
    meter = UsageMeter(store.db)

    @router.get("/usage")
    def usage(principal: Caller, timezone: str = "Asia/Shanghai"):
        try:
            ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError) as error:
            raise HTTPException(422, "Unknown timezone") from error
        return meter.summary(principal, timezone)

    @router.get("/settings")
    def settings(principal: Caller):
        return store.get(principal)

    @router.put("/settings")
    def save(payload: SettingsInput, principal: Caller):
        try:
            return store.save(
                principal,
                payload.revision,
                payload.profile.model_dump(),
                payload.preferences.model_dump(),
            )
        except UserSettingsConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.get("/member-profiles")
    def members(principal: Caller):
        return store.public_profiles(principal)

    return router
