"""Business search entry point over the existing permission-aware retriever."""

from pydantic import Field

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityInput,
    CapabilityOutput,
    CapabilityRegistration,
    ExecutionContext,
)
from agentic_rag.contracts import RetrievalRequest
from agentic_rag.retrieval.pipeshub import RetrievalError
from agentic_rag.retrieval.protocol import Retriever


class SearchInput(CapabilityInput):
    """Semantic query and bounded result count; access scope comes from identity."""

    query: str = Field(min_length=1, max_length=20000)
    limit: int = Field(default=5, ge=1, le=100)


def register_rag_search(retriever: Retriever) -> CapabilityRegistration:
    """Adapt retrieval to the shared executor without duplicating search logic."""

    async def search(
        request: SearchInput, context: ExecutionContext
    ) -> CapabilityOutput:
        try:
            result = await retriever.search(
                RetrievalRequest(query=request.query, limit=request.limit),
                context.principal,
            )
        except RetrievalError as exc:
            raise CapabilityError(
                "retrieval_error", str(exc), retryable=exc.retryable
            ) from exc
        return CapabilityOutput(
            evidence=result.evidence,
            structured_data={"retrieval_method": retriever.method}
            if hasattr(retriever, "method")
            else {},
            status="success"
            if result.evidence and result.status == "success"
            else "partial",
            warnings=(result.message,) if result.message else (),
        )

    return CapabilityRegistration(
        "rag_search",
        "检索当前用户有权访问的企业资料，包括财报、年报和制度。可核对原文已披露的数值并返回可引用证据。",
        SearchInput,
        search,
        requires_evidence=True,
    )
