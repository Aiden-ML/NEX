"""Qdrant vector-index adapter and embedding-provider boundary.

The data-processing service only knows the :class:`IndexPublisher` protocol.
This module keeps vector-store HTTP, embedding-provider validation, tenant
payloads and point-id generation behind a replaceable production adapter.
Embedding configuration is explicit: the API will not silently use a fake
embedding model in production.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
import uuid
from collections.abc import Iterable, Sequence
from typing import Any, Protocol

import httpx

from agentic_rag.data_platform.contracts import Chunk, DocumentVersion
from agentic_rag.data_platform.processing import IndexPublisher

LOGGER = logging.getLogger(__name__)


class EmbeddingProvider(Protocol):
    """Create one vector per input text using a configured model service."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HttpEmbeddingProvider:
    """Call an OpenAI-compatible embeddings endpoint.

    The endpoint must return ``data[].embedding`` and may return results in
    any order when each item includes its standard ``index`` field. The
    provider validates count and vector dimension before returning vectors.
    """

    def __init__(
        self,
        endpoint: str,
        model: str,
        *,
        dimension: int,
        api_key: str | None = None,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not endpoint.strip() or not model.strip():
            raise ValueError("embedding endpoint and model are required")
        if dimension <= 0:
            raise ValueError("embedding dimension must be positive")
        self._dimension = dimension
        self._client = client or httpx.Client(
            base_url=f"{endpoint.rstrip('/')}/",
            timeout=timeout,
            headers={"Authorization": f"Bearer {api_key}"} if api_key else None,
        )
        self._model = model
        self._owns_client = client is None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        response = self._client.post(
            "embeddings",
            json={"input": list(texts), "model": self._model},
        )
        response.raise_for_status()
        items = response.json().get("data")
        if not isinstance(items, list) or len(items) != len(texts):
            raise RuntimeError("embedding response count does not match request")
        ordered = sorted(items, key=lambda item: item.get("index", 0))
        vectors = [item.get("embedding") for item in ordered]
        if any(not isinstance(vector, list) for vector in vectors):
            raise RuntimeError("embedding response contains an invalid vector")
        if any(len(vector) != self._dimension for vector in vectors):
            raise RuntimeError(
                "embedding vector dimension does not match configuration"
            )
        return [[float(value) for value in vector] for vector in vectors]

    def close(self) -> None:
        """Close the HTTP client when this provider owns it."""

        if self._owns_client:
            self._client.close()


class QdrantIndexPublisher(IndexPublisher):
    """Publish tenant-scoped chunks to a Qdrant collection over REST."""

    _POINT_NAMESPACE = uuid.UUID("5f2f8f7a-0a8a-4df6-9de1-f8b5be3eb9f3")

    def __init__(
        self,
        endpoint: str,
        collection: str,
        embedder: EmbeddingProvider,
        *,
        dimension: int,
        api_key: str | None = None,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
        startup_retries: int = 5,
        startup_retry_delay_seconds: float = 1.0,
    ) -> None:
        if not endpoint.strip() or not collection.strip():
            raise ValueError("Qdrant endpoint and collection are required")
        if dimension <= 0:
            raise ValueError("Qdrant vector dimension must be positive")
        if startup_retries < 0:
            raise ValueError("startup_retries must not be negative")
        if startup_retry_delay_seconds < 0:
            raise ValueError("startup_retry_delay_seconds must not be negative")
        self._collection = collection
        self._dimension = dimension
        self._embedder = embedder
        self._startup_retries = startup_retries
        self._startup_retry_delay_seconds = startup_retry_delay_seconds
        self._client = client or httpx.Client(
            base_url=endpoint.rstrip("/"),
            timeout=timeout,
            headers={"api-key": api_key} if api_key else None,
        )
        self._owns_client = client is None
        self._ensure_collection()

    def publish(
        self,
        tenant_id: str,
        version: DocumentVersion,
        chunks: Iterable[Chunk],
    ) -> None:
        """Embed document title plus passage while retaining the original body payload.

        Existing points require normal republication/rebuild to use this input;
        publication never edits local chunk text or historical document versions.
        """

        if tenant_id != version.tenant_id:
            raise PermissionError("cannot publish another tenant's version")
        chunk_list = list(chunks)
        vectors = self._embedder.embed(
            [version.name + "\n" + chunk.text for chunk in chunk_list]
        )
        if len(vectors) != len(chunk_list):
            raise RuntimeError("embedding count does not match chunk count")
        self._delete_filter(tenant_id, version.id)
        if not chunk_list:
            return
        points = [
            {
                "id": self._point_id(tenant_id, chunk.id),
                "vector": vector,
                "payload": {
                    "tenant_id": tenant_id,
                    "document_version_id": version.id,
                    "chunk_id": chunk.id,
                    "ordinal": chunk.ordinal,
                    "text": chunk.text,
                    "embedding_input": "document_title_and_chunk_v1",
                    "metadata": dict(chunk.metadata),
                },
            }
            for chunk, vector in zip(chunk_list, vectors, strict=True)
        ]
        self._request(
            "PUT",
            f"/collections/{self._collection}/points?wait=true",
            {"points": points},
        )

    def delete(self, tenant_id: str, version: DocumentVersion) -> None:
        """Delete only the requested tenant/version slice from Qdrant."""

        if tenant_id != version.tenant_id:
            raise PermissionError("cannot delete another tenant's version")
        self._delete_filter(tenant_id, version.id)

    def query(
        self, tenant_id: str, version_ids: Sequence[str], query: str, *, limit: int
    ) -> list[dict[str, Any]]:
        """Rank only host-authorized versions with the publication embedding model.

        The caller must derive version_ids from current ACLs and recheck every
        returned point locally. Returned payloads are untrusted index metadata.
        No query is sent for an empty scope. HTTP and malformed-response errors
        propagate to the retriever; this method never falls back across tenants.
        """
        if not tenant_id or not query.strip() or not 1 <= limit <= 100:
            raise ValueError("Invalid scoped vector query")
        if not version_ids:
            return []
        if len(version_ids) > 100 or any(
            not isinstance(value, str) or not value for value in version_ids
        ):
            raise ValueError("Invalid vector version scope")
        vectors = self._embedder.embed([query])
        if (
            len(vectors) != 1
            or len(vectors[0]) != self._dimension
            or any(not math.isfinite(value) for value in vectors[0])
        ):
            raise RuntimeError("Invalid query embedding")
        response = self._client.post(
            f"/collections/{self._collection}/points/query",
            json={
                "query": vectors[0],
                "filter": {
                    "must": [
                        {"key": "tenant_id", "match": {"value": tenant_id}},
                        {
                            "key": "document_version_id",
                            "match": {"any": list(version_ids)},
                        },
                    ]
                },
                "limit": limit,
                "with_payload": True,
                "with_vector": False,
            },
        )
        response.raise_for_status()
        if len(response.content) > 2 * 1024 * 1024:
            raise RuntimeError("Vector query response exceeded its bound")
        payload = response.json()
        result = payload.get("result") if isinstance(payload, dict) else None
        points = result.get("points") if isinstance(result, dict) else None
        if not isinstance(points, list) or len(points) > limit:
            raise RuntimeError("Invalid vector query response")
        return points

    def close(self) -> None:
        """Close the publisher HTTP client and its owned embedder if possible."""

        if self._owns_client:
            self._client.close()
        close = getattr(self._embedder, "close", None)
        if close is not None:
            close()

    def is_ready(self) -> bool:
        """Return whether the configured collection is reachable and present."""

        try:
            response = self._client.get(
                f"/collections/{self._collection}",
                timeout=5.0,
            )
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    def _ensure_collection(self) -> None:
        for attempt in range(self._startup_retries + 1):
            try:
                response = self._client.get(f"/collections/{self._collection}")
                if response.status_code == 200:
                    return
                if response.status_code != 404:
                    response.raise_for_status()
                self._request(
                    "PUT",
                    f"/collections/{self._collection}",
                    {"vectors": {"size": self._dimension, "distance": "Cosine"}},
                )
                return
            except httpx.TransportError as exc:
                self._retry_startup(attempt, exc)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500:
                    raise
                self._retry_startup(attempt, exc)

    def _retry_startup(self, attempt: int, error: Exception) -> None:
        if attempt >= self._startup_retries:
            raise error
        LOGGER.warning(
            "Qdrant is not ready; retrying collection initialization (%d/%d)",
            attempt + 1,
            self._startup_retries,
        )
        time.sleep(self._startup_retry_delay_seconds)

    def _delete_filter(self, tenant_id: str, version_id: str) -> None:
        self._request(
            "POST",
            f"/collections/{self._collection}/points/delete?wait=true",
            {
                "filter": {
                    "must": [
                        {"key": "tenant_id", "match": {"value": tenant_id}},
                        {
                            "key": "document_version_id",
                            "match": {"value": version_id},
                        },
                    ]
                }
            },
        )

    def _request(self, method: str, path: str, payload: dict[str, Any]) -> None:
        response = self._client.request(method, path, json=payload)
        response.raise_for_status()

    @classmethod
    def _point_id(cls, tenant_id: str, chunk_id: str) -> str:
        digest = hashlib.sha256(f"{tenant_id}:{chunk_id}".encode()).hexdigest()
        return str(uuid.uuid5(cls._POINT_NAMESPACE, digest))
