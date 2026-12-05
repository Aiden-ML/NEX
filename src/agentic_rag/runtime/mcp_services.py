"""Account-scoped MCP connections using the installed SDK transports and sessions."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from time import perf_counter, time
from urllib.parse import urlsplit
from uuid import uuid4

import anyio
import httpx2
import mcp_types
from cryptography.fernet import Fernet, InvalidToken
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from agentic_rag.contracts import Evidence, Principal, ToolTrace
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.mcp_endpoints import McpHttpEndpoints

SAVED_SECRET = "__NEX_SAVED_SECRET__"
MAX_DOCUMENT_BYTES = 131072
MAX_RESULT_BYTES = 262144
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class McpConflict(ValueError):
    """The saved service changed while a client edited or connected to it."""


class McpConnectionError(ValueError):
    """A sanitized transport/protocol error suitable for the API."""


def _policy_failure(error):
    """Preserve access denials wrapped by the SDK's asynchronous task groups."""
    if isinstance(error, (PermissionError, McpConflict, McpConnectionError)):
        return error
    if isinstance(error, BaseExceptionGroup):
        for child in error.exceptions:
            if failure := _policy_failure(child):
                return failure
    return None


def permitted_mcp_environment() -> dict[str, str]:
    """Resolve only environment names explicitly published by the deployment.

    Tenant administrators cannot use MCP configuration to read arbitrary process
    variables. AGENTIC_RAG_MCP_ALLOWED_ENV is a comma-separated operator allowlist.
    Explicit per-service env/header values are encrypted instead of inherited.
    """
    names = os.getenv("AGENTIC_RAG_MCP_ALLOWED_ENV", "").split(",")
    return {
        name: os.environ[name]
        for entry in names
        if (name := entry.strip()) and _ENV_NAME.fullmatch(name) and name in os.environ
    }


def _sanitize(value, secrets):
    if isinstance(value, str):
        for secret in sorted(set(secrets), key=len, reverse=True):
            if secret:
                value = value.replace(secret, "[redacted]")
        return value
    if isinstance(value, list):
        return [_sanitize(item, secrets) for item in value]
    if isinstance(value, dict):
        return {key: _sanitize(item, secrets) for key, item in value.items()}
    return value


class McpServices:
    """Store encrypted definitions and reconnect under current access per operation.

    HTTP, SSE and explicitly enabled administrator-owned stdio transports reuse
    the MCP SDK. A service grant never bypasses its tool allowlist. A read call
    requires both a manager-configured tool name and the server's read-only hint.
    """

    def __init__(
        self,
        database: SQLiteDatabase | PostgresDatabase,
        secret: str,
        is_admin: Callable[[Principal], bool],
        member_exists=None,
        *,
        allowed_env: Mapping[str, str] | None = None,
        http_endpoints: McpHttpEndpoints | None = None,
        allow_stdio: bool = False,
        service_access: Callable[..., bool] | None = None,
    ):
        self.database, self.is_admin, self.member_exists = (
            database,
            is_admin,
            member_exists,
        )
        self.allowed_env, self.allow_stdio = dict(allowed_env or {}), allow_stdio
        self.http_endpoints = http_endpoints or McpHttpEndpoints()
        self.service_access = service_access
        key = hashlib.sha256(b"nex-mcp-services-v1\0" + secret.encode()).digest()
        self._cipher = Fernet(base64.urlsafe_b64encode(key))
        with database.document_transaction("workspace-mcp-schema", "v1"):
            database.execute("""CREATE TABLE IF NOT EXISTS workspace_mcp_services (
                tenant_id TEXT NOT NULL,id TEXT NOT NULL,owner_id TEXT NOT NULL,
                name TEXT NOT NULL,description TEXT NOT NULL,scope TEXT NOT NULL,
                enabled INTEGER NOT NULL,encrypted_config TEXT NOT NULL,recipients TEXT NOT NULL,
                revision INTEGER NOT NULL,updated_at DOUBLE PRECISION NOT NULL,discovery TEXT,
                PRIMARY KEY(tenant_id,id))""")

    def _manager(self, principal, row):
        return (
            row["scope"] == "personal" and principal.user_id == row["owner_id"]
        ) or (row["scope"] == "enterprise" and self.is_admin(principal))

    def _allowed(self, principal, row):
        legacy = principal.user_id in json.loads(row["recipients"])
        return self._manager(principal, row) or (
            row["scope"] == "enterprise"
            and (
                self.service_access(principal, "mcp", row["id"], legacy)
                if self.service_access
                else legacy
            )
        )

    def _row(self, principal, service_id):
        row = self.database.fetch_one(
            "SELECT * FROM workspace_mcp_services WHERE tenant_id=? AND id=?",
            (principal.tenant_id, service_id),
        )
        if not self._allowed(principal, row):
            raise PermissionError("MCP service is not assigned to this account")
        return row

    def _use(self, principal, service_id):
        row = self._row(principal, service_id)
        if not row["enabled"]:
            raise PermissionError("MCP service is disabled")
        return row

    def _config(self, row):
        try:
            return json.loads(self._cipher.decrypt(row["encrypted_config"].encode()))
        except InvalidToken:
            raise ValueError(
                "Saved MCP credentials cannot be decrypted; reconfigure the service"
            ) from None

    def _public(self, principal, row):
        manager = self._manager(principal, row)
        config = self._config(row)
        discovery = json.loads(row["discovery"]) if row["discovery"] else None
        result = {
            key: row[key]
            for key in ("id", "name", "description", "scope", "revision", "updated_at")
        }
        result.update(
            enabled=bool(row["enabled"]),
            can_manage=manager,
            transport=config["transport"],
            recipients=json.loads(row["recipients"]) if manager else [],
            discovery=discovery
            if discovery
            and discovery["revision"] == row["revision"]
            and all("requires_write_approval" in tool for tool in discovery["tools"])
            else None,
        )
        if manager:
            safe = dict(config)
            for field in ("env", "headers"):
                if field in safe:
                    safe[field] = {key: SAVED_SECRET for key in safe[field]}
            result["document"] = json.dumps(
                {
                    "mcpServers": {
                        row["name"]: {**safe, "description": row["description"]}
                    }
                },
                ensure_ascii=False,
                indent=2,
            )
        return result

    def list(self, principal):
        """Return only owned or assigned services, with saved secrets masked."""
        rows = self.database.fetch_all(
            "SELECT * FROM workspace_mcp_services WHERE tenant_id=? ORDER BY updated_at DESC,id",
            (principal.tenant_id,),
        )
        return [
            self._public(principal, row)
            for row in rows
            if self._allowed(principal, row)
        ]

    def get(self, principal, service_id):
        return self._public(principal, self._row(principal, service_id))

    def _validate_config(self, principal, config, old=None):
        allowed = {
            "description",
            "transport",
            "type",
            "url",
            "command",
            "args",
            "cwd",
            "env",
            "headers",
            "env_from",
            "optional_env_from",
            "bearer_token_env",
            "headers_from",
            "allow_tools",
            "read_only_tools",
            "timeout",
        }
        if not isinstance(config, dict) or set(config) - allowed:
            raise ValueError("MCP service contains unsupported configuration fields")
        config = dict(config)
        transport = config.pop("transport", None)
        kind = config.pop("type", None)
        normalize = lambda item: "http" if item == "streamable-http" else item
        if transport and kind and normalize(transport) != normalize(kind):
            raise ValueError("MCP transport fields disagree")
        config["transport"] = mode = normalize(transport or kind) or (
            "stdio" if config.get("command") else "http"
        )
        if mode not in {"http", "sse", "stdio"}:
            raise ValueError("Unsupported MCP transport")
        description = config.pop("description", "")
        if not isinstance(description, str) or len(description) > 2000:
            raise ValueError("MCP description exceeds its limit")
        timeout = config.get("timeout", 20)
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not 1 <= timeout <= 60
        ):
            raise ValueError("MCP timeout must be between 1 and 60 seconds")
        config["timeout"] = timeout
        for field in ("env", "headers"):
            values = config.get(field, {})
            if (
                not isinstance(values, dict)
                or len(values) > 50
                or any(
                    not isinstance(key, str)
                    or not isinstance(value, str)
                    or len(value) > 8192
                    for key, value in values.items()
                )
            ):
                raise ValueError("Invalid MCP environment or header fields")
            if field == "env" and any(not _ENV_NAME.fullmatch(key) for key in values):
                raise ValueError("Invalid MCP environment variable name")
            if field == "headers" and any(
                not re.fullmatch(r"[A-Za-z0-9-]{1,100}", key)
                or "\r" in value
                or "\n" in value
                for key, value in values.items()
            ):
                raise ValueError("Invalid MCP HTTP header")
            retained = {}
            for key, value in values.items():
                if value == SAVED_SECRET:
                    if not old or key not in old.get(field, {}):
                        raise ValueError("No saved secret exists for this field")
                    value = old[field][key]
                retained[key] = value
            if retained:
                config[field] = retained
        for field in (
            "env_from",
            "optional_env_from",
            "allow_tools",
            "read_only_tools",
        ):
            values = config.get(field, [])
            if (
                not isinstance(values, list)
                or len(values) > 100
                or any(
                    not isinstance(item, str) or not item or len(item) > 160
                    for item in values
                )
            ):
                raise ValueError("Invalid MCP variable or tool list")
        if "allow_tools" in config and not set(
            config.get("read_only_tools", ())
        ) <= set(config["allow_tools"]):
            raise ValueError("MCP read_only_tools must also appear in allow_tools")
        headers_from = config.get("headers_from", {})
        if (
            not isinstance(headers_from, dict)
            or len(headers_from) > 50
            or any(
                not re.fullmatch(r"[A-Za-z0-9-]{1,100}", key)
                or not isinstance(value, str)
                for key, value in headers_from.items()
            )
        ):
            raise ValueError("Invalid MCP header references")
        names = [
            *config.get("env_from", []),
            *config.get("optional_env_from", []),
            *headers_from.values(),
        ]
        if config.get("bearer_token_env"):
            names.append(config["bearer_token_env"])
        for value in config.get("env", {}).values():
            if match := re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", value):
                names.append(match[1])
        if any(
            not isinstance(name, str)
            or not _ENV_NAME.fullmatch(name)
            or name not in self.allowed_env
            for name in names
        ):
            raise ValueError(
                "An MCP environment reference is not allowed by this deployment; use service-specific encrypted values"
            )
        if mode == "stdio":
            if not self.allow_stdio or not self.is_admin(principal):
                raise PermissionError(
                    "Administrator stdio MCP execution is not enabled for this deployment"
                )
            command = config.get("command")
            args = config.get("args", [])
            if (
                not isinstance(command, str)
                or not command.strip()
                or "\0" in command
                or config.get("url")
            ):
                raise ValueError("stdio MCP requires an executable command")
            if (
                not isinstance(args, list)
                or len(args) > 100
                or any(
                    not isinstance(arg, str) or len(arg) > 4096 or "\0" in arg
                    for arg in args
                )
            ):
                raise ValueError("Invalid MCP process arguments")
            if (
                config.get("headers")
                or names
                and any(
                    field in config for field in ("headers_from", "bearer_token_env")
                )
            ):
                raise ValueError("HTTP headers are not supported by stdio MCP")
            if config.get("cwd"):
                cwd = Path(config["cwd"])
                if not cwd.is_absolute() or not cwd.is_dir():
                    raise ValueError(
                        "MCP working directory must be an existing absolute directory"
                    )
        else:
            self.http_endpoints.validate(
                config.get("url", ""),
                header_names=(*config.get("headers", {}), *headers_from),
            )
            if any(
                config.get(field)
                for field in (
                    "command",
                    "args",
                    "cwd",
                    "env",
                    "env_from",
                    "optional_env_from",
                )
            ):
                raise ValueError("Process parameters require stdio MCP")
        return config, description

    def save_document(
        self,
        principal,
        *,
        document,
        scope="personal",
        enabled=True,
        recipients=(),
        service_id=None,
        revision=None,
    ):
        """Import a complete JSON document atomically; edits retain masked credentials.

        Enterprise writes require administrator access. A single-service edit
        requires its observed revision and cannot change ownership or scope.
        """
        if not isinstance(document, str) or len(document.encode()) > MAX_DOCUMENT_BYTES:
            raise ValueError("MCP JSON exceeds its size limit")
        try:
            parsed = json.loads(document)
        except ValueError:
            raise ValueError("MCP configuration must be valid JSON") from None
        if (
            not isinstance(parsed, dict)
            or set(parsed) != {"mcpServers"}
            or not isinstance(parsed["mcpServers"], dict)
            or not 1 <= len(parsed["mcpServers"]) <= 20
        ):
            raise ValueError("mcpServers must contain between 1 and 20 services")
        if (
            scope not in {"personal", "enterprise"}
            or scope == "personal"
            and recipients
        ):
            raise ValueError("Only enterprise MCP services can be assigned")
        if scope == "enterprise" and not self.is_admin(principal):
            raise PermissionError(
                "Only administrators can manage enterprise MCP services"
            )
        if self.member_exists and any(
            not self.member_exists(principal, member) for member in recipients
        ):
            raise ValueError("MCP recipients must belong to this organization")
        with self.database.document_transaction(
            principal.tenant_id, "workspace:mcp-import"
        ):
            old_row, old_config = None, None
            if service_id:
                old_row = self._row(principal, service_id)
                if not self._manager(principal, old_row):
                    raise PermissionError("MCP configuration requires manager access")
                if old_row["revision"] != revision:
                    raise McpConflict("MCP configuration changed; reload before saving")
                if old_row["scope"] != scope or len(parsed["mcpServers"]) != 1:
                    raise ValueError(
                        "Editing requires one service with its original scope"
                    )
                old_config = self._config(old_row)
            existing = self.database.fetch_all(
                "SELECT id,name FROM workspace_mcp_services WHERE tenant_id=? AND owner_id=?",
                (principal.tenant_id, principal.user_id),
            )
            names = {
                row["name"].casefold() for row in existing if row["id"] != service_id
            }
            staged = []
            for name, fields in parsed["mcpServers"].items():
                if not isinstance(name, str) or not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}", name
                ):
                    raise ValueError(
                        "MCP service names require 1-100 letters, digits, dots, underscores or hyphens"
                    )
                if name.casefold() in names:
                    raise McpConflict("An MCP service with this name already exists")
                names.add(name.casefold())
                config, description = self._validate_config(
                    principal, fields, old_config
                )
                staged.append(
                    (service_id or "mcp_" + uuid4().hex, name, config, description)
                )
            for identifier, name, config, description in staged:
                self.database.execute(
                    """INSERT INTO workspace_mcp_services
                    (tenant_id,id,owner_id,name,description,scope,enabled,encrypted_config,recipients,revision,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,1,?) ON CONFLICT(tenant_id,id) DO UPDATE SET
                    name=excluded.name,description=excluded.description,enabled=excluded.enabled,
                    encrypted_config=excluded.encrypted_config,recipients=excluded.recipients,
                    revision=workspace_mcp_services.revision+1,updated_at=excluded.updated_at""",
                    (
                        principal.tenant_id,
                        identifier,
                        old_row["owner_id"] if old_row else principal.user_id,
                        name,
                        description,
                        scope,
                        int(enabled),
                        self._cipher.encrypt(json.dumps(config).encode()).decode(),
                        json.dumps(sorted(set(recipients))),
                        time(),
                    ),
                )
        return [self.get(principal, item[0]) for item in staged]

    def _resolved(self, config):
        headers = dict(config.get("headers", {}))
        env = {
            name: self.allowed_env[name]
            for name in [
                *config.get("env_from", []),
                *config.get("optional_env_from", []),
            ]
        }
        for name, value in config.get("env", {}).items():
            match = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", value)
            env[name] = self.allowed_env[match[1]] if match else value
        headers.update(
            {
                key: self.allowed_env[name]
                for key, name in config.get("headers_from", {}).items()
            }
        )
        if config.get("bearer_token_env"):
            headers["Authorization"] = (
                "Bearer " + self.allowed_env[config["bearer_token_env"]]
            )
        return env, headers

    @asynccontextmanager
    async def _session(self, principal, config):
        if config["transport"] != "stdio":
            self.http_endpoints.validate(config["url"])
        env, headers = self._resolved(config)
        async with AsyncExitStack() as stack:
            if config["transport"] == "stdio":
                if not self.allow_stdio or not self.is_admin(principal):
                    raise PermissionError(
                        "stdio MCP execution requires an enabled administrator"
                    )
                errlog = await stack.enter_async_context(
                    await anyio.open_file(os.devnull, "w")
                )
                streams = await stack.enter_async_context(
                    stdio_client(
                        StdioServerParameters(
                            command=config["command"],
                            args=config.get("args", []),
                            cwd=config.get("cwd"),
                            env=env,
                        ),
                        errlog=errlog.wrapped,
                    )
                )
            elif config["transport"] == "sse":
                streams = await stack.enter_async_context(
                    sse_client(
                        config["url"],
                        headers=headers,
                        timeout=config["timeout"],
                        sse_read_timeout=config["timeout"],
                        httpx_client_factory=self.http_endpoints.client,
                    )
                )
            else:
                client = await stack.enter_async_context(
                    self.http_endpoints.client(
                        headers=headers,
                        timeout=httpx2.Timeout(config["timeout"]),
                    )
                )
                streams = await stack.enter_async_context(
                    streamable_http_client(
                        config["url"],
                        http_client=client,
                        max_sse_event_size=1024 * 1024,
                    )
                )
            session = await stack.enter_async_context(
                ClientSession(
                    streams[0],
                    streams[1],
                    read_timeout_seconds=config["timeout"],
                )
            )
            await session.initialize()
            yield session, [*env.values(), *headers.values()]

    async def _tools(self, session, config, secrets):
        tools, cursor = [], None
        for _ in range(10):
            result = await session.list_tools(
                params=mcp_types.PaginatedRequestParams(cursor=cursor)
                if cursor
                else None
            )
            tools.extend(
                _sanitize(
                    tool.model_dump(mode="json", by_alias=True, exclude_none=True),
                    secrets,
                )
                for tool in result.tools
            )
            if len(tools) > 200:
                raise McpConnectionError(
                    "MCP service exceeded the 200-tool discovery limit"
                )
            cursor = result.next_cursor
            if not cursor:
                allowed = config.get("allow_tools")
                read_only = set(config.get("read_only_tools", ()))
                return [
                    {
                        **tool,
                        "requires_write_approval": (
                            tool["name"] not in read_only
                            or tool.get("annotations", {}).get("readOnlyHint")
                            is not True
                        ),
                    }
                    for tool in tools
                    if allowed is None or tool["name"] in allowed
                ]
        raise McpConnectionError("MCP discovery exceeded its pagination limit")

    def _recheck(self, principal, service_id, revision):
        latest = self._use(principal, service_id)
        if latest["revision"] != revision:
            raise McpConflict("MCP configuration changed during the operation")

    async def discover(self, principal, service_id):
        """Initialize a real session and discover its current allowed tools."""
        row = self._use(principal, service_id)
        config, started = self._config(row), perf_counter()
        try:
            async with asyncio.timeout(config["timeout"] + 5):
                async with self._session(principal, config) as (session, secrets):
                    tools = await self._tools(session, config, secrets)
            self._recheck(principal, service_id, row["revision"])
            result = {
                "connected": True,
                "tools": tools,
                "latency_ms": round((perf_counter() - started) * 1000),
                "revision": row["revision"],
                "tested_at": time(),
            }
            if len(json.dumps(result).encode()) > MAX_RESULT_BYTES:
                raise McpConnectionError("MCP discovery result exceeds its size limit")
            self.database.execute(
                "UPDATE workspace_mcp_services SET discovery=? WHERE tenant_id=? AND id=? AND revision=?",
                (json.dumps(result), principal.tenant_id, service_id, row["revision"]),
            )
            return result
        except (PermissionError, McpConflict, McpConnectionError):
            raise
        except ExceptionGroup as error:
            if failure := _policy_failure(error):
                raise failure from None
            raise McpConnectionError(
                "MCP connection or tool discovery failed; check the server and saved credentials"
            ) from None
        except (
            TimeoutError,
            OSError,
            ValueError,
            RuntimeError,
            httpx2.HTTPError,
            MCPError,
            anyio.EndOfStream,
            anyio.BrokenResourceError,
        ):
            raise McpConnectionError(
                "MCP connection or tool discovery failed; check the server and saved credentials"
            ) from None

    async def invoke(
        self,
        principal,
        service_id,
        tool_name,
        arguments,
        *,
        allow_write=False,
        request_write=None,
        expected_revision=None,
    ):
        """Call a freshly discovered allowed tool, checking access before and after.

        Tools outside the configured read policy require a write request handler
        or explicit allow_write permission. Tool arguments cannot grant permission.
        """
        row = self._use(principal, service_id)
        if expected_revision is not None and row["revision"] != expected_revision:
            raise McpConflict("MCP service changed since the operation was reviewed")
        config, started = self._config(row), perf_counter()
        if (
            not isinstance(arguments, dict)
            or len(json.dumps(arguments).encode()) > 65536
        ):
            raise ValueError("MCP tool arguments must be a JSON object below 64 KiB")
        try:
            async with asyncio.timeout(config["timeout"] + 5):
                async with self._session(principal, config) as (session, secrets):
                    tools = await self._tools(session, config, secrets)
                    tool = next(
                        (tool for tool in tools if tool["name"] == tool_name), None
                    )
                    if tool is None:
                        raise PermissionError(
                            "MCP tool is not currently available in this service"
                        )
                    if tool["requires_write_approval"]:
                        if request_write:
                            self._recheck(principal, service_id, row["revision"])
                            operation = await request_write(
                                service_id, tool_name, arguments, row["revision"]
                            )
                            if operation.get("result") is not None:
                                return {
                                    **operation["result"],
                                    "operation_id": operation["id"],
                                }
                            return {
                                "service_id": service_id,
                                "tool_name": tool_name,
                                "operation_id": operation["id"],
                                "status": "approval_required"
                                if operation["status"] == "pending"
                                else "unknown"
                                if operation["status"] == "unknown"
                                else "error",
                                "result": {
                                    "operation_id": operation["id"],
                                    "status": operation["status"],
                                    "requires_confirmation": operation["status"]
                                    == "pending",
                                    "error": operation.get("error"),
                                },
                                "latency_ms": round((perf_counter() - started) * 1000),
                            }
                        if not allow_write:
                            raise PermissionError(
                                "This MCP tool requires explicit write permission"
                            )
                    self._recheck(principal, service_id, row["revision"])
                    result = await session.call_tool(tool_name, arguments)
                    payload = _sanitize(
                        result.model_dump(
                            mode="json", by_alias=True, exclude_none=True
                        ),
                        secrets,
                    )
            try:
                self._recheck(principal, service_id, row["revision"])
            except (KeyError, PermissionError, McpConflict):
                if allow_write and tool["requires_write_approval"]:
                    raise McpConnectionError(
                        "MCP action may have executed, but access changed before its receipt could be returned; check the destination before retrying"
                    ) from None
                raise
            if len(json.dumps(payload).encode()) > MAX_RESULT_BYTES:
                raise McpConnectionError("MCP tool output exceeded the 256 KiB limit")
            return {
                "service_id": service_id,
                "tool_name": tool_name,
                "status": "error" if payload.get("isError") else "success",
                "result": payload,
                "latency_ms": round((perf_counter() - started) * 1000),
            }
        except (PermissionError, McpConflict, McpConnectionError):
            raise
        except ExceptionGroup as error:
            if failure := _policy_failure(error):
                raise failure from None
            raise McpConnectionError(
                "MCP tool execution failed; the service did not return a valid result"
            ) from None
        except (
            TimeoutError,
            OSError,
            ValueError,
            RuntimeError,
            httpx2.HTTPError,
            MCPError,
            anyio.EndOfStream,
            anyio.BrokenResourceError,
        ):
            raise McpConnectionError(
                "MCP tool execution failed; the service did not return a valid result"
            ) from None

    def selection(self, principal, ids=None):
        """Resolve enabled owned/assigned services for explicit or autonomous use."""
        selected = (
            self.list(principal)
            if ids is None
            else [self.get(principal, identifier) for identifier in dict.fromkeys(ids)]
        )
        if ids is not None and any(not service["enabled"] for service in selected):
            raise PermissionError("A selected MCP service is disabled")
        return [service for service in selected if service["enabled"]][:10]

    async def agent_tools(
        self,
        principal,
        ids=None,
        *,
        allow_write=False,
        evidence_sink=None,
        request_write=None,
    ):
        """Return a real tool catalog and a per-run trace-sink tool factory.

        Call this before building an AgentWindow, append the JSON catalog to its
        instruction and use the returned factory with the window's trace sink.
        """
        selected = self.selection(principal, ids)
        catalog = []
        for service in selected:
            try:
                discovery = service["discovery"] or await self.discover(
                    principal, service["id"]
                )
            except McpConnectionError:
                if ids is not None:
                    raise
                catalog.append(
                    {
                        "service_id": service["id"],
                        "name": service["name"],
                        "tools": [],
                        "unavailable": "Connection failed; this service cannot be used in this turn.",
                    }
                )
                continue
            catalog.append(
                {
                    "service_id": service["id"],
                    "name": service["name"],
                    "tools": discovery["tools"],
                }
            )
        allowed = {
            service["service_id"]: service["name"]
            for service in catalog
            if service["tools"]
        }

        def factory(trace_sink):
            async def mcp_call(
                service_id: str, tool_name: str, arguments: dict
            ) -> dict:
                """Call an available MCP service tool using its exact catalog arguments."""
                try:
                    if service_id not in allowed:
                        raise PermissionError(
                            "MCP service was not available in this turn"
                        )
                    result = await self.invoke(
                        principal,
                        service_id,
                        tool_name,
                        arguments,
                        allow_write=allow_write,
                        request_write=request_write,
                    )
                    evidence = (
                        _tool_evidence(service_id, tool_name, result["result"])
                        if result["status"] == "success"
                        else ()
                    )
                    if evidence_sink:
                        for item in evidence:
                            evidence_sink(item)
                    trace_sink(
                        ToolTrace(
                            "mcp_call",
                            {"service_id": service_id, "tool_name": tool_name},
                            result["status"],
                            evidence_ids=tuple(item.id for item in evidence),
                            latency_ms=result["latency_ms"],
                            metadata={
                                "service_name": allowed[service_id],
                                "operation_id": result.get("operation_id"),
                                "result": result["result"],
                            },
                        )
                    )
                    encoded = json.dumps(result["result"], ensure_ascii=False)
                    return {
                        "status": result["status"],
                        "operation_id": result.get("operation_id"),
                        "evidence": [
                            {
                                "id": item.id,
                                "title": item.title,
                                "content": item.content,
                                "source_url": item.source_url,
                            }
                            for item in evidence
                        ],
                        "result": encoded[:8000],
                        "truncated": len(encoded) > 8000,
                    }
                except (PermissionError, KeyError, ValueError):
                    trace_sink(
                        ToolTrace(
                            "mcp_call",
                            {"service_id": service_id, "tool_name": tool_name},
                            "error",
                            error="MCP tool is unavailable or not permitted",
                            metadata={
                                "service_name": allowed.get(service_id, "未授权服务")
                            },
                        )
                    )
                    return {
                        "status": "error",
                        "error": "MCP tool is unavailable or not permitted",
                    }

            return (mcp_call,) if selected else ()

        return catalog, factory


def _tool_evidence(service_id, tool_name, payload):
    """Normalize returned search passages or a bounded opaque tool receipt.

    URLs alone never create evidence. Each entry retains text from this exact
    successful MCP result; stable IDs are computed from the returned content.
    """
    structured = payload.get("structuredContent", {})
    results = structured.get("results") if isinstance(structured, dict) else None
    if not isinstance(results, list):
        results = [
            {"title": tool_name, "content": json.dumps(payload, ensure_ascii=False)}
        ]
    evidence = []
    for item in results[:4]:
        if not isinstance(item, dict) or not isinstance(item.get("content"), str):
            continue
        content = item["content"]
        url = item.get("contentUrl")
        if not isinstance(url, str) or urlsplit(url).scheme not in {"http", "https"}:
            url = None
        identifier = (
            "MCP_"
            + hashlib.sha256((service_id + tool_name + content).encode()).hexdigest()[
                :24
            ]
        )
        evidence.append(
            Evidence(
                identifier,
                str(item.get("title") or tool_name)[:300],
                content[:1800],
                source_url=url,
                metadata={
                    "kind": "mcp",
                    "service_id": service_id,
                    "tool_name": tool_name,
                    "truncated": len(content) > 1800,
                },
            )
        )
    return tuple(evidence)
