"""Provider-neutral retrieval interface."""

from typing import Protocol

from agentic_rag.contracts import Principal, RetrievalRequest, RetrievalResult


class Retriever(Protocol):
    """Permission-aware semantic retrieval contract."""

    async def search(
        self, request: RetrievalRequest, principal: Principal
    ) -> RetrievalResult:
        """Search only the records visible to ``principal``."""
