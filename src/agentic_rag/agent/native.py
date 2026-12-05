"""Run a registered FastAgent child inside its parent's guarded lifecycle."""

from copy import deepcopy
from time import perf_counter
from uuid import uuid4

from fast_agent.core.direct_factory import get_model_factory
from fast_agent.llm.model_factory import with_run_model_endpoint
from fast_agent.llm.usage_tracking import summarize_usage
from fast_agent.types import LlmStopReason, RequestParams

from agentic_rag.agent.evidence_publication import publish_answer
from agentic_rag.agent.service import INSTRUCTION, AgentExecution, _agent_definition
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import AgentResponse, ToolTrace
from agentic_rag.tools.business import build_business_tools


class NativeAgent:
    """One child with an explicit connection and fresh caller-scoped tools/history.

    register/bind happen inside the parent's lifecycle. invoke never calls
    FastAgent.run or takes the parent lock, avoiding nested lifecycle deadlocks.
    """

    def __init__(
        self,
        executor,
        connection,
        max_tokens,
        max_iterations,
        principal,
        name,
        instruction,
        usage_recorder=None,
    ):
        self.executor, self.connection = executor, connection
        self.principal, self.name, self.instruction = principal, name, instruction
        self.usage_recorder = usage_recorder
        self.params = RequestParams(
            max_tokens=max_tokens,
            max_iterations=max_iterations,
            use_history=False,
            parallel_tool_calls=False,
            metadata={"extra_body": deepcopy(connection.extra_body)}
            if connection.extra_body
            else None,
        )
        self.traces, self.results = [], []
        self.agent = None

    def register(self, fast):
        """Declare the child and only the business tools available to this caller."""
        fast.agent(
            name=self.name,
            instruction=INSTRUCTION + "\nSubagent instructions:\n" + self.instruction,
            model="generic/" + self.connection.model,
            api_key=self.connection.api_key,
            default=False,
            use_history=False,
            skills=[],
            request_params=self.params,
            function_tools=build_business_tools(
                self.executor,
                self.principal,
                run_id="native_" + uuid4().hex,
                trace_sink=self.traces.append,
                result_sink=self.results.append,
            ),
        )(_agent_definition)

    async def bind(self, application, context):
        """Bind the child's saved endpoint through upstream's public LLM attachment."""
        self.agent = application[self.name]
        factory = with_run_model_endpoint(
            get_model_factory(
                context,
                model="generic/" + self.connection.model,
                request_params=self.params,
            ),
            agent_name=self.name,
            base_url=self.connection.base_url,
        )
        await self.agent.attach_llm(
            factory, request_params=self.params, api_key=self.connection.api_key
        )

    async def invoke(self, message, *, evidence=(), require_evidence=False):
        """Run a child; evidence-only analyses may explicitly require citations.

        Called capabilities can also opt in. Withheld output remains diagnostic
        metadata, with the original stop reason and actual usage preserved.
        """
        started = perf_counter()
        self.traces.clear()
        self.results.clear()
        before = self.agent.usage_accumulator
        first_turn = len(before.turns) if before else 0
        run_id = "run_" + uuid4().hex
        response = None
        try:
            response = await self.agent.generate(message)
        finally:
            usage = self.agent.usage_accumulator
            # Summarize this invocation's attempts; empty or unknown totals stay unknown.
            # Subtracting cumulative totals fails on the first empty accumulator.
            summary = summarize_usage(usage.turns[first_turn:]) if usage else None
            prompt = summary.prompt.total if summary else None
            completion = summary.completion.total if summary else None
            if response is None:
                prompt, completion = None, None
            if self.usage_recorder:
                reason = response.stop_reason if response else None
                self.usage_recorder(
                    self.principal,
                    run_id,
                    self.connection.model,
                    reason.value if reason else "error",
                    prompt,
                    completion,
                )
        answer, reason = response.all_text(), response.stop_reason
        if not answer.strip() or reason in (LlmStopReason.ERROR, LlmStopReason.TIMEOUT):
            raise CapabilityError("model_error", "Subagent model did not complete")
        evidence = {item.id: item for item in evidence} | {
            item.id: item for result in self.results for item in result.output.evidence
        }
        evidence_tools = {
            item.name
            for item in self.executor.registrations()
            if item.requires_evidence
        }
        publication = publish_answer(
            answer,
            evidence,
            require_evidence=require_evidence
            or any(trace.tool_name in evidence_tools for trace in self.traces),
        )
        answer, cited = publication.answer, publication.cited_ids
        status = (
            "success"
            if reason in (LlmStopReason.END_TURN, LlmStopReason.STOP_SEQUENCE)
            and publication.code is None
            and all(trace.status == "success" for trace in self.traces)
            and not any(item not in evidence for item in cited)
            and not (evidence and not cited)
            else "partial"
        )
        self.traces.append(
            ToolTrace(
                "model_generation",
                {"message": message},
                status,
                evidence_ids=tuple(evidence),
                latency_ms=(perf_counter() - started) * 1000,
                prompt_tokens=prompt,
                completion_tokens=completion,
                metadata={
                    "run_id": run_id,
                    "model_id": self.connection.model,
                    "answer": answer,
                    "stop_reason": reason.value if reason else "unknown",
                    **(
                        {
                            "publication_code": publication.code,
                            "unverified_answer": publication.unverified_answer,
                        }
                        if publication.code
                        else {}
                    ),
                },
            )
        )
        warnings = ()
        if reason == LlmStopReason.MAX_TOKENS:
            warnings = (
                "Subagent reached its output limit; the retained answer may be truncated.",
            )
        elif status != "success":
            warnings = (
                "Subagent output is incomplete or its citations could not be verified.",
            )
        if publication.code:
            warnings += (f"Evidence publication check failed: {publication.code}.",)
        return AgentExecution(
            run_id,
            AgentResponse(
                answer,
                tuple(evidence.values()),
                tuple(self.traces),
                reason.value if reason else "unknown",
            ),
            status,
            prompt,
            completion,
            warnings,
        )
