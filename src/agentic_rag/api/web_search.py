"""Admin engine management and authenticated real search tests."""

from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.web_search import WebSearch, WebSearchInput


class EngineInput(BaseModel):
    """Manager-owned endpoint and recipients, with a write-only optional secret."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^search_[a-f0-9]{32}$")
    name: str = Field(min_length=1, max_length=100)
    provider: Literal["searxng", "brave", "tavily"]
    endpoint: str = Field(min_length=1, max_length=500)
    enabled: StrictBool = True
    recipients: list[Annotated[str, Field(min_length=1, max_length=160)]] = Field(
        default_factory=list, max_length=500
    )
    api_key: SecretStr | None = Field(default=None, max_length=4096)


class ConfigurationInput(BaseModel):
    """Replace at most 20 search engines using an expected nonnegative revision."""

    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0, strict=True)
    default_id: str | None
    engines: list[EngineInput] = Field(max_length=20)


class SearchProbe(WebSearchInput):
    """Test an optional saved search engine under the authenticated caller authority."""

    engine_id: str | None = Field(default=None, pattern=r"^search_[a-f0-9]{32}$")


class _SearchRoute(APIRoute):
    """Do not reflect credentials through validation input details."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(
                    422, "Invalid search configuration or query"
                ) from None

        return handle


def create_web_search_router(
    service: WebSearch, principal_dependency: Callable[..., Principal]
):
    """Expose real persisted configuration and provider execution under current identity."""
    router = APIRouter(
        prefix="/v1/workspace/web-search", tags=["web-search"], route_class=_SearchRoute
    )
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("")
    def configuration(principal: Caller):
        return service.configuration(principal)

    @router.put("")
    def save(payload: ConfigurationInput, principal: Caller):
        engines = []
        for engine in payload.engines:
            fields = engine.model_dump(exclude={"api_key"})
            fields["api_key"] = (
                engine.api_key.get_secret_value() if engine.api_key else None
            )
            engines.append(fields)
        return service.save(principal, payload.revision, engines, payload.default_id)

    @router.post("/search")
    async def search(payload: SearchProbe, principal: Caller):
        return await service.search(
            principal, payload.query, payload.limit, payload.engine_id
        )

    return router
