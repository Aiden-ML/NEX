"""Trusted, task-local model selection for business calls, never capability arguments."""

from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import Evidence, Principal


@dataclass(frozen=True, slots=True)
class BusinessModelScope:
    """Bind synthesis to the host's current account/model and guarded lifecycle."""

    principal: Principal
    model_connection_id: str
    synthesize: Callable[[str, tuple[Evidence, ...]], Awaitable[Any]]
    authorize: Callable[[], None] | None = None


_current: ContextVar[BusinessModelScope | None] = ContextVar(
    "nex_business_model_scope", default=None
)


@contextmanager
def business_model_scope(scope: BusinessModelScope):
    """Install a trusted scope for one call; always restore the parent on exit."""
    token = _current.set(scope)
    try:
        yield scope
    finally:
        _current.reset(token)


def current_business_model(principal: Principal) -> BusinessModelScope:
    """Reject absent or unrelated task scopes before generating protected analysis."""
    scope = _current.get()
    if scope is None or (
        scope.principal.tenant_id,
        scope.principal.user_id,
    ) != (principal.tenant_id, principal.user_id):
        raise CapabilityError(
            "not_configured", "No authorized analysis model is selected"
        )
    if scope.authorize:
        scope.authorize()
    return scope
