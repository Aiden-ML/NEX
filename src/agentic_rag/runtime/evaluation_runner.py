"""Shared real-model execution for interactive and scheduled evaluation runs."""

from starlette.concurrency import run_in_threadpool

from agentic_rag.agent.service import AgentWindow
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import Principal
from agentic_rag.evaluation.agent_execution import execute_agent_case
from agentic_rag.evaluation.contracts import QualityGate

MAX_BACKGROUND_CASES = 50


class EvaluationRunner:
    """Execute exact cohorts under current model access and immutable preset versions."""

    def __init__(self, service, runtime, models=None, presets=None, datasets=None):
        self.service, self.runtime, self.models, self.presets = (
            service,
            runtime,
            models,
            presets,
        )
        self.datasets = datasets

    def execution(self, principal: Principal, payload):
        models, presets, runtime = self.models, self.presets, self.runtime
        model_id = payload.model_connection_id or (
            models.selection(principal)["selected_id"] if models else None
        )
        agent = models.agent(principal, model_id) if models else runtime.agent
        if agent is None:
            raise CapabilityError("not_configured", "Agent model is not configured")
        prompt = None
        if payload.prompt_preset_id:
            if presets is None:
                raise ValueError("Evaluation presets are not configured")
            prompt = presets.get(
                principal, "prompt", payload.prompt_preset_id, require_enabled=True
            )
        model_name = getattr(agent, "model_id", None)
        metadata = {
            "model_connection_id": model_id,
            "model": model_name if isinstance(model_name, str) else None,
        }
        if prompt:
            metadata["prompt"] = {
                key: prompt[key] for key in ("id", "name", "version", "payload")
            }

        async def ask(message, caller):
            # Recheck mutable grants and preset state for every case in a cohort.
            current = models.agent(caller, model_id) if models else agent
            if prompt:
                presets.get(caller, "prompt", prompt["id"], require_enabled=True)
                result = await current.run_window(
                    AgentWindow(
                        message,
                        instruction="\nEvaluation instruction:\n"
                        + prompt["payload"]["instruction"],
                    ),
                    caller,
                )
            else:
                result = await current.ask(message, caller)
            if models:
                models.agent(caller, model_id)
            if prompt:
                presets.get(caller, "prompt", prompt["id"], require_enabled=True)
            return result

        return ask, metadata

    async def dataset(
        self,
        principal: Principal,
        dataset_id: str,
        payload,
        *,
        max_cases=5,
        before_case=None,
        on_trace=None,
    ):
        """Execute a bounded frozen cohort; background callers can explicitly allow up to fifty."""
        service, presets = self.service, self.presets
        ask, metadata = self.execution(principal, payload)
        gate = payload.gate
        evaluators = ()
        if payload.gate_preset_id:
            if gate is not None or presets is None:
                raise ValueError("Select either an inline gate or a saved gate")
            preset = presets.gate(principal, payload.gate_preset_id)
            evaluators = tuple(preset["payload"].get("evaluators", []))
            gate = QualityGate(
                f"{preset['name']} v{preset['version']}", preset["payload"]["minimums"]
            )
            metadata["gate"] = {
                key: preset[key] for key in ("id", "name", "version", "payload")
            }
        cases = await run_in_threadpool(
            service.list_cases, principal, dataset_id=dataset_id
        )
        if self.datasets:
            cases = await run_in_threadpool(
                self.datasets.freeze, principal, dataset_id, max_cases=max_cases
            )
        if not 1 <= len(cases) <= min(max_cases, MAX_BACKGROUND_CASES):
            raise ValueError(
                f"dataset execution requires between one and {min(max_cases, MAX_BACKGROUND_CASES)} cases"
            )
        trace_ids = []
        for case in cases:
            if payload.gate_preset_id:
                presets.gate(principal, payload.gate_preset_id)
            if before_case:
                await run_in_threadpool(before_case)
            trace = await execute_agent_case(
                service,
                ask,
                principal,
                case.id,
                payload.target_version,
                execution_metadata=metadata,
            )
            trace_ids.append(trace.id)
            if on_trace:
                await run_in_threadpool(on_trace, trace.id)
        if payload.gate_preset_id:
            presets.gate(principal, payload.gate_preset_id)
        if before_case:
            await run_in_threadpool(before_case)
        return await run_in_threadpool(
            service.evaluate_dataset,
            principal,
            dataset_id=dataset_id,
            target_version=payload.target_version,
            trace_ids=tuple(trace_ids),
            gate=gate,
            evaluators=evaluators,
        )

    async def case(self, principal: Principal, case_id: str, payload):
        """Execute one stored case and preserve its trace and applied configuration."""
        service = self.service
        ask, metadata = self.execution(principal, payload)
        if self.datasets:
            case = await run_in_threadpool(service.get_case, principal, case_id)
            await run_in_threadpool(self.datasets.freeze, principal, case.dataset_id)
        return await execute_agent_case(
            service,
            ask,
            principal,
            case_id,
            payload.target_version,
            execution_metadata=metadata,
        )
