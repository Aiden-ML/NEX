"""Manage actual model API connections and enterprise service requests."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.models import ModelConflict, ModelProviderError, ModelServices


class ModelInput(BaseModel):
    """Bounded model fields; a missing edit key retains its saved secret."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=200)
    api_key: SecretStr | None = Field(default=None, max_length=4096)
    scope: Literal["personal", "enterprise"] = "personal"
    enabled: StrictBool = True
    recipients: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=500
    )
    extra_body: dict[str, Any] = Field(default_factory=dict)
    max_tokens: int = Field(default=4096, ge=128, le=32768, strict=True)


class ModelEdit(ModelInput):
    """Revision checked edits cannot overwrite newer grants or credentials."""

    revision: int = Field(ge=1, strict=True)


class PolicyInput(BaseModel):
    """Set the organization policy for personal models; administrator authority is required."""

    model_config = ConfigDict(extra="forbid")
    allow_personal_models: StrictBool


class SelectionInput(BaseModel):
    """Choose a saved model or deployment model; current service access is checked separately."""

    model_config = ConfigDict(extra="forbid")
    model_id: str = Field(pattern=r"^(model_[a-f0-9]{32}|deployment)$")


class RequestInput(BaseModel):
    """Request access to an existing service with a nonblank reason of at most 2000 chars."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=2000)


class DecisionInput(BaseModel):
    """Record approval or rejection and an optional bounded administrator note."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    approved: StrictBool
    note: str = Field(default="", max_length=2000)


class _ModelRoute(APIRoute):
    """Keep credentials out of validation and provider error responses."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid model configuration fields") from None
            except ModelConflict as error:
                raise HTTPException(409, str(error)) from None
            except ModelProviderError as error:
                raise HTTPException(502, str(error)) from None

        return handle


def create_models_router(
    service: ModelServices, principal_dependency: Callable[..., Principal]
):
    """Expose saved connections, real network tests and immediate approved access."""
    router = APIRouter(
        prefix="/v1/workspace/models", tags=["models"], route_class=_ModelRoute
    )
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def list_models(principal: Caller):
        return service.list(principal)

    @router.get("/policy")
    def policy(principal: Caller):
        return service.policy(principal)

    @router.put("/policy")
    def set_policy(payload: PolicyInput, principal: Caller):
        return service.set_policy(principal, payload.allow_personal_models)

    @router.get("/selection")
    def selection(principal: Caller):
        return service.selection(principal)

    @router.put("/selection")
    def set_default(payload: SelectionInput, principal: Caller):
        return service.set_default(principal, payload.model_id)

    @router.post("", status_code=201)
    def create(payload: ModelInput, principal: Caller):
        fields = payload.model_dump()
        fields["api_key"] = (
            payload.api_key.get_secret_value() if payload.api_key is not None else None
        )
        return service.save(principal, fields)

    @router.put("/{model_id}")
    def edit(model_id: str, payload: ModelEdit, principal: Caller):
        fields = payload.model_dump(exclude={"revision"})
        fields["api_key"] = (
            payload.api_key.get_secret_value() if payload.api_key is not None else None
        )
        return service.save(
            principal, fields, model_id=model_id, revision=payload.revision
        )

    @router.post("/{model_id}/test")
    async def test(model_id: str, principal: Caller):
        return await service.provider(principal, model_id)

    @router.post("/{model_id}/discover")
    async def discover(model_id: str, principal: Caller):
        return await service.provider(principal, model_id, discover=True)

    @router.get("/requests")
    def requests(principal: Caller):
        return service.requests(principal)

    @router.post("/{model_id}/requests", status_code=201)
    def submit(model_id: str, payload: RequestInput, principal: Caller):
        return service.submit(principal, model_id, payload.reason)

    @router.post("/requests/{request_id}/decision")
    def decide(request_id: str, payload: DecisionInput, principal: Caller):
        return service.decide(principal, request_id, **payload.model_dump())

    return router
