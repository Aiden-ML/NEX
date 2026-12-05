"""Password sign-in, organization registration and member-provisioning API."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints

from agentic_rag.contracts import Principal
from agentic_rag.persistence.organization_accounts import (
    AccountConflict,
    OrganizationAccount,
)
from agentic_rag.runtime.organization_accounts import (
    OrganizationAccounts,
    PasswordVerificationBusy,
)

OrganizationCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=48,
        pattern=r"^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$",
    ),
]
AccountName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_.@-]*$",
    ),
]


class PasswordInput(BaseModel):
    """Accept bounded credentials, preserving password whitespace."""

    model_config = ConfigDict(extra="forbid")
    username: AccountName
    password: SecretStr = Field(min_length=1, max_length=128)


class CreateAccount(PasswordInput):
    """Apply the initial password requirement to newly provisioned accounts."""

    password: SecretStr = Field(min_length=12, max_length=128)


class RegisterOrganization(CreateAccount):
    """Provide a new organization code, display name and administrator credentials."""

    organization: OrganizationCode
    organization_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
    ]


class Login(PasswordInput):
    """Identify the organization before verifying the account and password."""

    organization: OrganizationCode


class _AccountRoute(APIRoute):
    """Keep raw credentials out of validation and conflict responses."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(422, "Invalid account fields") from None
            except AccountConflict as exc:
                raise HTTPException(409, str(exc)) from None
            except PasswordVerificationBusy as exc:
                raise HTTPException(429, str(exc)) from None

        return handle


def create_organization_accounts_router(
    accounts: OrganizationAccounts, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Expose public entry points and same-tenant administrator operations."""
    router = APIRouter(
        prefix="/v1", tags=["organization-accounts"], route_class=_AccountRoute
    )
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.post("/auth/organizations", status_code=201)
    def register(payload: RegisterOrganization, response: Response) -> dict[str, str]:
        """Create a tenant and issue the first admin's session. Duplicate codes return 409."""
        token = accounts.register(
            payload.organization,
            payload.organization_name,
            payload.username,
            payload.password.get_secret_value(),
        )
        response.headers["Cache-Control"] = "no-store"
        return {"token": token}

    @router.post("/auth/login")
    def login(payload: Login, response: Response) -> dict[str, str]:
        """Verify either role's credentials and issue a session. Invalid credentials return 401."""
        token = accounts.login(
            payload.organization, payload.username, payload.password.get_secret_value()
        )
        response.headers["Cache-Control"] = "no-store"
        return {"token": token}

    @router.delete("/auth/session", status_code=204)
    def logout(authorization: Annotated[str | None, Header()] = None) -> Response:
        """End the password session named by the caller's bearer. Missing or expired credentials return 401."""
        accounts.logout(authorization)
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    @router.get("/workspace/accounts")
    def list_accounts(
        principal: Caller,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
        offset: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
    ) -> list[OrganizationAccount]:
        """List only the requesting administrator's organization accounts."""
        return accounts.accounts(principal, limit, offset)

    @router.post("/workspace/accounts", status_code=201)
    def create_member(payload: CreateAccount, principal: Caller) -> OrganizationAccount:
        """Provision an ordinary member, using the verified administrator's tenant."""
        return accounts.create_member(
            principal, payload.username, payload.password.get_secret_value()
        )

    return router
