"""Verify the native PipesHub wire contract and task-specific research routing."""

import unittest

import httpx

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.research import register_research_capabilities
from agentic_rag.contracts import Principal
from agentic_rag.providers.pipeshub import PipesHubResearchClient


def answer_payload(*, title="Company 2025 Annual Report", citations=True, status=None):
    message = {
        "messageType": "bot_response",
        "content": "Findings with sources [1]",
        "citations": [
            {
                "citationId": {
                    "_id": "citation-1",
                    "content": "Revenue and business discussion",
                    "metadata": {
                        "recordName": title,
                        "webUrl": "https://example.com/report",
                        "pageNum": [5],
                    },
                }
            }
        ]
        if citations
        else [],
    }
    if status:
        message["status"] = status
    return {"conversation": {"_id": "conversation-1", "messages": [message]}}


class ResearchCapabilitiesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.payload = answer_payload()
        self.status = 201

        async def respond(request):
            self.calls.append(request)
            return httpx.Response(self.status, json=self.payload)

        self.http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.client = PipesHubResearchClient(
            "https://pipeshub.example", client=self.http
        )
        self.executor = CapabilityExecutor(register_research_capabilities(self.client))
        self.principal = Principal("tenant", "user", "upstream-user-token")

    async def asyncTearDown(self):
        await self.http.aclose()

    async def test_native_deep_search_flags_and_populated_citations(self):
        result = await self.executor.execute(
            "deep_search",
            {"query": "market changes", "scope": "web"},
            self.principal,
            run_id="correlation-1",
        )
        import json

        request = self.calls[0]
        body = json.loads(request.content)
        self.assertEqual(
            str(request.url), "https://pipeshub.example/api/v1/conversations/create"
        )
        self.assertEqual(body["chatMode"], "agent")
        self.assertEqual(
            body["agentCapabilities"],
            {
                "internalSearch": False,
                "webSearch": True,
                "deepSearch": True,
            },
        )
        self.assertEqual(request.headers["Authorization"], "Bearer upstream-user-token")
        self.assertEqual(request.headers["X-Request-ID"], "correlation-1")
        self.assertEqual(result.output.evidence[0].metadata["pageNum"], [5])
        self.assertEqual(result.output.status, "success")

    async def test_distinct_business_inputs_reach_native_research(self):
        cases = (
            ("research", {"topic": "Topic", "questions": ["Question"]}, "Question"),
            (
                "industry_research",
                {"industry": "EV", "region": "China", "period": "2025"},
                "China",
            ),
            (
                "competitor_analysis",
                {"company": "A", "competitors": ["B"], "dimensions": ["产品"]},
                "产品",
            ),
        )
        for name, arguments, expected_text in cases:
            result = await self.executor.execute(name, arguments, self.principal)
            self.assertEqual(result.output.structured_data["provider"], "pipeshub")
            self.assertIn(expected_text, self.calls[-1].content.decode())

    async def test_annual_report_uses_internal_scope_and_verifies_requested_year(self):
        import json

        arguments = {"company": "Company", "year": 2025, "record_ids": ["a" * 24]}
        result = await self.executor.execute(
            "annual_report_analysis", arguments, self.principal
        )
        body = json.loads(self.calls[-1].content)
        self.assertEqual(body["recordIds"], ["a" * 24])
        self.assertFalse(body["agentCapabilities"]["webSearch"])
        self.assertIn("knowledgegraph__fetch_record", body["query"])
        self.assertIn("子节点不在本次授权范围内", body["query"])
        self.assertEqual(result.output.status, "success")
        self.payload = answer_payload(title="Company 2024 Annual Report")
        result = await self.executor.execute(
            "annual_report_analysis", arguments, self.principal
        )
        self.assertEqual(result.output.status, "partial")
        self.assertIn("requested annual-report year", result.output.warnings[-1])

    async def test_unresolved_citations_and_stopped_analysis_are_partial(self):
        for payload in (
            answer_payload(citations=False),
            answer_payload(status="stopped"),
        ):
            self.payload = payload
            result = await self.executor.execute(
                "deep_search", {"query": "test"}, self.principal
            )
            self.assertEqual(result.output.status, "partial")
            self.assertTrue(result.output.warnings)

    async def test_annual_report_scopes_native_graph_uuid_without_storage_ids(self):
        import json

        record_id = "0266e311-2880-470f-a830-48d4f0b77bfe"
        await self.executor.execute(
            "annual_report_analysis",
            {"company": "Company", "year": 2025, "record_ids": [record_id]},
            self.principal,
        )
        body = json.loads(self.calls[-1].content)
        self.assertEqual(body["filters"], {"recordsExact": [record_id]})
        self.assertNotIn("recordIds", body)

    async def test_invalid_report_record_id_is_rejected_before_network(self):
        with self.assertRaises(CapabilityError) as raised:
            await self.executor.execute(
                "annual_report_analysis",
                {"company": "Company", "year": 2025, "record_ids": ["bad-id"]},
                self.principal,
            )
        self.assertEqual(raised.exception.code, "invalid_input")
        self.assertFalse(self.calls)

    async def test_native_failed_tools_are_partial_and_raw_payloads_stay_private(self):
        for status in ("failed", "running", "unknown"):
            self.payload = answer_payload()
            self.payload["conversation"]["messages"][0]["parts"] = [
                {
                    "type": "tool_call",
                    "toolName": "dynamic__fetch_url",
                    "status": status,
                    "runId": "native-run",
                    "toolCallId": "native-call",
                    "args": "private-token",
                    "resultPreview": "private-provider-error",
                }
            ]
            result = await self.executor.execute(
                "deep_search", {"query": "test"}, self.principal
            )
            self.assertEqual(result.output.status, "partial")
            self.assertEqual(result.trace.status, "partial")
            self.assertTrue(result.output.evidence)
            tool = result.output.structured_data["upstream_tools"][0]
            self.assertEqual(tool["status"], status)
            self.assertEqual(tool["run_id"], "native-run")
            self.assertNotIn("private-token", str(result.output))
            self.assertNotIn("private-provider-error", str(result.output))

    async def test_completed_native_tool_retains_correlation(self):
        self.payload["conversation"]["messages"][0]["parts"] = [
            {"type": "text", "content": "reasoning"},
            {"type": "tool_call", "toolName": "search", "status": "completed"},
        ]
        result = await self.executor.execute(
            "deep_search", {"query": "test"}, self.principal
        )
        self.assertEqual(result.output.status, "success")
        self.assertEqual(
            result.output.structured_data["upstream_tools"],
            [{"tool_name": "search", "status": "completed"}],
        )

    async def test_explicit_text_page_marker_recovers_missing_native_page(self):
        self.payload["conversation"]["messages"][0]["citations"][0]["citationId"][
            "content"
        ] = "[[PDF_PAGE:12]] 营业收入为报告期披露数据。"
        self.payload["conversation"]["messages"][0]["citations"][0]["citationId"][
            "metadata"
        ]["pageNum"] = [None]
        result = await self.executor.execute(
            "deep_search", {"query": "test"}, self.principal
        )
        self.assertEqual(result.output.evidence[0].metadata["pageNum"], [12])
        self.assertEqual(
            result.output.evidence[0].metadata["page_reference_source"],
            "content_marker",
        )

    async def test_annual_report_missing_page_is_partial_and_native_page_wins(self):
        citation = self.payload["conversation"]["messages"][0]["citations"][0][
            "citationId"
        ]
        arguments = {"company": "Company", "year": 2025}
        for pages in ([None], [], [0], [True], None):
            citation["metadata"]["pageNum"] = pages
            result = await self.executor.execute(
                "annual_report_analysis", arguments, self.principal
            )
            self.assertEqual(result.output.status, "partial")
            self.assertIn("no page reference", result.output.warnings[-1])
        citation["content"] = "[[PDF_PAGE:12]] source text"
        citation["metadata"]["pageNum"] = [5]
        result = await self.executor.execute(
            "annual_report_analysis", arguments, self.principal
        )
        self.assertEqual(result.output.status, "success")
        self.assertEqual(result.output.evidence[0].metadata["pageNum"], [5])
        self.assertNotIn("page_reference_source", result.output.evidence[0].metadata)

    async def test_invalid_page_markers_do_not_turn_into_page_locations(self):
        citation = self.payload["conversation"]["messages"][0]["citations"][0][
            "citationId"
        ]
        citation["metadata"]["pageNum"] = [None]
        for content in (
            "[[PDF_PAGE:0]] source",
            "[[PDF_PAGE:9999999]] source",
            "[[PDF_PAGE:-1]] source",
        ):
            citation["content"] = content
            result = await self.executor.execute(
                "annual_report_analysis",
                {"company": "Company", "year": 2025},
                self.principal,
            )
            self.assertEqual(result.output.status, "partial")
            self.assertEqual(result.output.evidence[0].metadata["pageNum"], [None])

    async def test_file_listing_metadata_does_not_require_a_document_page(self):
        import copy

        refs = self.payload["conversation"]["messages"][0]["citations"]
        listing = copy.deepcopy(refs[0])
        listing["citationId"]["_id"] = "listed-file"
        listing["citationId"]["content"] = "Uploaded At: 2026-11-27; Extension: pdf"
        listing["citationId"]["metadata"].update(
            {"blockType": "listed_facts", "pageNum": [None]}
        )
        refs.append(listing)
        result = await self.executor.execute(
            "annual_report_analysis",
            {"company": "Company", "year": 2025},
            self.principal,
        )
        self.assertEqual(result.output.status, "success")
        self.assertEqual(len(result.output.evidence), 2)
        self.assertEqual(
            result.output.evidence[1].metadata["blockType"], "listed_facts"
        )
        refs.pop(0)
        result = await self.executor.execute(
            "annual_report_analysis",
            {"company": "Company", "year": 2025},
            self.principal,
        )
        self.assertEqual(result.output.status, "partial")
        self.assertIn("No annual-report source passages", result.output.warnings[0])

    async def test_rejection_and_invalid_answers_do_not_leak_provider_response(self):
        for status, payload, expected_code in (
            (403, {"error": "private-token"}, "upstream_access_denied"),
            (201, {"private-token": "bad"}, "invalid_response"),
        ):
            self.status, self.payload = status, payload
            with self.assertRaises(CapabilityError) as raised:
                await self.executor.execute(
                    "deep_search", {"query": "test"}, self.principal
                )
            self.assertEqual(raised.exception.code, expected_code)
            self.assertNotIn("private-token", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
