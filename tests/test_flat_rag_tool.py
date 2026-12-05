"""Use the actual FastMCP schema and execution path for flat RAG arguments."""

import unittest

from fast_agent.tools.function_tool_loader import build_default_function_tool
from fastmcp.exceptions import ValidationError as ToolValidationError
from pydantic import ValidationError

from agentic_rag.capabilities.contracts import CapabilityOutput, CapabilityRegistration
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import SearchInput, register_rag_search
from agentic_rag.contracts import Evidence, Principal, RetrievalResult
from agentic_rag.tools.business import build_business_tools


class FlatRagToolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls, self.traces, self.results, self.presented = [], [], [], []
        owner = self

        class Retriever:
            async def search(self, request, principal):
                owner.calls.append((request, principal))
                return RetrievalResult(
                    request.query, (Evidence("income", "Report", "Net income 88,136"),)
                )

        self.principal = Principal("organization", "analyst", "private-token")
        self.executor = CapabilityExecutor([register_rag_search(Retriever())])

        def present(name, result):
            self.presented.append((name, result))
            return result

        self.function = build_business_tools(
            self.executor,
            self.principal,
            run_id="flat-run",
            trace_sink=self.traces.append,
            result_sink=self.results.append,
            present_result=present,
        )[0]
        self.tool = build_default_function_tool(self.function)

    async def test_flat_schema_and_execution_keep_identity_trace_and_result_projection(
        self,
    ):
        self.assertEqual({"query", "limit"}, set(self.tool.parameters["properties"]))
        self.assertEqual(["query"], self.tool.parameters["required"])
        self.assertEqual(1, self.tool.parameters["properties"]["limit"]["minimum"])
        self.assertEqual(100, self.tool.parameters["properties"]["limit"]["maximum"])
        self.assertEqual(
            20000, self.tool.parameters["properties"]["query"]["maxLength"]
        )
        await self.tool.run({"query": "net income", "limit": 10})
        self.assertEqual(self.principal, self.calls[0][1])
        self.assertEqual(10, self.calls[0][0].limit)
        self.assertEqual("flat-run", self.traces[0].metadata["run_id"])
        self.assertEqual(("income",), self.traces[0].evidence_ids)
        self.assertEqual("income", self.results[0].output.evidence[0].id)
        self.assertEqual("rag_search", self.presented[0][0])
        self.assertNotIn("private-token", str(self.traces))

    async def test_invalid_arguments_never_call_the_retriever(self):
        for arguments in (
            {"query": "income", "limit": 101},
            {"query": "income", "limit": 0},
            {"query": "income", "tenant_id": "another"},
            {"query": "x" * 20001},
        ):
            with (
                self.subTest(arguments=list(arguments)),
                self.assertRaises(ToolValidationError),
            ):
                await self.tool.run(arguments)
        with self.assertRaises(ValidationError):
            await self.function(query=" ")
        self.assertEqual([], self.calls)

    async def test_unrelated_capability_retains_nested_request_schema(self):
        async def handler(request, context):
            return CapabilityOutput(summary=request.query)

        executor = CapabilityExecutor(
            [
                CapabilityRegistration(
                    "research_fixture", "Description", SearchInput, handler
                )
            ]
        )
        tool = build_default_function_tool(
            build_business_tools(executor, self.principal)[0]
        )
        self.assertEqual({"request"}, set(tool.parameters["properties"]))
        await tool.run({"request": {"query": "unchanged"}})


if __name__ == "__main__":
    unittest.main()
