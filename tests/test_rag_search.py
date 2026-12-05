import unittest

from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.retrieval.pipeshub import PipesHubRetriever
from agentic_rag.tools.rag_search import build_rag_search_tool


class FakeResponse:
    status_code = 200

    def json(self):
        return {
            "chunks": [
                {
                    "id": "vr-1:0",
                    "text": "差旅报销需附发票。",
                    "score": 0.91,
                    "record": {"recordId": "doc-1", "name": "报销制度"},
                    "citation": {
                        "url": "https://kb.example/doc-1",
                        "recordUrl": "https://kb.example/doc-1",
                        "pageNum": [1],
                        "blockIndex": 0,
                    },
                }
            ]
        }


class LegacySearchResponse:
    status_code = 200

    def json(self):
        return {
            "searchResponse": {
                "status": "success",
                "searchResults": [
                    {
                        "recordId": "doc-1",
                        "recordName": "报销制度",
                        "content": "差旅报销需附发票。",
                        "link": "https://kb.example/doc-1",
                        "score": 0.91,
                    }
                ],
            }
        }


class FakeClient:
    def __init__(self, response=FakeResponse):
        self.calls = []
        self.response = response

    async def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response()


class RagSearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_adapter_normalizes_pipeshub_response(self):
        client = FakeClient()
        retriever = PipesHubRetriever("https://pipeshub.example", client=client)
        result = await retriever.search(
            RetrievalRequest("报销制度"), Principal("tenant-1", "user-1", "token")
        )

        self.assertEqual(result.evidence[0].id, "vr-1:0")
        self.assertEqual(result.evidence[0].title, "报销制度")
        self.assertEqual(client.calls[0][0], "https://pipeshub.example/api/v1/retrieve")
        self.assertEqual(client.calls[0][1]["headers"]["X-Tenant-ID"], "tenant-1")

    async def test_adapter_supports_legacy_search_path_explicitly(self):
        client = FakeClient(LegacySearchResponse)
        retriever = PipesHubRetriever(
            "https://pipeshub.example", search_path="/api/v1/search", client=client
        )
        result = await retriever.search(
            RetrievalRequest("报销制度"), Principal("tenant-1", "user-1", "token")
        )

        self.assertEqual(result.evidence[0].content, "差旅报销需附发票。")
        self.assertEqual(client.calls[0][0], "https://pipeshub.example/api/v1/search")

    async def test_tool_binds_principal_and_records_trace(self):
        client = FakeClient()
        retriever = PipesHubRetriever("https://pipeshub.example", client=client)
        traces = []
        tool = build_rag_search_tool(
            retriever, Principal("tenant-1", "user-1"), trace_sink=traces.append
        )

        response = await tool("报销制度", 3)

        self.assertEqual(response["evidence"][0]["id"], "vr-1:0")
        self.assertEqual(traces[0].evidence_ids, ("vr-1:0",))
        self.assertEqual(client.calls[0][1]["json"]["limit"], 3)


if __name__ == "__main__":
    unittest.main()
