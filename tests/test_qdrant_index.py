import json
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch

import httpx

from agentic_rag.data_platform.contracts import Chunk, DocumentStatus, DocumentVersion
from agentic_rag.data_platform.qdrant import HttpEmbeddingProvider, QdrantIndexPublisher


class StaticEmbedder:
    def embed(self, texts):
        return [
            [float(index + 1), float(len(text))] for index, text in enumerate(texts)
        ]


class QdrantIndexTests(unittest.TestCase):
    def test_document_title_enters_embedding_only_and_query_remains_unchanged(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"result": {"points": []}}, request=request)

        embedder = Mock(wraps=StaticEmbedder())
        client = httpx.Client(
            base_url="http://qdrant", transport=httpx.MockTransport(handler)
        )
        publisher = QdrantIndexPublisher(
            "http://qdrant", "chunks", embedder, dimension=2, client=client
        )
        version = DocumentVersion(
            id="v",
            tenant_id="tenant",
            source_id="source",
            raw_object_id="raw",
            document_key="key",
            version=1,
            name="Company FY2025",
            content_type="text/plain",
        )
        chunk = Chunk("chunk", "tenant", "v", 0, "Net income | 101,832", {})
        publisher.publish("tenant", version, [chunk])
        embedder.embed.assert_called_once_with(["Company FY2025\nNet income | 101,832"])
        payload = json.loads(requests[-1].content)["points"][0]["payload"]
        self.assertEqual(chunk.text, payload["text"])
        self.assertEqual("document_title_and_chunk_v1", payload["embedding_input"])
        publisher.query("tenant", ("v",), "净利润", limit=10)
        self.assertEqual(["净利润"], embedder.embed.call_args.args[0])

    def test_query_uses_same_embedder_and_explicit_tenant_version_filter(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"result": {"points": []}}, request=request)

        client = httpx.Client(
            base_url="http://qdrant", transport=httpx.MockTransport(handler)
        )
        publisher = QdrantIndexPublisher(
            "http://qdrant", "chunks", StaticEmbedder(), dimension=2, client=client
        )
        self.assertEqual([], publisher.query("tenant", (), "income", limit=5))
        self.assertEqual(1, len(requests))
        self.assertEqual([], publisher.query("tenant", ("version",), "income", limit=5))
        request = requests[-1]
        self.assertEqual("/collections/chunks/points/query", request.url.path)
        body = json.loads(request.content)
        self.assertEqual([1.0, 6.0], body["query"])
        self.assertEqual(
            {
                "must": [
                    {"key": "tenant_id", "match": {"value": "tenant"}},
                    {"key": "document_version_id", "match": {"any": ["version"]}},
                ]
            },
            body["filter"],
        )
        self.assertFalse(body["with_vector"])
        self.assertTrue(body["with_payload"])

    def test_query_rejects_malformed_remote_results(self):
        for payload in (
            {"result": []},
            {"result": {"points": None}},
            {"result": {"points": [{}, {}]}},
        ):
            with self.subTest(payload=payload):
                client = httpx.Client(
                    base_url="http://qdrant",
                    transport=httpx.MockTransport(
                        lambda request, payload=payload: httpx.Response(
                            200, json=payload, request=request
                        )
                    ),
                )
                publisher = QdrantIndexPublisher(
                    "http://qdrant",
                    "chunks",
                    StaticEmbedder(),
                    dimension=2,
                    client=client,
                )
                with self.assertRaisesRegex(
                    RuntimeError, "Invalid vector query response"
                ):
                    publisher.query("tenant", ("version",), "income", limit=1)

    def test_qdrant_startup_retries_transient_server_error(self):
        responses = [503, 200]

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(responses.pop(0), request=request)

        client = httpx.Client(
            base_url="http://qdrant",
            transport=httpx.MockTransport(handler),
        )
        with patch("agentic_rag.data_platform.qdrant.time.sleep") as sleep:
            publisher = QdrantIndexPublisher(
                "http://qdrant",
                "chunks",
                StaticEmbedder(),
                dimension=2,
                client=client,
                startup_retries=1,
                startup_retry_delay_seconds=0,
            )

        sleep.assert_called_once_with(0)
        publisher.close()

    def test_qdrant_readiness_checks_collection(self):
        responses = [200, 200, 503]

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(responses.pop(0), request=request)

        client = httpx.Client(
            base_url="http://qdrant",
            transport=httpx.MockTransport(handler),
        )
        publisher = QdrantIndexPublisher(
            "http://qdrant",
            "chunks",
            StaticEmbedder(),
            dimension=2,
            client=client,
        )

        self.assertTrue(publisher.is_ready())
        self.assertFalse(publisher.is_ready())
        publisher.close()

    def test_embedding_provider_preserves_base_path_and_orders_results(self):
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.path, "/v1/embeddings")
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 1, "embedding": [2, 3]},
                        {"index": 0, "embedding": [1, 2]},
                    ]
                },
                request=request,
            )

        client = httpx.Client(
            base_url="http://embedding/v1/",
            transport=httpx.MockTransport(handler),
        )
        provider = HttpEmbeddingProvider(
            "http://embedding/v1",
            "embedding-model",
            dimension=2,
            client=client,
        )

        self.assertEqual(provider.embed(["first", "second"]), [[1.0, 2.0], [2.0, 3.0]])
        provider.close()

    def test_publish_replaces_tenant_version_and_preserves_payload(self):
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.method == "GET":
                return httpx.Response(404, request=request)
            return httpx.Response(
                200, json={"result": {"status": "ok"}}, request=request
            )

        client = httpx.Client(
            base_url="http://qdrant",
            transport=httpx.MockTransport(handler),
        )
        publisher = QdrantIndexPublisher(
            "http://qdrant",
            "chunks",
            StaticEmbedder(),
            dimension=2,
            client=client,
        )
        version = DocumentVersion(
            id="version-1",
            tenant_id="tenant-a",
            source_id="source-1",
            raw_object_id="raw-1",
            document_key="doc-1",
            version=1,
            name="Document",
            content_type="text/plain",
            cleaned_text="hello world",
            status=DocumentStatus.PUBLISHED,
            created_at=datetime.now(UTC),
        )
        chunk = Chunk("chunk-1", "tenant-a", "version-1", 0, "hello", {"page": 1})

        publisher.publish("tenant-a", version, [chunk])

        self.assertEqual(
            [request.method for request in requests], ["GET", "PUT", "POST", "PUT"]
        )
        upsert = json.loads(requests[-1].content)
        self.assertEqual(upsert["points"][0]["payload"]["tenant_id"], "tenant-a")
        self.assertEqual(
            upsert["points"][0]["payload"]["document_version_id"], "version-1"
        )
        self.assertEqual(upsert["points"][0]["vector"], [1.0, 14.0])
        publisher.close()

    def test_cross_tenant_publish_is_rejected_before_http(self):
        client = httpx.Client(
            base_url="http://qdrant",
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, request=request)
            ),
        )
        publisher = QdrantIndexPublisher(
            "http://qdrant",
            "chunks",
            StaticEmbedder(),
            dimension=2,
            client=client,
        )
        version = DocumentVersion(
            id="version-1",
            tenant_id="tenant-a",
            source_id="source-1",
            raw_object_id="raw-1",
            document_key="doc-1",
            version=1,
            name="Document",
            content_type="text/plain",
        )

        with self.assertRaises(PermissionError):
            publisher.delete("tenant-b", version)
        publisher.close()


if __name__ == "__main__":
    unittest.main()
