"""HTTP adapter for the PipesHub semantic-search API."""

from collections.abc import Mapping
from typing import Any, Protocol

import httpx

from agentic_rag.contracts import (
    Evidence,
    Principal,
    RetrievalRequest,
    RetrievalResult,
)


class _AsyncClient(Protocol):
    async def post(self, url: str, **kwargs: Any) -> httpx.Response: ...


class RetrievalError(RuntimeError):
    """Upstream retrieval failure with a retryability hint."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class PipesHubRetriever:
    """Translate the platform contract to PipesHub's developer RAG endpoint.

    ``/api/v1/retrieve`` is the stateless PipesHub endpoint intended for
    application-owned RAG and agents.  ``search_path`` remains available for
    compatibility with older deployments, but it should only be used when the
    deployment explicitly exposes the legacy search response contract.
    """

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        retrieve_path: str = "/api/v1/retrieve",
        search_path: str | None = None,
        client: _AsyncClient | None = None,
        timeout: float = 30.0,
    ) -> None:
        endpoint_path = search_path if search_path is not None else retrieve_path
        self._url = f"{base_url.rstrip('/')}/{endpoint_path.lstrip('/')}"
        self._token = token
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout)

    async def close(self) -> None:
        """Release the adapter-owned HTTP client; injected clients remain caller-owned."""

        if self._owns_client:
            await self._client.aclose()

    async def search(
        self, request: RetrievalRequest, principal: Principal
    ) -> RetrievalResult:
        """Execute a permission-aware search and normalize its response."""

        headers = {"X-Tenant-ID": principal.tenant_id, "X-User-ID": principal.user_id}
        if self._token or principal.token:
            headers["Authorization"] = f"Bearer {self._token or principal.token}"
        payload: dict[str, Any] = {
            "query": request.query,
            "limit": request.limit,
            "rewriteQuery": request.rewrite_query,
        }
        if request.filters:
            payload["filters"] = dict(request.filters)

        try:
            response = await self._client.post(self._url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise RetrievalError("PipesHub search timed out", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise RetrievalError(
                "PipesHub search request failed", retryable=True
            ) from exc

        if response.status_code >= 500:
            raise RetrievalError(
                f"PipesHub search failed with HTTP {response.status_code}",
                retryable=True,
            )
        if response.status_code >= 400:
            raise RetrievalError(
                f"PipesHub search rejected the request with HTTP {response.status_code}"
            )

        return self._normalize(request.query, response.json())

    @staticmethod
    def _normalize(query: str, payload: Mapping[str, Any]) -> RetrievalResult:
        chunks = payload.get("chunks")
        if isinstance(chunks, list):
            evidence = tuple(
                item
                for raw_item in chunks
                if isinstance(raw_item, Mapping)
                for item in [_to_retrieve_evidence(raw_item)]
                if item is not None
            )
            return RetrievalResult(
                query=query,
                evidence=evidence,
                status="partial" if payload.get("incomplete") else "success",
                message=_optional_string(payload.get("message")),
            )

        search_response = payload.get("searchResponse", payload)
        if not isinstance(search_response, Mapping):
            raise RetrievalError("PipesHub returned an invalid search response")

        raw_results = search_response.get(
            "searchResults", search_response.get("records", [])
        )
        if not isinstance(raw_results, list):
            raise RetrievalError("PipesHub returned invalid search results")

        evidence = tuple(
            item
            for raw_item in raw_results
            if isinstance(raw_item, Mapping)
            for item in [_to_evidence(raw_item)]
            if item is not None
        )
        return RetrievalResult(
            query=query,
            evidence=evidence,
            status=str(search_response.get("status", "success")),
            message=_optional_string(search_response.get("message")),
        )


def _to_retrieve_evidence(item: Mapping[str, Any]) -> Evidence | None:
    """Normalize one PipesHub retrieve chunk without losing citation data."""

    content = _first_string(item, "text", "content", "snippet", "chunk")
    if not content:
        return None

    record = item.get("record")
    record = record if isinstance(record, Mapping) else {}
    citation = item.get("citation")
    citation = citation if isinstance(citation, Mapping) else {}
    evidence_id = _first_string(item, "id", "chunkId", "recordId")
    if not evidence_id:
        evidence_id = _first_string(record, "recordId", "id") or content[:64]
    title = _first_string(record, "name", "recordName", "title") or "未命名来源"
    source_url = _first_string(citation, "url", "recordUrl")
    score = item.get("score", item.get("relevanceScore"))
    return Evidence(
        id=evidence_id,
        title=title,
        content=content,
        source_url=source_url,
        score=float(score) if isinstance(score, (float, int)) else None,
        metadata=dict(item),
    )


def _to_evidence(item: Mapping[str, Any]) -> Evidence | None:
    content = _first_string(item, "content", "text", "snippet", "chunk")
    if not content:
        return None
    evidence_id = _first_string(item, "id", "recordId", "chunkId") or content[:64]
    title = _first_string(item, "title", "recordName", "name") or "未命名来源"
    source_url = _first_string(item, "url", "sourceUrl", "link")
    score = item.get("score", item.get("relevanceScore"))
    return Evidence(
        id=evidence_id,
        title=title,
        content=content,
        source_url=source_url,
        score=float(score) if isinstance(score, (float, int)) else None,
        metadata=dict(item),
    )


def _first_string(item: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _optional_string(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None
