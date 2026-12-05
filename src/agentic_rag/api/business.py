"""Business capability and Agent endpoints, separate from middle-platform APIs."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.model_scope import (
    BusinessModelScope,
    business_model_scope,
)
from agentic_rag.contracts import Principal
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.models import ModelServices


class CapabilityCall(BaseModel):
    """Capability-specific arguments; trusted identity is resolved by dependency."""

    model_config = ConfigDict(extra="forbid")
    arguments: dict[str, Any] = Field(default_factory=dict)


class AgentMessage(BaseModel):
    """One isolated Agent request; history and identity cannot be injected."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=20000)
    model_connection_id: (
        Annotated[str, Field(pattern=r"^(model_[a-f0-9]{32}|deployment)$")] | None
    ) = None


def create_business_router(
    runtime: BusinessRuntime,
    principal_dependency: Callable[..., Principal],
    *,
    models: ModelServices | None = None,
) -> APIRouter:
    """Create authenticated routes over the same executor used by Agent tools."""

    router = APIRouter(prefix="/v1", tags=["business"])

    @router.get("/capabilities")
    async def list_capabilities(_: Annotated[Principal, Depends(principal_dependency)]):
        return [
            {
                "name": item.name,
                "description": item.description,
                "input_schema": item.input_model.model_json_schema(),
            }
            for item in runtime.executor.registrations()
        ]

    @router.post("/capabilities/{name}/execute")
    async def execute_capability(
        name: str,
        payload: CapabilityCall,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ):
        # An unavailable account default must not silently switch to a deployment model.
        if models:
            agent = (
                models.agent(principal)
                if models.selection(principal)["selected_id"]
                else None
            )
        else:
            agent = runtime.agent
        if agent is None:
            result = await runtime.executor.execute(name, payload.arguments, principal)
        else:

            async def synthesize(message, evidence):
                return await agent.synthesize(message, evidence, principal)

            with business_model_scope(
                BusinessModelScope(
                    principal,
                    agent.model_connection_id,
                    synthesize,
                    agent.authorize_model,
                )
            ):
                result = await runtime.executor.execute(
                    name, payload.arguments, principal
                )
        return asdict(result)

    @router.post("/agent/chat")
    async def agent_chat(
        payload: AgentMessage,
        principal: Annotated[Principal, Depends(principal_dependency)],
    ):
        agent = (
            models.agent(principal, payload.model_connection_id)
            if models
            else runtime.agent
        )
        if agent is None:
            raise CapabilityError("not_configured", "Agent model is not configured")
        return asdict(await agent.ask(payload.message, principal))

    return router
