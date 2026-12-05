"""Evidence publication is an observed capability contract, independent of inference."""

import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from fast_agent.types import LlmStopReason

from agentic_rag.agent.native import NativeAgent
from agentic_rag.agent.service import AgentService, AgentWindow
from agentic_rag.capabilities.contracts import (
    CapabilityInput,
    CapabilityOutput,
    CapabilityRegistration,
)
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Evidence, Principal
from agentic_rag.providers.model import ModelConnection


class QueryInput(CapabilityInput):
    query: str


class EvidencePublicationTests(unittest.IsolatedAsyncioTestCase):
    async def execute_case(
        self, surface, answer, evidence, *, required=True, called=True, explicit=False
    ):
        async def lookup(_request, _context):
            return CapabilityOutput(evidence=evidence)

        registration = CapabilityRegistration(
            "lookup",
            "Read authorized sources",
            QueryInput,
            lookup,
            requires_evidence=required,
        )
        executor = CapabilityExecutor((registration,))
        connection = ModelConnection("https://provider.example/v1", "model", "fixture")
        principal = Principal("tenant", "alice")

        def response():
            return SimpleNamespace(
                all_text=lambda: answer, stop_reason=LlmStopReason.END_TURN
            )

        if surface == "native":
            child = NativeAgent(executor, connection, 256, 1, principal, "child", "")

            async def generate(_message):
                if called:
                    execution = await executor.execute(
                        "lookup",
                        {"query": "question"},
                        principal,
                        trace_sink=child.traces.append,
                    )
                    child.results.append(execution)
                return response()

            child.agent = SimpleNamespace(usage_accumulator=None, generate=generate)
            return await child.invoke("question", require_evidence=explicit)

        class Fast:
            def __init__(self, *_args, **_kwargs):
                pass

            def agent(self, **options):
                self.options = options
                return lambda function: function

            @asynccontextmanager
            async def run(self):
                async def generate(_message):
                    if called:
                        await self.options["function_tools"][0](
                            QueryInput(query="question")
                        )
                    return response()

                usage = SimpleNamespace(
                    summary=SimpleNamespace(
                        prompt=SimpleNamespace(total=80),
                        completion=SimpleNamespace(total=15),
                    )
                )
                yield {
                    "platform_agent": SimpleNamespace(
                        generate=generate, usage_accumulator=usage
                    )
                }

        service = AgentService(executor, connection, allow_general_chat=True)
        with patch("agentic_rag.agent.service.FastAgent", Fast):
            result = await service.run_window(
                AgentWindow("question", require_evidence=explicit), principal
            )
        self.assertEqual((80, 15), (result.prompt_tokens, result.completion_tokens))
        return result

    async def test_required_source_failures_publish_no_model_claims_on_both_surfaces(
        self,
    ):
        source = (Evidence("source", "Report", "Reported amount 42"),)
        cases = (
            ((), "The fiscal period has not ended in 2097.", "missing_evidence"),
            (source, "The reported amount is 999.", "missing_citation"),
            (source, "Amount 999 [证据:invented]", "invalid_citation"),
        )
        for surface in ("main", "native"):
            for evidence, answer, code in cases:
                with self.subTest(surface=surface, code=code):
                    result = await self.execute_case(surface, answer, evidence)
                    self.assertEqual("partial", result.status)
                    self.assertNotEqual(answer, result.response.answer)
                    self.assertNotIn("2097", result.response.answer)
                    self.assertNotIn("999", result.response.answer)
                    trace = result.response.trace[-1]
                    self.assertEqual(code, trace.metadata["publication_code"])
                    self.assertEqual(answer, trace.metadata["unverified_answer"])
                    self.assertEqual(result.response.answer, trace.metadata["answer"])
                    self.assertEqual("endTurn", result.response.stop_reason)
                    self.assertTrue(any(code in item for item in result.warnings))

    async def test_valid_identity_publishes_without_claiming_semantic_support(self):
        source = (Evidence("source", "Report", "Reported amount 42"),)
        for surface in ("main", "native"):
            result = await self.execute_case(
                surface, "Amount 999 [证据:source]", source
            )
            self.assertEqual("success", result.status)
            self.assertEqual("Amount 999 [证据:source]", result.response.answer)
            self.assertNotIn("unverified_answer", result.response.trace[-1].metadata)

    async def test_opt_in_requires_an_observed_call_or_explicit_analysis_policy(self):
        for surface in ("main", "native"):
            for required, called in ((False, False), (False, True), (True, False)):
                with self.subTest(surface=surface, required=required, called=called):
                    result = await self.execute_case(
                        surface,
                        "Ordinary response",
                        (),
                        required=required,
                        called=called,
                    )
                    self.assertEqual("success", result.status)
                    self.assertEqual("Ordinary response", result.response.answer)
            explicit = await self.execute_case(
                surface, "Unsourced analysis", (), called=False, explicit=True
            )
            self.assertEqual("partial", explicit.status)
            self.assertEqual(
                "missing_evidence",
                explicit.response.trace[-1].metadata["publication_code"],
            )

    def test_default_registration_is_compatible_and_search_explicitly_opts_in(self):
        async def handler(_request, _context):
            return CapabilityOutput()

        ordinary = CapabilityRegistration("ordinary", "Ordinary", QueryInput, handler)
        self.assertFalse(ordinary.requires_evidence)
        self.assertTrue(register_rag_search(object()).requires_evidence)


if __name__ == "__main__":
    unittest.main()
