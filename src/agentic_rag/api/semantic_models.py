"""Source-authorized semantic modeling and actual bounded aggregate queries."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.database_connections import DatabaseConfigurationChanged
from agentic_rag.runtime.semantic_models import SemanticConflict, SemanticModels


class MetricInput(BaseModel):
    """One named aggregate over a configured column; count counts rows."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,62}$")
    operation: Literal["count", "sum", "avg", "min", "max"]
    column: str | None = Field(default=None, max_length=63)


class DefinitionInput(BaseModel):
    """Bounded dimensions and metric definitions, with no SQL or identity fields."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    dimensions: list[str] = Field(default_factory=list, max_length=5)
    metrics: list[MetricInput] = Field(min_length=1, max_length=10)


class ModelInput(BaseModel):
    """Source managers own model changes; source identity cannot change on update."""

    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1, max_length=160)
    definition: DefinitionInput
    enabled: StrictBool = True
    revision: int | None = Field(default=None, ge=1)


class QueryInput(BaseModel):
    """Exact filters and explicit refresh of the real aggregate cache."""

    model_config = ConfigDict(extra="forbid")
    filters: dict[str, str] = Field(default_factory=dict, max_length=10)
    refresh: StrictBool = False


def create_semantic_router(
    service: SemanticModels, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Derive all source access from authentication, including cached reads."""
    router = APIRouter(prefix="/v1/data/semantic-models", tags=["semantic-models"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def models(principal: Caller):
        return service.list(principal)

    @router.post("", status_code=201)
    def create(payload: ModelInput, principal: Caller):
        if payload.revision is not None:
            raise ValueError("New models do not have a revision")
        return service.save(
            principal,
            payload.source_id,
            payload.definition.model_dump(),
            payload.enabled,
        )

    @router.put("/{model_id}")
    def update(model_id: str, payload: ModelInput, principal: Caller):
        if payload.revision is None:
            raise ValueError("Model updates require the current revision")
        try:
            return service.save(
                principal,
                payload.source_id,
                payload.definition.model_dump(),
                payload.enabled,
                model_id,
                payload.revision,
            )
        except SemanticConflict as error:
            raise HTTPException(409, str(error)) from error

    @router.post("/{model_id}/query")
    async def query(model_id: str, payload: QueryInput, principal: Caller):
        if any(
            len(key) > 63 or len(value) > 2000 for key, value in payload.filters.items()
        ):
            raise ValueError("Query filter exceeds its supported limit")
        try:
            return await service.query(
                principal, model_id, payload.filters, payload.refresh
            )
        except (DatabaseConfigurationChanged, SemanticConflict) as error:
            raise HTTPException(409, str(error)) from error

    return router
