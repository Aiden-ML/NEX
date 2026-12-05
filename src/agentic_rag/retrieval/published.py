"""Bounded BM25 retrieval over currently authorized published document chunks."""

import asyncio
import math
import re
from collections import Counter

from agentic_rag.contracts import Evidence, RetrievalResult
from agentic_rag.data_platform.catalog_contracts import CatalogQuery
from agentic_rag.data_platform.contracts import DocumentStatus

# Function words cannot identify a passage. Keep negation, numbers and domain terms.
_ENGLISH_STOP_WORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "our",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    ]
)


def _terms(text):
    """Normalize English possessives/function words and retain numeric/Chinese terms."""
    normalized = re.sub(r"(?<=[a-z0-9])[’']s\b", "", text.lower())
    terms = [
        term
        for term in re.findall(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", normalized)
        if term not in _ENGLISH_STOP_WORDS
    ]
    for phrase in re.findall(r"[\u3400-\u9fff]+", text):
        terms.extend(phrase[index : index + 2] for index in range(len(phrase) - 1))
        if len(phrase) == 1:
            terms.append(phrase)
    return terms


class PublishedRetriever:
    """Retrieve actual published chunks with local ACLs before ranking and again before return.

    This is explicit keyword/BM25 RAG, not embedding similarity. Deployments
    with managed PipesHub retrieval retain that existing retriever instead.
    A request scans at most 100 documents, 2000 chunks and 8 MiB of text; any
    truncation is reported as partial rather than claiming exhaustive search.
    """

    method = "bm25_published_chunks"

    def __init__(self, data):
        self.data = data

    async def search(self, request, principal):
        """Rank the caller's current published collection; filters cannot widen authorization."""
        return await asyncio.to_thread(self._search, request, principal)

    def _search(self, request, principal):
        query = set(_terms(request.query)[:128])
        page = self.data.catalog.documents(
            principal, CatalogQuery(status=DocumentStatus.PUBLISHED, limit=100)
        )
        partial = page.next_after_key is not None or len(_terms(request.query)) > 128
        candidates, consumed = [], 0
        for entry in page.items:
            if len(candidates) >= 2000 or consumed >= 8 * 1024 * 1024:
                partial = True
                break
            try:
                version = self.data.get_chat_reference(principal, entry.id)
                chunks = self.data.published_chunks(principal, version.id)
            except (KeyError, PermissionError):
                partial = True
                continue
            for chunk in chunks:
                size = len(chunk.text.encode("utf-8"))
                if len(candidates) >= 2000 or consumed + size > 8 * 1024 * 1024:
                    partial = True
                    break
                consumed += size
                # Repeated table headers are evidence context, not additional row terms.
                prefix = chunk.metadata.get("table_header_prefix_chars", 0)
                body = (
                    chunk.text[prefix:]
                    if type(prefix) is int and 0 < prefix <= len(chunk.text)
                    else chunk.text
                )
                counts = Counter(_terms(version.name + "\n" + body))
                candidates.append((version, chunk, counts, sum(counts.values())))
        average = sum(row[3] for row in candidates) / max(1, len(candidates))
        frequency = {term: sum(term in row[2] for row in candidates) for term in query}
        ranked = []
        for version, chunk, counts, length in candidates:
            score = 0.0
            for term in query:
                count = counts[term]
                if count:
                    inverse = math.log(
                        1
                        + (len(candidates) - frequency[term] + 0.5)
                        / (frequency[term] + 0.5)
                    )
                    score += (
                        inverse
                        * count
                        * 2.5
                        / (count + 1.5 * (0.25 + 0.75 * length / max(1, average)))
                    )
            if score > 0:
                ranked.append((score, version, chunk))
        ranked.sort(key=lambda row: (-row[0], row[1].id, row[2].ordinal))
        evidence = []
        for score, version, chunk in ranked[: request.limit]:
            try:
                current = self.data.get_chat_reference(principal, version.id)
                if current != version:
                    partial = True
                    continue
            except (KeyError, PermissionError):
                partial = True
                continue
            # Return exactly the persisted passage; bounded excerpts retain their offset.
            text = chunk.text[:8000]
            partial |= len(text) < len(chunk.text)
            evidence.append(
                Evidence(
                    id=chunk.id,
                    title=version.name,
                    content=text,
                    source_url=None,
                    score=score,
                    metadata={
                        **dict(chunk.metadata),
                        "retrieval_method": "bm25_published_chunks",
                        "document_version_id": version.id,
                        "source_id": version.source_id,
                        "chunk_ordinal": chunk.ordinal,
                        "excerpt_start": 0,
                        "excerpt_end": len(text),
                    },
                )
            )
        return RetrievalResult(
            request.query,
            tuple(evidence),
            "partial" if partial else "success",
            "Keyword/BM25 search reached a scan limit or a source changed; results may be incomplete."
            if partial
            else None,
        )
