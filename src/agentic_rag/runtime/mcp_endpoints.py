"""Constrain MCP HTTP transports to deployment-approved origins."""

from __future__ import annotations

import os
from collections.abc import Iterable

import httpx2

Origin = tuple[str, bytes, int | None]
_ENV_NAME = "AGENTIC_RAG_MCP_ALLOWED_ORIGINS"


def _origin(url: httpx2.URL) -> Origin:
    return url.scheme, url.raw_host, url.port


def _endpoint(value: str) -> httpx2.URL:
    if not isinstance(value, str) or any(marker in value for marker in ("?", "#")):
        raise ValueError(
            "MCP requires an HTTP(S) URL without credentials, query or fragment"
        )
    try:
        parsed = httpx2.URL(value)
    except httpx2.InvalidURL:
        raise ValueError("Invalid MCP HTTP(S) URL") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.raw_host
        or b"*" in parsed.raw_host
        or parsed.userinfo
    ):
        raise ValueError(
            "MCP requires an HTTP(S) URL without credentials, query or fragment"
        )
    return parsed


class McpHttpEndpoints:
    """Validate saved endpoints and every SDK request against one origin policy."""

    def __init__(self, origins: frozenset[Origin] | None = None) -> None:
        self._origins = origins

    @classmethod
    def from_env(cls, *, production: bool) -> McpHttpEndpoints:
        """Read comma-separated HTTP(S) origins. An empty list denies all HTTP MCP."""
        value = os.getenv(_ENV_NAME)
        if value is None and not production:
            return cls()
        origins = set()
        for item in (value or "").split(","):
            if not item.strip():
                continue
            try:
                parsed = _endpoint(item.strip())
                if parsed.path != "/":
                    raise ValueError("expected an origin")
            except ValueError:
                raise ValueError(
                    f"{_ENV_NAME} requires HTTP(S) origins without paths"
                ) from None
            origins.add(_origin(parsed))
        return cls(frozenset(origins))

    def validate(self, value: str, *, header_names: Iterable[str] = ()) -> None:
        """Reject invalid or unapproved service addresses before save or connection."""
        self._require_allowed(_endpoint(value))
        self._check_headers(header_names)

    def _require_allowed(self, url: httpx2.URL) -> None:
        if self._origins is not None and _origin(url) not in self._origins:
            raise PermissionError(
                "MCP destination origin is not allowed by this deployment"
            )

    def _check_headers(self, names: Iterable[str]) -> None:
        if self._origins is not None and any(name.lower() == "host" for name in names):
            raise PermissionError("MCP uses the Host header from the approved origin")

    async def _check_request(self, request: httpx2.Request) -> None:
        self._require_allowed(request.url)

    def client(
        self,
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
    ) -> httpx2.AsyncClient:
        """Build an SDK client that checks each request before transport dispatch."""
        self._check_headers(headers or {})
        return httpx2.AsyncClient(
            headers=headers,
            timeout=timeout,
            auth=auth,
            follow_redirects=False,
            trust_env=False,
            event_hooks={"request": [self._check_request]},
        )
