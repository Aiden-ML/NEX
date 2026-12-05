"""Check Agent isolation and evidence/stop handling independently of paid inference."""

import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fast_agent.types import LlmStopReason
from fast_agent.ui.display_suppression import display_tools_enabled

from agentic_rag.agent.service import AgentService, AgentWindow
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Evidence, Principal, RetrievalResult, ToolTrace
from agentic_rag.providers.model import ModelConnection


class AgentServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_api_request_options_reach_agent_without_entering_disk_config(self):
        connection = ModelConnection(
            "https://api.example/v1",
            "model",
            "private-key",
            extra_body={"thinking": {"type": "disabled"}},
        )
        service = AgentService(self.executor, connection)
        await service.ask("policy", Principal("tenant", "alice"))
        instance = self.instances[-1]
        self.assertEqual(
            instance.options["request_params"].metadata,
            {"extra_body": {"thinking": {"type": "disabled"}}},
        )
        self.assertNotIn("thinking", str(instance.config))

    async def asyncSetUp(self):
        self.instances = []
        self.principals = []
        self.mode = "normal"
        owner = self

        class Retriever:
            async def search(self, request, principal):
                owner.principals.append(principal)
                return RetrievalResult(
                    request.query,
                    (Evidence(principal.user_id, "Policy", principal.user_id),),
                )

        class UpstreamAgent:
            @property
            def usage_accumulator(self):
                if owner.mode == "usage":
                    return SimpleNamespace(
                        summary=SimpleNamespace(
                            prompt=SimpleNamespace(total=120),
                            completion=SimpleNamespace(total=30),
                        )
                    )
                return None

            def __init__(self, options):
                self.options = options

            async def generate(self, message):
                owner.assertFalse(display_tools_enabled())
                await asyncio.sleep(0)
                if owner.mode == "error":
                    raise RuntimeError("provider error containing private-key")
                if owner.mode == "slow":
                    await asyncio.Event().wait()
                answer = "Unverified answer"
                if owner.mode == "skill":
                    result = self.options["function_tools"][0]("selected")
                    answer = result["instructions"]
                elif owner.mode != "no_tools":
                    tool = self.options["function_tools"][0]
                    result = await tool(query=message)
                    evidence_id = result["output"]["evidence"][0]["id"]
                    if owner.mode in {"invalid_citation", "invalid_citation_spacing"}:
                        evidence_id = "fabricated"
                    spacing = (
                        " "
                        if owner.mode
                        in {"citation_spacing", "invalid_citation_spacing"}
                        else ""
                    )
                    answer = f"Answer [证据:{spacing}{evidence_id}{spacing}]"
                return SimpleNamespace(
                    all_text=lambda: answer,
                    stop_reason=LlmStopReason.MAX_ITERATIONS
                    if owner.mode == "limit"
                    else LlmStopReason.END_TURN,
                )

        class Fast:
            def __init__(self, name, **options):
                owner.instances.append(self)
                self.constructor = options
                self.config = json.loads(Path(options["config_path"]).read_text())
                self.options = None
                self.closed = False

            def agent(self, **options):
                self.options = options
                return lambda function: function

            @asynccontextmanager
            async def run(self):
                try:
                    yield {"platform_agent": UpstreamAgent(self.options)}
                finally:
                    self.closed = True

        self.patcher = patch("agentic_rag.agent.service.FastAgent", Fast)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.executor = CapabilityExecutor([register_rag_search(Retriever())])
        self.service = AgentService(
            self.executor,
            ModelConnection("https://api.example/v1", "model", "private-key"),
        )

    async def test_each_caller_gets_separate_agent_history_evidence_and_run_id(self):
        results = await asyncio.gather(
            *(
                self.service.ask("policy", Principal("tenant", user))
                for user in ("alice", "bob")
            )
        )
        self.assertEqual(
            [result.response.evidence[0].id for result in results], ["alice", "bob"]
        )
        self.assertNotEqual(results[0].run_id, results[1].run_id)
        self.assertEqual([item.user_id for item in self.principals], ["alice", "bob"])
        for instance in self.instances:
            self.assertTrue(instance.closed)
            self.assertFalse(instance.options["use_history"])
            self.assertTrue(instance.constructor["isolated"])
            self.assertNotIn("private-key", str(instance.config))
            self.assertFalse(Path(instance.constructor["config_path"]).exists())
        self.assertTrue(all(result.status == "success" for result in results))
        self.assertTrue(all(result.prompt_tokens is None for result in results))
        self.assertTrue(display_tools_enabled())

    async def test_unverified_citations_no_tools_and_iteration_limit_are_partial(self):
        for mode in ("invalid_citation", "no_tools", "limit"):
            self.mode = mode
            result = await self.service.ask("policy", Principal("tenant", "alice"))
            self.assertEqual(result.status, "partial")
            self.assertTrue(result.warnings)

    async def test_known_citation_spacing_is_canonicalized_in_answer_and_trace(self):
        self.mode = "citation_spacing"
        result = await self.service.ask("policy", Principal("tenant", "alice"))
        self.assertEqual("success", result.status)
        self.assertEqual("Answer [证据:alice]", result.response.answer)
        generation = result.response.trace[-1]
        self.assertEqual(result.response.answer, generation.metadata["answer"])
        self.assertEqual(("alice",), generation.metadata["cited_evidence_ids"])
        self.mode = "invalid_citation_spacing"
        invalid = await self.service.ask("policy", Principal("tenant", "alice"))
        self.assertEqual("partial", invalid.status)
        self.assertNotIn("fabricated", invalid.response.answer)
        self.assertEqual(
            "Answer [证据: fabricated ]",
            invalid.response.trace[-1].metadata["unverified_answer"],
        )
        self.assertEqual(
            "invalid_citation",
            invalid.response.trace[-1].metadata["publication_code"],
        )
        self.assertEqual(
            (" fabricated ",), invalid.response.trace[-1].metadata["cited_evidence_ids"]
        )

    async def test_skill_only_window_records_success_without_loading_local_skills(self):
        self.mode = "skill"

        def tools(sink):
            def read_skill(skill_id: str):
                sink(ToolTrace("read_skill", {"skill_id": skill_id}, "success"))
                return {"instructions": "Verified skill workflow"}

            return (read_skill,)

        service = AgentService(
            CapabilityExecutor([]),
            ModelConnection("https://api.example/v1", "model", "private-key"),
        )
        result = await service.run_window(
            AgentWindow("Apply the skill", tool_provider=tools),
            Principal("tenant", "alice"),
        )
        self.assertEqual(result.status, "success")
        self.assertEqual(result.response.trace[0].tool_name, "read_skill")
        self.assertEqual(result.response.answer, "Verified skill workflow")
        self.assertEqual(self.instances[-1].options["skills"], [])

    async def test_timeout_releases_agent_and_provider_errors_are_sanitized(self):
        self.mode = "slow"
        self.service._timeout = 0.02
        with self.assertRaises(CapabilityError) as raised:
            await self.service.ask("policy", Principal("tenant", "alice"))
        self.assertEqual(raised.exception.code, "timeout")
        self.assertTrue(self.instances[-1].closed)
        self.mode = "error"
        self.service._timeout = 1
        with self.assertRaises(CapabilityError) as raised:
            await self.service.ask("policy", Principal("tenant", "alice"))
        self.assertEqual(raised.exception.code, "model_error")
        self.assertNotIn("private-key", str(raised.exception))
        self.assertTrue(display_tools_enabled())

    async def test_usage_receipt_captures_provider_counts_and_keeps_failures_unknown(
        self,
    ):
        recorder = Mock()
        self.service.usage_recorder = recorder
        self.mode = "usage"
        principal = Principal("tenant", "alice")
        result = await self.service.ask("policy", principal)
        recorder.assert_called_once_with(
            principal, result.run_id, "model", LlmStopReason.END_TURN.value, 120, 30
        )
        self.mode = "error"
        with self.assertRaises(CapabilityError):
            await self.service.ask("policy", principal)
        self.assertEqual((None, None), recorder.call_args.args[-2:])
        self.assertEqual(2, recorder.call_count)


if __name__ == "__main__":
    unittest.main()
