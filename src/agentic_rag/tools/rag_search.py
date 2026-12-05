"""Agent-facing RAG search tool."""

import time
from collections.abc import Callable
from typing import Any

from agentic_rag.contracts import Principal, RetrievalRequest, ToolTrace
from agentic_rag.retrieval.protocol import Retriever


def build_rag_search_tool(
    retriever: Retriever,
    principal: Principal,
    *,
    trace_sink: Callable[[ToolTrace], None] | None = None,
) -> Callable[..., Any]:
    """Build a scoped ``rag_search`` function for one Agent run.

    The caller identity is closed over by the tool. The model can choose the
    query and limit, but cannot choose another tenant or user.
    """

    async def rag_search(query: str, limit: int = 5) -> dict[str, Any]:
        """Search authorized enterprise knowledge and return cited passages."""

        started_at = time.perf_counter()
        try:
            result = await retriever.search(
                RetrievalRequest(query=query, limit=limit, rewrite_query=False),
                principal,
            )
        except Exception as exc:
            trace = ToolTrace(
                tool_name="rag_search",
                input={"query": query, "limit": limit},
                status="error",
                error=str(exc),
                latency_ms=(time.perf_counter() - started_at) * 1000,
            )
            if trace_sink:
                trace_sink(trace)
            raise

        trace = ToolTrace(
            tool_name="rag_search",
            input={"query": query, "limit": limit},
            status="success",
            evidence_ids=tuple(item.id for item in result.evidence),
            latency_ms=(time.perf_counter() - started_at) * 1000,
            metadata={
                "result_count": len(result.evidence),
                "result_status": result.status,
            },
        )
        if trace_sink:
            trace_sink(trace)
        return {
            "status": result.status,
            "message": result.message,
            "evidence": [
                {
                    "id": item.id,
                    "title": item.title,
                    "content": item.content,
                    "source_url": item.source_url,
                    "score": item.score,
                }
                for item in result.evidence
            ],
        }

    rag_search.__name__ = "rag_search"
    return rag_search
