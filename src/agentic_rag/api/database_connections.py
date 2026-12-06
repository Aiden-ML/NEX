"""Manage real database connections and query only their configured relations."""

import re
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from agentic_rag.api.json_body import RedactedValidationRoute
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.postgres_collection import PostgresCollectionError
from agentic_rag.runtime.database_connections import (
    DatabaseConfigurationChanged,
    DatabaseConnections,
)

_INVALID_CONNECTION = "Invalid database connection or configured columns"


class _DatabaseConfigurationRoute(RedactedValidationRoute):
    """Apply the same fixed response to connection body and service validation."""

    validation_detail = _INVALID_CONNECTION


class DatabaseConfigurationError(BaseModel):
    """Fixed validation detail returned when saving an invalid connection."""

    detail: str


class DatabaseConnectionInput(BaseModel):
    """One fixed PostgreSQL relation; a missing password keeps the previous secret."""

    model_config = ConfigDict(extra="forbid")
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=5432, ge=1, le=65535, strict=True)
    database: str = Field(min_length=1, max_length=100)
    username: str = Field(min_length=1, max_length=100)
    password: SecretStr | None = Field(default=None, max_length=1000)
    schema_name: str = Field(
        default="public", alias="schema", min_length=1, max_length=63
    )
    relation: str = Field(min_length=1, max_length=63)
    columns: list[str] = Field(min_length=1, max_length=100)
    order_by: list[str] = Field(min_length=1, max_length=100)
    sslmode: Literal["prefer", "require", "verify-ca", "verify-full"] = "prefer"
    max_rows: int = Field(default=1000, ge=1, le=1000, strict=True)

    @field_validator("host")
    @classmethod
    def host_is_tcp(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.:\-]+", value):
            raise ValueError("Use a single TCP host name or IP address")
        return value


class DatabaseQueryInput(BaseModel):
    """Bounded rows with exact filters; SQL, identity and relation overrides are rejected."""

    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=50, ge=1, le=200, strict=True)
    filters: dict[str, str] = Field(default_factory=dict, max_length=100)

    @field_validator("filters")
    @classmethod
    def bounded_filters(cls, value: dict[str, str]) -> dict[str, str]:
        if any(len(key) > 63 or len(item) > 2000 for key, item in value.items()):
            raise ValueError("Database filter exceeds its field limit")
        return value


def create_database_connections_router(
    service: DatabaseConnections, principal_dependency: Callable[..., Principal]
) -> APIRouter:
    """Use source manager access for credentials and source read access for queries."""
    router = APIRouter(prefix="/v1/data/sources", tags=["database-connections"])
    Caller = Annotated[Principal, Depends(principal_dependency)]

    @router.get("/{source_id}/connection")
    def inspect(source_id: str, principal: Caller, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return service.inspect(principal, source_id)

    def configure(source_id: str, payload: DatabaseConnectionInput, principal: Caller):
        config = payload.model_dump(by_alias=True)
        config["password"] = (
            payload.password.get_secret_value()
            if payload.password is not None
            else None
        )
        try:
            return service.configure(principal, source_id, config)
        except ValueError:
            raise HTTPException(422, _INVALID_CONNECTION) from None

    router.add_api_route(
        "/{source_id}/connection",
        configure,
        methods=["PUT"],
        responses={422: {"model": DatabaseConfigurationError}},
        route_class_override=_DatabaseConfigurationRoute,
    )

    async def read(source_id, principal, payload):
        try:
            return await service.query(principal, source_id, **payload.model_dump())
        except DatabaseConfigurationChanged as error:
            raise HTTPException(409, str(error)) from error
        except PostgresCollectionError as error:
            raise HTTPException(502, str(error)) from None
        except ValueError:
            raise HTTPException(
                422, "Query must use the configured database fields"
            ) from None

    @router.post("/{source_id}/connection/test")
    async def test(source_id: str, principal: Caller):
        service.inspect(principal, source_id)
        result = await read(source_id, principal, DatabaseQueryInput(limit=1))
        return {
            "connected": True,
            "read_only": True,
            "columns": result["columns"],
            "row_count": result["row_count"],
        }

    @router.post("/{source_id}/query")
    async def query(source_id: str, payload: DatabaseQueryInput, principal: Caller):
        return await read(source_id, principal, payload)

    return router
