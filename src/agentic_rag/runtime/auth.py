"""Request authentication and trusted tenant identity resolution."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from uuid import uuid4

from fastapi import Request

from agentic_rag.contracts import Principal


class AuthenticationError(ValueError):
    """Raised when a request cannot be mapped to a trusted principal."""


@dataclass(frozen=True, slots=True)
class BearerCredential:
    """Verified bearer claims, including the ID of a managed password session when issued."""

    principal: Principal
    expires_at: int
    password_session_id: str | None = None


@dataclass(frozen=True, slots=True)
class HmacBearerAuthenticator:
    """Small self-contained bearer verifier for service-to-service deployments.

    The token format is ``base64url(payload).base64url(signature)`` where the
    signature is HMAC-SHA256 over the encoded payload. An external IdP adapter
    can implement the same request boundary without changing API handlers.
    """

    secret: str
    clock: Callable[[], float] = time.time

    def create_token(self, principal: Principal, *, ttl_seconds: int = 3600) -> str:
        """Mint a deployment bearer. Internal principals cannot receive credentials."""
        return self._encode_credential(
            BearerCredential(principal, int(self.clock()) + ttl_seconds)
        )

    def create_password_session(self, principal: Principal) -> tuple[str, str, int]:
        """Return a one-hour token, its session ID and expiry for the caller to register."""
        session_id = uuid4().hex
        expires_at = int(self.clock()) + 3600
        return (
            self._encode_credential(
                BearerCredential(principal, expires_at, session_id)
            ),
            session_id,
            expires_at,
        )

    def _encode_credential(self, credential: BearerCredential) -> str:
        if credential.principal.is_system:
            raise ValueError("Internal system principals cannot receive bearer tokens")
        claims: dict[str, object] = {
            "tenant_id": credential.principal.tenant_id,
            "user_id": credential.principal.user_id,
            "exp": credential.expires_at,
        }
        if credential.password_session_id is not None:
            claims["password_session_id"] = credential.password_session_id
        payload = _encode(claims)
        return f"{payload}.{self._sign(payload)}"

    def authenticate(self, authorization: str | None) -> Principal:
        """Authenticate a deployment bearer without a managed session store."""
        credential = self.read_credential(authorization)
        if credential.password_session_id is not None:
            raise AuthenticationError("Password session storage is required")
        return credential.principal

    def read_credential(self, authorization: str | None) -> BearerCredential:
        """Verify signed claims and expiry. The caller must check any managed session ID."""
        if not authorization or not authorization.startswith("Bearer "):
            raise AuthenticationError("Bearer authorization is required")
        token = authorization[7:].strip()
        parts = token.split(".")
        if (
            len(parts) != 2
            or not token.isascii()
            or not hmac.compare_digest(parts[1], self._sign(parts[0]))
        ):
            raise AuthenticationError("invalid bearer token")
        try:
            payload = json.loads(_decode(parts[0]))
            expires_at = int(payload["exp"])
            if expires_at <= int(self.clock()):
                raise AuthenticationError("bearer token has expired")
            tenant_id = str(payload["tenant_id"]).strip()
            user_id = str(payload["user_id"]).strip()
            password_session_id = payload.get("password_session_id")
            if password_session_id is not None and (
                not isinstance(password_session_id, str)
                or len(password_session_id) != 32
            ):
                raise AuthenticationError("invalid password session")
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise AuthenticationError("invalid bearer payload") from exc
        if not tenant_id or not user_id:
            raise AuthenticationError("bearer identity is incomplete")
        # The reserved system flag is never read from a bearer payload.
        return BearerCredential(
            Principal(tenant_id=tenant_id, user_id=user_id),
            expires_at,
            password_session_id,
        )

    def _sign(self, encoded_payload: str) -> str:
        digest = hmac.new(
            self.secret.encode(), encoded_payload.encode(), hashlib.sha256
        ).digest()
        return _b64(digest)


def resolve_principal(
    request: Request, *, auth_mode: str, auth_secret: str | None
) -> Principal:
    """Resolve identity from a signed token or an explicitly local-only header mode."""

    if auth_mode == "bearer":
        if not auth_secret:
            raise AuthenticationError("bearer authentication is not configured")
        return HmacBearerAuthenticator(auth_secret).authenticate(
            request.headers.get("Authorization")
        )
    tenant_id = request.headers.get("X-Tenant-ID", "").strip()
    user_id = request.headers.get("X-User-ID", "").strip()
    if not tenant_id or not user_id:
        raise AuthenticationError(
            "X-Tenant-ID and X-User-ID are required in local header mode"
        )
    return Principal(tenant_id=tenant_id, user_id=user_id)


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _encode(value: dict[str, object]) -> str:
    return _b64(json.dumps(value, separators=(",", ":"), sort_keys=True).encode())


def _decode(value: str) -> str:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
