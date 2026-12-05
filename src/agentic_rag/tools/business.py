"""Generate schema-aware Agent tools from the shared business capability catalog."""

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any

from agentic_rag.capabilities.contracts import (
    CapabilityExecution,
    CapabilityRegistration,
)
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import SearchInput
from agentic_rag.contracts import Principal, ToolTrace


def build_business_tools(
    executor: CapabilityExecutor,
    principal: Principal,
    *,
    run_id: str | None = None,
    trace_sink: Callable[[ToolTrace], None] | None = None,
    result_sink: Callable[[CapabilityExecution], None] | None = None,
    present_result: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> list[Callable[..., Any]]:
    """Bind trusted identity once; expose each capability's typed input to the model."""

    def build_tool(registration: CapabilityRegistration) -> Callable[..., Any]:
        async def capability_tool(request):
            execution = await executor.execute(
                registration.name,
                request.model_dump(mode="json"),
                principal,
                run_id=run_id,
                trace_sink=trace_sink,
            )
            if result_sink is not None:
                result_sink(execution)
            result = asdict(execution)
            if present_result is not None:
                return present_result(registration.name, result)
            return result

        capability_tool.__annotations__ = {
            "request": registration.input_model,
            "return": dict[str, Any],
        }
        tool = capability_tool
        if (
            registration.name == "rag_search"
            and registration.input_model is SearchInput
        ):

            async def rag_search(
                query: Annotated[str, SearchInput.model_fields["query"]],
                limit: Annotated[int, SearchInput.model_fields["limit"]] = 5,
            ) -> dict[str, Any]:
                # Keep the canonical validation/execution boundary behind a flat model schema.
                return await capability_tool(SearchInput(query=query, limit=limit))

            tool = rag_search
        tool.__name__ = registration.name
        tool.__doc__ = registration.description
        return tool

    return [build_tool(item) for item in executor.registrations()]
