"""Capture existing Fast Agent executions as evaluation traces."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from time import perf_counter

from starlette.concurrency import run_in_threadpool

from agentic_rag.agent.service import AgentExecution
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import Principal, ToolTrace
from agentic_rag.evaluation.contracts import TraceRun
from agentic_rag.evaluation.service import EvaluationService, TraceCollector


async def execute_agent_case(
    service: EvaluationService,
    ask: Callable[[str, Principal], Awaitable[AgentExecution]],
    principal: Principal,
    case_id: str,
    target_version: str,
    *,
    execution_metadata: dict | None = None,
) -> TraceRun:
    """Execute the stored prompt under caller permissions and persist its trace.

    A failed execution with observations is saved for inspection. Failures
    before the Agent starts, such as missing configuration, propagate normally.
    """

    case = await run_in_threadpool(service.get_case, principal, case_id)
    collector = TraceCollector(
        tenant_id=principal.tenant_id,
        case_id=case.id,
        target_version=target_version,
        prompt=case.prompt,
    )
    started_at = perf_counter()
    try:
        execution = await ask(case.prompt, principal)
    except CapabilityError as exc:
        if exc.trace is None:
            raise
        generation = exc.trace
        for observation in generation.metadata.get("tool_traces", ()):
            collector.add_tool_trace(ToolTrace(**observation))
        collector.add_generation_step(
            input=dict(generation.input),
            output=None,
            latency_ms=generation.latency_ms,
            status=generation.status,
            error=generation.error,
            metadata={
                "run_id": exc.run_id,
                "error_code": exc.code,
                "latency_scope": "agent_turn_including_tools",
            },
        )
        trace = collector.finish(
            answer="",
            latency_ms=generation.latency_ms,
            status=generation.status,
            error=generation.error,
            owner_id=principal.user_id,
        )
    else:
        trace = _capture_response(collector, execution, principal, started_at)
    if execution_metadata:
        trace = replace(
            trace,
            steps=tuple(
                replace(
                    step,
                    metadata=dict(step.metadata)
                    | {"evaluation_configuration": execution_metadata},
                )
                for step in trace.steps
            ),
        )
    return await run_in_threadpool(service.record_trace, principal, trace)


def _capture_response(
    collector: TraceCollector,
    execution: AgentExecution,
    principal: Principal,
    started_at: float,
) -> TraceRun:
    response = execution.response
    generation = None
    for observation in response.trace:
        if observation.tool_name == "model_generation":
            generation = observation
        else:
            collector.add_tool_trace(observation)
    latency_ms = (perf_counter() - started_at) * 1000
    cost_usd = None
    if generation is not None:
        if generation.latency_ms is not None:
            latency_ms = generation.latency_ms
        cost_usd = generation.cost_usd
        collector.add_generation_step(
            input=dict(generation.input),
            output=response.answer,
            cited_evidence_ids=tuple(generation.metadata.get("cited_evidence_ids", ())),
            latency_ms=generation.latency_ms,
            prompt_tokens=generation.prompt_tokens,
            completion_tokens=generation.completion_tokens,
            cost_usd=cost_usd,
            status=generation.status,
            error=generation.error,
            metadata={
                "run_id": execution.run_id,
                "stop_reason": response.stop_reason,
                "latency_scope": generation.metadata.get("latency_scope"),
                "warnings": execution.warnings,
                "evidence_ids": [evidence.id for evidence in response.evidence],
            },
        )
    return collector.finish(
        answer=response.answer,
        latency_ms=latency_ms,
        prompt_tokens=execution.prompt_tokens,
        completion_tokens=execution.completion_tokens,
        cost_usd=cost_usd,
        status=execution.status,
        owner_id=principal.user_id,
    )
