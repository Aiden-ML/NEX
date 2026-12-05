"""Actual published chunks, revisions and ACL changes drive keyword retrieval."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.data_platform import preparation
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.processing import TextChunker
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteIndexPublisher,
)
from agentic_rag.retrieval.published import PublishedRetriever


class PublishedRetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = SQLiteDatabase(Path(folder.name) / "retrieval.db")
        self.addCleanup(self.db.close)
        self.data = DataPlatformService(
            SQLiteDataPlatformStore(self.db), SQLiteIndexPublisher(self.db)
        )
        self.owner, self.reader = Principal("one", "alice"), Principal("one", "bob")
        self.source = self.data.register_source(
            self.owner, name="Fixture", kind=SourceKind.FILE
        )
        self.retriever = PublishedRetriever(self.data)

    def publish(self, key, text):
        version, job = self.data.ingest_text(
            self.owner,
            source_id=self.source.id,
            document_key=key,
            name=key + ".md",
            text=text,
        )
        return self.data.process_document(self.owner, version.id, job)

    async def test_ranks_persisted_passages_and_never_returns_private_foreign_or_obsolete_content(
        self,
    ):
        original = self.publish(
            "travel", "出差住宿上限480元，返回后7天报销。RETRIEVAL1201"
        )
        self.publish(
            "unrelated",
            "Engineering private credentials are excluded by actual authorization.",
        )
        request = RetrievalRequest("出差住宿上限与报销期限", limit=5)
        self.assertEqual(
            (), (await self.retriever.search(request, self.reader)).evidence
        )
        self.data.access.grant(
            self.owner, original, self.reader.user_id, AccessRole.READER
        )
        result = await self.retriever.search(request, self.reader)
        self.assertEqual(1, len(result.evidence))
        self.assertIn("480", result.evidence[0].content)
        self.assertEqual(
            original.id, result.evidence[0].metadata["document_version_id"]
        )
        self.assertEqual(
            "bm25_published_chunks", result.evidence[0].metadata["retrieval_method"]
        )
        self.assertEqual(
            (), (await self.retriever.search(request, Principal("two", "bob"))).evidence
        )
        self.data.access.revoke(self.owner, original, self.reader.user_id)
        self.assertEqual(
            (), (await self.retriever.search(request, self.reader)).evidence
        )
        replacement = self.publish(
            "travel", "出差住宿上限600元，返回后5天报销。RETRIEVAL1201-V2"
        )
        updated = await self.retriever.search(request, self.owner)
        self.assertEqual(
            [replacement.id],
            [item.metadata["document_version_id"] for item in updated.evidence],
        )
        self.assertTrue(all("480" not in item.content for item in updated.evidence))
        self.assertIn("600", updated.evidence[0].content)

    async def test_revocation_after_candidate_read_prevents_returning_ranked_evidence(
        self,
    ):
        version = self.publish("travel", "住宿480元，七天报销。")
        self.data.access.grant(
            self.owner, version, self.reader.user_id, AccessRole.READER
        )
        actual = self.data.published_chunks

        def revoke(principal, version_id):
            chunks = actual(principal, version_id)
            self.data.access.revoke(self.owner, version, self.reader.user_id)
            return chunks

        with patch.object(self.data, "published_chunks", side_effect=revoke):
            result = await self.retriever.search(
                RetrievalRequest("住宿报销"), self.reader
            )
        self.assertEqual((), result.evidence)
        self.assertEqual("partial", result.status)

    async def test_published_html_row_includes_period_and_units_under_current_acl(self):
        version, job = self.data.ingest_file(
            self.owner,
            source_id=self.source.id,
            document_key="annual-table",
            name="Annual table",
            content=b"""<table><thead><tr><th>USD thousands</th>
            <th>Year ended March 31</th></tr><tr><th>Metric</th>
            <th>2022</th><th>2021</th></tr></thead><tbody><tr>
            <th>Operating income</th><td>937</td><td>812</td>
            </tr></tbody></table>""",
            content_type="text/html",
        )
        version = self.data.process_document(self.owner, version.id, job)
        request = RetrievalRequest("Operating income", limit=1)
        self.assertEqual(
            (), (await self.retriever.search(request, self.reader)).evidence
        )
        self.data.access.grant(
            self.owner, version, self.reader.user_id, AccessRole.READER
        )
        result = await self.retriever.search(request, self.reader)
        self.assertEqual(1, len(result.evidence))
        passage = result.evidence[0]
        self.assertIn("USD thousands | Year ended March 31", passage.content)
        self.assertIn("Metric | 2022 | 2021", passage.content)
        self.assertIn("Operating income | 937 | 812", passage.content)
        self.assertIn("table_header_start_line", passage.metadata["source_locator"])
        header_hits = await self.retriever.search(
            RetrievalRequest("USD thousands", limit=100), self.reader
        )
        self.assertTrue(header_hits.evidence)
        self.assertFalse(
            any("Operating income" in item.content for item in header_hits.evidence)
        )
        self.data.access.revoke(self.owner, version, self.reader.user_id)
        self.assertEqual(
            (), (await self.retriever.search(request, self.reader)).evidence
        )

    async def test_english_question_words_and_possessives_do_not_retrieve_unrelated_notes(
        self,
    ):
        report = self.publish("financial-results", "Acme 2025 total revenue: 281,724.")
        self.publish("notes", "What was it for? It was in the s section of the notes.")
        results = []
        for company in ("Acme", "Acme's", "Acme’s"):
            result = await self.retriever.search(
                RetrievalRequest(f"What was {company} total revenue for 2025?"),
                self.owner,
            )
            self.assertEqual("success", result.status)
            self.assertEqual(
                [report.id],
                [item.metadata["document_version_id"] for item in result.evidence],
            )
            self.assertIn("281,724", result.evidence[0].content)
            results.append(result.evidence[0].score)
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0], results[2])

    async def test_repeated_header_ranking_exclusion_spans_overlapping_chunks(self):
        self.data = DataPlatformService(
            SQLiteDataPlatformStore(self.db),
            SQLiteIndexPublisher(self.db),
            chunker=TextChunker(max_chars=64, overlap_chars=16),
        )
        header = "USD thousands " + "header padding " * 20
        version, job = self.data.ingest_file(
            self.owner,
            source_id=self.source.id,
            document_key="long-header",
            name="Long table header",
            content=(
                f"<table><thead><tr><th>{header}</th></tr></thead>"
                "<tbody><tr><th>Operating income</th><td>937</td><td>812</td>"
                "</tr></tbody></table>"
            ).encode(),
            content_type="text/html",
        )
        with patch.object(
            preparation, "_table_header_end", wraps=preparation._table_header_end
        ) as locate_header:
            self.data.process_document(self.owner, version.id, job)
        table_sections = [
            call for call in locate_header.call_args_list if call.args[1] == 1
        ]
        self.assertEqual(1, len(table_sections))
        retriever = PublishedRetriever(self.data)
        header_hits = await retriever.search(
            RetrievalRequest("padding", limit=100), self.owner
        )
        self.assertTrue(header_hits.evidence)
        self.assertFalse(any("income" in item.content for item in header_hits.evidence))
        body_hits = await retriever.search(RetrievalRequest("937"), self.owner)
        self.assertTrue(any("937" in item.content for item in body_hits.evidence))

    async def test_english_stop_words_do_not_remove_negation_numbers_or_chinese_terms(
        self,
    ):
        negative = self.publish("negative", "not")
        zero = self.publish("zero", "0")
        chinese = self.publish("chinese", "营收")
        for query, expected in (("not", negative), ("0", zero), ("营收", chinese)):
            result = await self.retriever.search(RetrievalRequest(query), self.owner)
            self.assertEqual(
                [expected.id],
                [item.metadata["document_version_id"] for item in result.evidence],
            )
