"""Dense retrieval from the existing index with local ACL and provenance authority."""

import asyncio
import math
from collections.abc import Mapping

import httpx

from agentic_rag.contracts import Evidence, RetrievalResult
from agentic_rag.data_platform.catalog_contracts import CatalogQuery
from agentic_rag.data_platform.contracts import DocumentStatus
from agentic_rag.data_platform.qdrant import QdrantIndexPublisher
from agentic_rag.retrieval.pipeshub import RetrievalError


class QdrantRetriever:
    """Search only current authorized versions and return persisted local chunks.

    The shared index owns embedding and HTTP clients. Caller filters cannot
    widen its scope. A request checks at most 100 documents, 2000 local chunks
    and 8 MiB of local text; invalid/stale hits produce a partial result.
    """

    method = "qdrant_dense"

    def __init__(self, data, index):
        self.data, self.index = data, index

    async def search(self, request, principal):
        """Run blocking index I/O off-loop; never send a query for a hidden scope."""
        return await asyncio.to_thread(self._search, request, principal)

    def _search(self, request, principal):
        page = self.data.catalog.documents(
            principal, CatalogQuery(status=DocumentStatus.PUBLISHED, limit=100)
        )
        versions, partial = {}, page.next_after_key is not None
        for entry in page.items:
            try:
                versions[entry.id] = self.data.get_chat_reference(principal, entry.id)
            except (KeyError, PermissionError):
                partial = True
        if not versions:
            return self._result(request.query, (), partial)
        try:
            points = self.index.query(
                principal.tenant_id, tuple(versions), request.query, limit=request.limit
            )
        except httpx.TimeoutException as error:
            raise RetrievalError("Vector search timed out", retryable=True) from error
        except httpx.HTTPStatusError as error:
            raise RetrievalError(
                "Vector search request failed",
                retryable=error.response.status_code >= 500,
            ) from error
        except httpx.HTTPError as error:
            raise RetrievalError(
                "Vector search request failed", retryable=True
            ) from error
        except (ValueError, RuntimeError) as error:
            raise RetrievalError(
                "Vector search returned an invalid response"
            ) from error
        evidence, chunks_by_version, seen = [], {}, set()
        count, consumed = 0, 0
        for point in points[: request.limit]:
            if not isinstance(point, Mapping) or not isinstance(
                point.get("payload"), Mapping
            ):
                partial = True
                continue
            payload, score = point["payload"], point.get("score")
            version_id, chunk_id = (
                payload.get("document_version_id"),
                payload.get("chunk_id"),
            )
            if (
                not isinstance(version_id, str)
                or version_id not in versions
                or not isinstance(chunk_id, str)
                or chunk_id in seen
                or payload.get("tenant_id") != principal.tenant_id
                or type(score) not in (int, float)
                or not math.isfinite(score)
                or point.get("id")
                != QdrantIndexPublisher._point_id(principal.tenant_id, chunk_id)
            ):
                partial = True
                continue
            version = versions[version_id]
            try:
                if self.data.get_chat_reference(principal, version_id) != version:
                    partial = True
                    continue
                if version_id not in chunks_by_version:
                    chunks = {}
                    for chunk in self.data.published_chunks(principal, version_id):
                        size = len(chunk.text.encode("utf-8"))
                        if count >= 2000 or consumed + size > 8 * 1024 * 1024:
                            partial = True
                            break
                        count += 1
                        consumed += size
                        chunks[chunk.id] = chunk
                    chunks_by_version[version_id] = chunks
                chunk = chunks_by_version[version_id].get(chunk_id)
                if (
                    chunk is None
                    or type(payload.get("ordinal")) is not int
                    or payload["ordinal"] != chunk.ordinal
                ):
                    partial = True
                    continue
                if self.data.get_chat_reference(principal, version_id) != version:
                    partial = True
                    continue
            except (KeyError, PermissionError):
                partial = True
                continue
            text = chunk.text[:8000]
            partial |= len(text) < len(chunk.text)
            seen.add(chunk_id)
            evidence.append(
                Evidence(
                    chunk.id,
                    version.name,
                    text,
                    score=float(score),
                    metadata={
                        **dict(chunk.metadata),
                        "retrieval_method": self.method,
                        "document_version_id": version.id,
                        "source_id": version.source_id,
                        "chunk_ordinal": chunk.ordinal,
                        "excerpt_start": 0,
                        "excerpt_end": len(text),
                    },
                )
            )
        return self._result(request.query, tuple(evidence), partial)

    @staticmethod
    def _result(query, evidence, partial):
        return RetrievalResult(
            query,
            evidence,
            "partial" if partial else "success",
            "Vector search reached a limit or a source/result changed; results may be incomplete."
            if partial
            else None,
        )
