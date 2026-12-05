"""Behavior checks for the execution boundary shared by APIs and Agent tools."""

import asyncio
import unittest

from fast_agent.tools.function_tool_loader import build_default_function_tool

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityOutput,
    CapabilityRegistration,
)
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import SearchInput, register_rag_search
from agentic_rag.contracts import Evidence, Principal, RetrievalResult
from agentic_rag.tools.business import build_business_tools


class RecordingRetriever:
    def __init__(self, evidence=()):
        self.calls = []
        self.evidence = evidence

    async def search(self, request, principal):
        self.calls.append((request, principal))
        return RetrievalResult(request.query, self.evidence)


class CapabilityExecutorTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_registration_serves_direct_calls_and_real_fastagent_tool(self):
        evidence = Evidence("doc:1", "Policy", "Allowed", "https://kb.example/policy")
        retriever = RecordingRetriever((evidence,))
        principal = Principal("tenant-a", "user-a", "private-upstream-token")
        executor = CapabilityExecutor([register_rag_search(retriever)])
        traces = []
        results = []
        direct = await executor.execute("rag_search", {"query": "policy"}, principal)
        tool_function = build_business_tools(
            executor,
            principal,
            run_id="run-parent",
            trace_sink=traces.append,
            result_sink=results.append,
        )[0]
        tool = build_default_function_tool(tool_function)
        await tool.run({"query": "policy", "limit": 3})

        self.assertEqual(direct.output.evidence, results[0].output.evidence)
        self.assertEqual([call[1] for call in retriever.calls], [principal, principal])
        self.assertEqual(retriever.calls[1][0].limit, 3)
        self.assertEqual(traces[0].metadata["run_id"], "run-parent")
        self.assertEqual(traces[0].evidence_ids, ("doc:1",))
        self.assertNotIn("private-upstream-token", str(traces))

    async def test_model_cannot_override_identity_or_submit_unknown_parameters(self):
        retriever = RecordingRetriever()
        executor = CapabilityExecutor([register_rag_search(retriever)])
        for arguments in (
            {"query": "policy", "tenant_id": "other-tenant"},
            {"query": "policy", "token": "private-value"},
            {"query": "   "},
            {"query": "policy", "limit": 101},
        ):
            with self.assertRaises(CapabilityError) as raised:
                await executor.execute("rag_search", arguments, Principal("a", "b"))
            self.assertEqual(raised.exception.code, "invalid_input")
            self.assertNotIn("private-value", str(raised.exception))
        self.assertEqual(retriever.calls, [])

    async def test_empty_evidence_is_partial_and_unknown_capability_is_rejected(self):
        executor = CapabilityExecutor([register_rag_search(RecordingRetriever())])
        result = await executor.execute(
            "rag_search", {"query": "missing"}, Principal("a", "b")
        )
        self.assertEqual(result.output.status, "partial")
        with self.assertRaises(CapabilityError) as raised:
            await executor.execute("unconfigured", {}, Principal("a", "b"))
        self.assertEqual(raised.exception.code, "unknown_capability")

    async def test_timeout_cancels_handler_and_emits_observation(self):
        cancelled = asyncio.Event()

        async def slow_handler(request, context):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        executor = CapabilityExecutor(
            [CapabilityRegistration("slow", "slow", SearchInput, slow_handler)],
            timeout_seconds=0.02,
        )
        traces = []
        with self.assertRaises(CapabilityError) as raised:
            await executor.execute(
                "slow", {"query": "test"}, Principal("a", "b"), trace_sink=traces.append
            )
        self.assertEqual(raised.exception.code, "timeout")
        self.assertTrue(cancelled.is_set())
        self.assertEqual(traces[0].status, "timeout")

    async def test_concurrency_is_bounded_and_provider_errors_are_sanitized(self):
        active = 0
        peak = 0

        async def handler(request, context):
            nonlocal active, peak
            active += 1
            peak = max(active, peak)
            await asyncio.sleep(0.005)
            active -= 1
            return CapabilityOutput(summary=context.principal.user_id)

        executor = CapabilityExecutor(
            [CapabilityRegistration("test", "test", SearchInput, handler)],
            max_concurrency=1,
        )
        results = await asyncio.gather(
            *(
                executor.execute(
                    "test", {"query": "test"}, Principal("tenant", f"user-{index}")
                )
                for index in range(3)
            )
        )
        self.assertEqual(peak, 1)
        self.assertEqual(
            [result.output.summary for result in results],
            ["user-0", "user-1", "user-2"],
        )

        async def failing_handler(request, context):
            raise RuntimeError("Authorization: Bearer private-token")

        executor = CapabilityExecutor(
            [CapabilityRegistration("fail", "fail", SearchInput, failing_handler)]
        )
        traces = []
        with (
            self.assertLogs(
                "agentic_rag.capabilities.executor", level="ERROR"
            ) as logged,
            self.assertRaises(CapabilityError) as raised,
        ):
            await executor.execute(
                "fail", {"query": "test"}, Principal("a", "b"), trace_sink=traces.append
            )
        self.assertEqual(raised.exception.code, "provider_error")
        self.assertNotIn("private-token", str(traces))
        self.assertIn("RuntimeError", logged.output[0])
        self.assertIn("failing_handler", logged.output[0])
        self.assertNotIn("private-token", str(logged.output))


if __name__ == "__main__":
    unittest.main()
