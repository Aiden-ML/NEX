"""Authenticated creation, import and assignment of SKILL.md instructions."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.skills import SkillConflict, Skills


class SkillInput(BaseModel):
    """A bounded manifest; ownership always comes from the authenticated caller."""

    model_config = ConfigDict(extra="forbid")
    manifest: str = Field(min_length=1, max_length=65536)
    scope: Literal["personal", "enterprise"] = "personal"
    enabled: StrictBool = True
    recipients: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=500
    )


class SkillEdit(SkillInput):
    """Edits must include the revision last read by this client."""

    revision: int = Field(ge=1, strict=True)


def create_skills_router(
    service: Skills, principal_dependency: Callable[..., Principal]
):
    """Expose visible skills and manager-only, revision-checked writes."""
    router = APIRouter(prefix="/v1/workspace/skills", tags=["skills"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def list_skills(principal: Caller):
        return service.list(principal)

    @router.post("", status_code=201)
    def create(payload: SkillInput, principal: Caller):
        return service.save(principal, **payload.model_dump())

    @router.get("/{skill_id}")
    def get(skill_id: str, principal: Caller):
        return service.get(principal, skill_id)

    @router.put("/{skill_id}")
    def edit(skill_id: str, payload: SkillEdit, principal: Caller):
        try:
            return service.save(principal, skill_id=skill_id, **payload.model_dump())
        except SkillConflict as error:
            raise HTTPException(409, str(error)) from error

    return router
