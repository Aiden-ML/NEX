"""Host-owned mapping from authenticated platform users to PipesHub credentials."""

import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.providers.pipeshub import PipesHubResearchClient
from agentic_rag.retrieval.pipeshub import PipesHubRetriever


@dataclass(frozen=True, slots=True)
class PipesHubBinding:
    """One explicit account binding; headers alone cannot impersonate this user."""

    tenant_id: str
    user_id: str
    token: str = field(repr=False)


def load_pipeshub_bindings(path: str | Path) -> tuple[PipesHubBinding, ...]:
    """Read trusted deployment bindings, rejecting malformed or duplicate entries.

    The file is deployment secret material and must stay outside version control.
    Tokens must belong to the mapped user in PipesHub, rather than an org admin.
    """

    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(payload, list) or not payload:
            raise ValueError("bindings must be a nonempty list")
        bindings = tuple(PipesHubBinding(**item) for item in payload)
        identities = {(item.tenant_id, item.user_id) for item in bindings}
        if len(identities) != len(bindings) or any(
            not all(
                isinstance(value, str) and value.strip()
                for value in (item.tenant_id, item.user_id, item.token)
            )
            for item in bindings
        ):
            raise ValueError("invalid bindings")
        return bindings
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError("Invalid PipesHub account binding configuration") from exc


class PipesHubGateway:
    """Share HTTP resources while preserving explicit per-user authorization.

    Platform HMAC bearer tokens are never forwarded upstream. Unknown users are
    rejected before network access. A future credential broker can replace the
    binding lookup without changing capability or Agent contracts.
    """

    def __init__(
        self,
        base_url: str,
        bindings: tuple[PipesHubBinding, ...],
        *,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 110,
    ) -> None:
        self._bindings = {
            (item.tenant_id, item.user_id): item.token for item in bindings
        }
        if len(self._bindings) != len(bindings):
            raise ValueError("duplicate PipesHub account binding")
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout_seconds)
        self._retriever = PipesHubRetriever(base_url, client=self._client)
        self._research = PipesHubResearchClient(base_url, client=self._client)

    def _principal(self, principal: Principal) -> Principal:
        token = self._bindings.get((principal.tenant_id, principal.user_id))
        if token is None:
            raise CapabilityError(
                "access_denied", "No PipesHub account is bound to this user"
            )
        return Principal(principal.tenant_id, principal.user_id, token)

    async def search(self, request: RetrievalRequest, principal: Principal):
        """Search using the authenticated user's bound upstream credential."""

        return await self._retriever.search(request, self._principal(principal))

    async def research(self, query: str, principal: Principal, **kwargs):
        """Run native research with the same account binding as retrieval."""

        return await self._research.research(
            query, self._principal(principal), **kwargs
        )

    async def close(self) -> None:
        """Release the shared HTTP connection pool."""

        if self._owns_client:
            await self._client.aclose()
