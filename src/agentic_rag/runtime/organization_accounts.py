"""Account registration, password verification and tenant-scoped provisioning."""

from hashlib import pbkdf2_hmac
from hmac import compare_digest
from secrets import token_hex
from threading import BoundedSemaphore
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.persistence.organization_accounts import (
    OrganizationAccount,
    OrganizationAccountStore,
)
from agentic_rag.runtime.auth import AuthenticationError, HmacBearerAuthenticator

_PASSWORD_ITERATIONS = 600_000
_PASSWORD_WORKERS = BoundedSemaphore(2)
_DUMMY_SALT = token_hex(16)
_DUMMY_HASH = token_hex(32)


class PasswordVerificationBusy(RuntimeError):
    """The per-process password hashing capacity is in use."""


def _hash_password(password: str, salt: str) -> str:
    if not _PASSWORD_WORKERS.acquire(blocking=False):
        raise PasswordVerificationBusy("Too many concurrent account requests")
    try:
        return pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt), _PASSWORD_ITERATIONS
        ).hex()
    finally:
        _PASSWORD_WORKERS.release()


class OrganizationAccounts:
    """Issue and revoke password sessions while accepting signed deployment credentials."""

    def __init__(
        self, store: OrganizationAccountStore, authenticator: HmacBearerAuthenticator
    ) -> None:
        self.store = store
        self._authenticator = authenticator

    def register(self, slug: str, name: str, username: str, password: str) -> str:
        """Create a new tenant and its administrator, then issue that admin a token."""
        tenant_id = f"org_{uuid4().hex}"
        admin = OrganizationAccount(f"user_{uuid4().hex}", username.lower(), "admin")
        salt = token_hex(16)
        password_hash = _hash_password(password, salt)
        token, session_id, expires_at = self._authenticator.create_password_session(
            Principal(tenant_id, admin.id)
        )
        self.store.register(
            tenant_id,
            slug.lower(),
            name,
            admin,
            salt,
            password_hash,
            password_session=(session_id, expires_at, int(self._authenticator.clock())),
        )
        return token

    def login(self, slug: str, username: str, password: str) -> str:
        """Issue a token for either role, returning the same error for unknown and invalid credentials."""
        credential = self.store.credential(slug.lower(), username.lower())
        salt, expected = credential[1:] if credential else (_DUMMY_SALT, _DUMMY_HASH)
        password_matches = compare_digest(_hash_password(password, salt), expected)
        if not credential or not password_matches:
            raise AuthenticationError("Invalid organization, account or password")
        principal = credential[0]
        token, session_id, expires_at = self._authenticator.create_password_session(
            principal
        )
        self.store.create_session(
            principal, session_id, expires_at, int(self._authenticator.clock())
        )
        return token

    def authenticate(self, authorization: str | None) -> Principal:
        """Verify bearer claims and the presence of any managed password session."""
        credential = self._authenticator.read_credential(authorization)
        session_id = credential.password_session_id
        if session_id is not None and not self.store.has_session(
            credential.principal, session_id
        ):
            raise AuthenticationError("Password session has ended")
        return credential.principal

    def logout(self, authorization: str | None) -> None:
        """End the presented password session. Deployment credentials have no session record."""
        credential = self._authenticator.read_credential(authorization)
        if credential.password_session_id is not None:
            self.store.delete_session(
                credential.principal, credential.password_session_id
            )

    def create_member(
        self, principal: Principal, username: str, password: str
    ) -> OrganizationAccount:
        """Create a member with an initial password inside the administrator's own organization."""
        self._require_admin(principal)
        account = OrganizationAccount(f"user_{uuid4().hex}", username.lower(), "member")
        salt = token_hex(16)
        self.store.create_account(
            principal.tenant_id, account, salt, _hash_password(password, salt)
        )
        return account

    def accounts(
        self, principal: Principal, limit: int, offset: int
    ) -> list[OrganizationAccount]:
        """List the caller's organization accounts after verifying administrator membership."""
        self._require_admin(principal)
        return self.store.accounts(principal.tenant_id, limit, offset)

    def _require_admin(self, principal: Principal) -> None:
        if not self.store.is_admin(principal):
            raise PermissionError("Organization administrator access is required")
