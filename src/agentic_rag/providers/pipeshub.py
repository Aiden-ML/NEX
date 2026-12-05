"""PipesHub's native research runs through its authenticated public chat API."""

import re
from collections.abc import Mapping
from typing import Any, Literal

import httpx

from agentic_rag.capabilities.contracts import CapabilityError, CapabilityOutput
from agentic_rag.contracts import Evidence, Principal

_PAGE_MARKER_PATTERN = re.compile(
    r"\[\[PDF_PAGE:([0-9]{1,6})\]\]|原始\s*PDF\s*第\s*([0-9]{1,6})\s*页"
)


def _page_metadata(metadata: Mapping[str, Any], content: str) -> dict[str, Any]:
    """Preserve native pages and recover explicit page markers from text adapters.

    Some lightweight document adapters flatten a paginated file into text and
    return ``[null]`` for ``pageNum``. An adapter can put an explicit
    ``[[PDF_PAGE:N]]`` marker into each page segment; this function exposes that
    document-declared page and labels its provenance. Markers remain unverified
    source content. It never infers a page from character offsets or replaces
    a valid native page value.
    """

    selected = {
        key: metadata[key]
        for key in (
            "recordId",
            "recordVersion",
            "pageNum",
            "blockNum",
            "blockType",
            "updatedAt",
        )
        if key in metadata
    }
    native_pages = selected.get("pageNum")
    native_page_values = (
        native_pages if isinstance(native_pages, list) else [native_pages]
    )
    has_native_pages = bool(native_page_values) and all(
        type(page) is int and page > 0 for page in native_page_values
    )
    if has_native_pages:
        return selected
    pages = []
    for match in _PAGE_MARKER_PATTERN.finditer(content):
        value = int(match.group(1) or match.group(2))
        if value > 0 and value not in pages:
            pages.append(value)
    if pages:
        selected["pageNum"] = pages
        selected["page_reference_source"] = "content_marker"
    return selected


class PipesHubResearchClient:
    """Create an isolated upstream conversation for each business execution.

    Credentials must represent the authenticated principal, not a shared
    administrator. The host resolves that mapping. Upstream conversations are
    retained by PipesHub under its own retention policy. POST is never retried:
    a timeout can leave a running conversation on the remote server.
    """

    def __init__(
        self,
        base_url: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 110,
    ) -> None:
        self._url = f"{base_url.rstrip('/')}/api/v1/conversations/create"
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds)

    async def close(self) -> None:
        """Close only the HTTP client owned by this adapter."""

        if self._owns_client:
            await self._client.aclose()

    async def research(
        self,
        query: str,
        principal: Principal,
        *,
        scope: Literal["internal", "web", "all"],
        run_id: str,
        record_ids: tuple[str, ...] = (),
    ) -> CapabilityOutput:
        """Run native research with server-side ACLs and normalize cited passages.

        Raises a sanitized CapabilityError on rejection, timeout or malformed
        response. Missing citations and incomplete upstream runs remain partial.
        """

        if not principal.token:
            raise CapabilityError(
                "not_configured", "PipesHub credentials are not configured"
            )
        payload: dict[str, Any] = {
            "query": query,
            "chatMode": "agent",
            "agentCapabilities": {
                "internalSearch": scope != "web",
                "webSearch": scope != "internal",
                "deepSearch": scope != "internal",
            },
        }
        if record_ids:
            # Native graph records use UUIDs. The legacy recordIds field accepts
            # only storage ObjectIds, while filters.recordsExact scopes graph IDs.
            graph_ids = [item for item in record_ids if "-" in item]
            legacy_ids = [item for item in record_ids if "-" not in item]
            if graph_ids:
                payload["filters"] = {"recordsExact": graph_ids}
            if legacy_ids:
                payload["recordIds"] = legacy_ids
        try:
            response = await self._client.post(
                self._url,
                json=payload,
                headers={
                    "Authorization": f"Bearer {principal.token}",
                    "X-Request-ID": run_id,
                },
            )
        except httpx.TimeoutException as exc:
            raise CapabilityError(
                "upstream_timeout", "PipesHub research timed out"
            ) from exc
        except httpx.HTTPError as exc:
            raise CapabilityError(
                "upstream_unavailable", "PipesHub is unavailable"
            ) from exc
        if response.status_code in (401, 403):
            raise CapabilityError(
                "upstream_access_denied", "PipesHub access was denied"
            )
        if response.status_code >= 400:
            raise CapabilityError("upstream_error", "PipesHub research failed")
        try:
            data = response.json()
            return _normalize(data)
        except (ValueError, TypeError, AttributeError) as exc:
            raise CapabilityError(
                "invalid_response", "PipesHub returned an invalid answer"
            ) from exc


def _normalize(payload: Mapping[str, Any]) -> CapabilityOutput:
    conversation = payload.get("conversation")
    if not isinstance(conversation, Mapping):
        raise TypeError("conversation missing")
    messages = conversation.get("messages")
    if not isinstance(messages, list):
        raise TypeError("messages missing")
    message = next(
        (
            item
            for item in reversed(messages)
            if isinstance(item, Mapping)
            and item.get("messageType") in ("bot_response", "error")
        ),
        None,
    )
    if not message or message.get("messageType") == "error":
        raise CapabilityError(
            "upstream_error", "PipesHub could not complete the analysis"
        )
    answer = message.get("content")
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("answer missing")
    citations = message.get("citations", [])
    if not isinstance(citations, list):
        raise TypeError("citations malformed")
    evidence: dict[str, Evidence] = {}
    for reference in citations:
        if not isinstance(reference, Mapping):
            continue
        citation = reference.get("citationData", reference.get("citationId"))
        if not isinstance(citation, Mapping):
            continue
        metadata = citation.get("metadata", {})
        if not isinstance(metadata, Mapping):
            continue
        content = citation.get("content")
        citation_id = citation.get("_id")
        if (
            not isinstance(content, str)
            or not content.strip()
            or not isinstance(citation_id, str)
        ):
            continue
        evidence[citation_id] = Evidence(
            id=citation_id,
            title=str(metadata.get("recordName") or "PipesHub source"),
            content=content,
            source_url=metadata.get("webUrl")
            if isinstance(metadata.get("webUrl"), str)
            else None,
            metadata=_page_metadata(metadata, content),
        )
    warnings = []
    if not evidence:
        warnings.append(
            "Upstream answer has no resolved source passages; verify before use."
        )
    # Persisted message status is optional on normal completion in this checkout.
    if message.get("status") in ("stopped", "waiting_input", "failed"):
        warnings.append("The upstream analysis did not finish.")
    meta = payload.get("meta", {})
    if isinstance(meta, Mapping) and meta.get("searchDegraded"):
        warnings.append("Upstream search was degraded.")
    upstream_tools = _upstream_tools(message.get("parts", []))
    if any(item["status"] != "completed" for item in upstream_tools):
        warnings.append("One or more upstream tools failed or did not finish.")
    return CapabilityOutput(
        summary=answer,
        evidence=tuple(evidence.values()),
        status="partial" if warnings else "success",
        warnings=tuple(warnings),
        structured_data={
            "provider": "pipeshub",
            "conversation_id": conversation.get("_id", conversation.get("id")),
            "upstream_tools": upstream_tools,
        },
    )


def _upstream_tools(parts: list[Any]) -> list[dict[str, str]]:
    """Retain native tool correlation and state without arguments or raw results."""

    if not isinstance(parts, list):
        raise TypeError("message parts malformed")
    tools = []
    for part in parts:
        if not isinstance(part, Mapping) or part.get("type") != "tool_call":
            continue
        tool = {
            "tool_name": str(part.get("toolName") or "unknown")[:200],
            "status": str(part.get("status") or "unknown")[:40],
        }
        for source, target in (("runId", "run_id"), ("toolCallId", "tool_call_id")):
            if isinstance(part.get(source), str):
                tool[target] = part[source][:128]
        tools.append(tool)
    return tools
