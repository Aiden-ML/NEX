"""Real persisted ACL checks around an explicitly simulated vector HTTP result."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.qdrant import QdrantIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteIndexPublisher,
)
from agentic_rag.providers.local_research import LocalResearchBackend
from agentic_rag.retrieval.published import PublishedRetriever
from agentic_rag.retrieval.qdrant import QdrantRetriever
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class QdrantRetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = SQLiteDatabase(Path(directory.name) / "vectors.db")
        self.addCleanup(self.database.close)
        self.data = DataPlatformService(
            SQLiteDataPlatformStore(self.database), SQLiteIndexPublisher(self.database)
        )
        self.owner = Principal("one", "alice")
        self.reader = Principal("one", "bob")
        self.source = self.data.register_source(
            self.owner, name="Financial statements", kind=SourceKind.FILE
        )
        self.version = self.publish("income", "Net income | 101,832 | 88,136")
        self.chunk = self.data.published_chunks(self.owner, self.version.id)[0]
        self.calls = []
        owner = self

        class Index:
            def query(self, tenant_id, version_ids, query, *, limit):
                owner.calls.append((tenant_id, tuple(version_ids), query, limit))
                return deepcopy(owner.points)

        self.points = [self.point()]
        self.index = Index()
        self.retriever = QdrantRetriever(self.data, self.index)

    def publish(self, key, text):
        version, job = self.data.ingest_text(
            self.owner,
            source_id=self.source.id,
            document_key=key,
            name=key + ".txt",
            text=text,
        )
        return self.data.process_document(self.owner, version.id, job)

    def point(self):
        return {
            "id": QdrantIndexPublisher._point_id(self.owner.tenant_id, self.chunk.id),
            "score": 0.8,
            "payload": {
                "tenant_id": self.owner.tenant_id,
                "document_version_id": self.version.id,
                "chunk_id": self.chunk.id,
                "ordinal": self.chunk.ordinal,
                "text": "UNTRUSTED REMOTE BODY",
            },
        }

    async def test_acl_precedes_remote_call_and_return_uses_local_content(self):
        request = RetrievalRequest("净利润", filters={"tenant_id": "other"})
        self.assertEqual(
            (), (await self.retriever.search(request, self.reader)).evidence
        )
        self.assertEqual(
            (),
            (
                await self.retriever.search(request, Principal("other", "alice"))
            ).evidence,
        )
        self.assertEqual([], self.calls)
        self.data.access.grant(
            self.owner, self.version, self.reader.user_id, AccessRole.READER
        )
        result = await self.retriever.search(request, self.reader)
        self.assertEqual("success", result.status)
        self.assertEqual(self.chunk.text, result.evidence[0].content)
        self.assertNotIn("UNTRUSTED", str(result))
        self.assertEqual(("one", (self.version.id,), "净利润", 5), self.calls[0])
        self.assertEqual(
            "qdrant_dense", result.evidence[0].metadata["retrieval_method"]
        )

    async def test_revocation_during_remote_query_suppresses_evidence(self):
        self.data.access.grant(
            self.owner, self.version, self.reader.user_id, AccessRole.READER
        )

        def query(*args, **kwargs):
            self.data.access.revoke(self.owner, self.version, self.reader.user_id)
            return self.points

        with patch.object(self.index, "query", side_effect=query):
            result = await self.retriever.search(
                RetrievalRequest("income"), self.reader
            )
        self.assertEqual((), result.evidence)
        self.assertEqual("partial", result.status)

    async def test_forged_foreign_obsolete_or_nonfinite_hits_are_not_returned(self):
        mutations = [
            ("id", "forged-point"),
            ("score", float("nan")),
            ("score", True),
            ("payload.tenant_id", "other"),
            ("payload.document_version_id", "obsolete"),
            ("payload.chunk_id", "unknown"),
            ("payload.ordinal", 99),
        ]
        for field, value in mutations:
            with self.subTest(field=field, value=value):
                point = self.point()
                if field.startswith("payload."):
                    point["payload"][field.split(".")[1]] = value
                else:
                    point[field] = value
                self.points = [point]
                result = await self.retriever.search(
                    RetrievalRequest("income"), self.owner
                )
                self.assertEqual((), result.evidence)
                self.assertEqual("partial", result.status)
        newer = self.publish("income", "Net income | 202,000")
        self.points = [self.point()]
        result = await self.retriever.search(RetrievalRequest("income"), self.owner)
        self.assertEqual((), result.evidence)
        self.assertIn(newer.id, self.calls[-1][1])
        self.assertNotIn(self.version.id, self.calls[-1][1])

    async def test_app_selects_configured_dense_route_and_shares_it_with_local_research(
        self,
    ):
        for configured in (False, True):
            with self.subTest(configured=configured):
                runtime = BusinessRuntime(CapabilityExecutor([]))
                settings = AppSettings(
                    database_path=":memory:",
                    auth_mode="bearer",
                    auth_secret="qdrant-unit-test-secret-with-32-characters",
                    qdrant_url="http://qdrant" if configured else None,
                    embedding_url="http://embedding/v1" if configured else None,
                    embedding_model="bge-m3" if configured else None,
                    embedding_dimension=1024 if configured else None,
                )
                with (
                    patch("agentic_rag.api.app.HttpEmbeddingProvider"),
                    patch(
                        "agentic_rag.api.app.QdrantIndexPublisher",
                        return_value=self.index,
                    ),
                    patch(
                        "agentic_rag.api.app.build_business_runtime",
                        return_value=runtime,
                    ) as build,
                    patch("agentic_rag.api.app.register_local_business") as register,
                ):
                    app = create_app(settings)
                    async with app.router.lifespan_context(app):
                        retriever = build.call_args.kwargs["rag_retriever"]
                        self.assertIsInstance(
                            retriever,
                            QdrantRetriever if configured else PublishedRetriever,
                        )
                        self.assertIs(register.call_args.kwargs["retriever"], retriever)
                        backend = LocalResearchBackend(
                            app.state.platform.data_service,
                            runtime.executor,
                            retriever=retriever,
                        )
                        self.assertIs(retriever, backend.retriever)


if __name__ == "__main__":
    unittest.main()
