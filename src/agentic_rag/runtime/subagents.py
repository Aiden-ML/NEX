"""Persistent Subagent definitions, caller-scoped execution and delegation receipts."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from time import perf_counter, time
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from fastapi.encoders import jsonable_encoder
from starlette.concurrency import run_in_threadpool

from agentic_rag.agent.service import AgentExecution, AgentService, AgentWindow
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.contracts import Principal, ToolTrace
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase

if TYPE_CHECKING:
    from agentic_rag.runtime.models import ModelServices


class SubagentConflict(ValueError):
    """A definition changed or this account already has an active invocation."""


@dataclass(frozen=True, slots=True)
class SubagentDeclaration:
    """Server-only description for registering a native child in one FastAgent app.

    Register runtime_name with instruction, selected model connection, no history,
    and the caller's authorized business tools. Do not start another FastAgent
    lifecycle inside the parent tool. Recheck through begin_delegated before use.
    """

    id: str
    runtime_name: str
    name: str
    description: str
    instruction: str
    model_connection_id: str | None
    revision: int
    timeout_seconds: int


@dataclass(frozen=True, slots=True)
class SubagentRunTicket:
    """One reserved run with the exact definition and caller-authorized model."""

    id: str
    declaration: SubagentDeclaration
    model_id: str
    task: str
    started_at: float
    agent: AgentService = field(repr=False, compare=False)


class Subagents:
    """Keep definitions and results tenant/account scoped and enforce current access.

    Sharing a definition grants its use, not its owner's model/data permissions.
    The caller needs separate access to the configured model and business tools.
    Definitions use revision checks; disabling or revoking one rejects subsequent
    execution and suppresses an in-flight result if access changed before return.
    """

    def __init__(
        self,
        database: SQLiteDatabase | PostgresDatabase,
        models: ModelServices,
        is_admin: Callable[[Principal], bool],
        member_exists: Callable[[Principal, str], bool] | None = None,
        service_access: Callable[..., bool] | None = None,
    ):
        self.database, self.models = database, models
        self.is_admin, self.member_exists = is_admin, member_exists
        self.service_access = service_access
        with database.document_transaction("workspace-subagents-schema", "v1"):
            for statement in (
                """CREATE TABLE IF NOT EXISTS workspace_subagents (
                    tenant_id TEXT NOT NULL,id TEXT NOT NULL,owner_id TEXT NOT NULL,
                    name TEXT NOT NULL,role_key TEXT NOT NULL,description TEXT NOT NULL,
                    instructions TEXT NOT NULL,model_connection_id TEXT,scope TEXT NOT NULL,
                    enabled INTEGER NOT NULL,recipients TEXT NOT NULL,timeout_seconds INTEGER NOT NULL,
                    revision INTEGER NOT NULL,updated_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY(tenant_id,id))""",
                """CREATE TABLE IF NOT EXISTS workspace_subagent_runs (
                    tenant_id TEXT NOT NULL,id TEXT NOT NULL,subagent_id TEXT NOT NULL,
                    caller_id TEXT NOT NULL,definition_revision INTEGER NOT NULL,task TEXT NOT NULL,
                    model_id TEXT NOT NULL,status TEXT NOT NULL,result TEXT,error_code TEXT,
                    created_at DOUBLE PRECISION NOT NULL,finished_at DOUBLE PRECISION,
                    expires_at DOUBLE PRECISION NOT NULL,PRIMARY KEY(tenant_id,id))""",
                """CREATE INDEX IF NOT EXISTS idx_subagent_run_caller ON workspace_subagent_runs
                    (tenant_id,caller_id,subagent_id,created_at,id)""",
            ):
                database.execute(statement)

    def _manager(self, principal, row):
        return (
            row["scope"] == "personal" and row["owner_id"] == principal.user_id
        ) or (row["scope"] == "enterprise" and self.is_admin(principal))

    def _visible(self, principal, row):
        legacy = principal.user_id in json.loads(row["recipients"])
        return self._manager(principal, row) or (
            row["scope"] == "enterprise"
            and (
                self.service_access(principal, "subagent", row["id"], legacy)
                if self.service_access
                else legacy
            )
        )

    def _row(self, principal, subagent_id):
        row = self.database.fetch_one(
            "SELECT * FROM workspace_subagents WHERE tenant_id=? AND id=?",
            (principal.tenant_id, subagent_id),
        )
        if not self._visible(principal, row):
            raise PermissionError("Subagent is not assigned to this account")
        return row

    def _active(self, principal, subagent_id):
        row = self._row(principal, subagent_id)
        if not row["enabled"]:
            raise PermissionError("Subagent is disabled")
        return row

    def _public(self, principal, row, available_models=None):
        manager = self._manager(principal, row)
        if available_models is None:
            available_models = self.models.selection(principal)
        configured = row["model_connection_id"]
        model_available = (
            any(item["id"] == configured for item in available_models["models"])
            if configured
            else bool(available_models["selected_id"])
        )
        return {
            key: row[key]
            for key in (
                "id",
                "name",
                "role_key",
                "description",
                "instructions",
                "model_connection_id",
                "scope",
                "timeout_seconds",
                "revision",
                "updated_at",
            )
        } | {
            "enabled": bool(row["enabled"]),
            "can_manage": manager,
            "can_run": bool(row["enabled"]) and model_available,
            "recipients": json.loads(row["recipients"]) if manager else [],
        }

    def list(self, principal):
        """List only visible definitions and report model availability for this caller."""
        rows = self.database.fetch_all(
            "SELECT * FROM workspace_subagents WHERE tenant_id=? AND (owner_id=? OR scope='enterprise') ORDER BY updated_at DESC,id",
            (principal.tenant_id, principal.user_id),
        )
        models = self.models.selection(principal)
        return [
            self._public(principal, row, models)
            for row in rows
            if self._visible(principal, row)
        ]

    def get(self, principal, subagent_id):
        """Read a visible definition; another tenant/unknown ID raises KeyError."""
        return self._public(principal, self._row(principal, subagent_id))

    def save(self, principal, fields, *, subagent_id=None, revision=None):
        """Save validated fields, preserving ownership and rejecting stale editors.

        Only admins create/assign enterprise definitions. Scope is immutable.
        A configured model must currently be usable by the saving manager, but
        this does not grant that model to recipients of the Subagent definition.
        """
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,47}", fields["role_key"]):
            raise ValueError(
                "Subagent role key must use lowercase letters, digits and hyphens"
            )
        if fields["scope"] not in {"personal", "enterprise"}:
            raise ValueError("Invalid Subagent scope")
        if fields["scope"] == "enterprise" and not self.is_admin(principal):
            raise PermissionError("Enterprise Subagents require an administrator")
        if fields["scope"] == "personal" and fields["recipients"]:
            raise ValueError("Only enterprise Subagents can be assigned")
        if self.member_exists and any(
            not self.member_exists(principal, member) for member in fields["recipients"]
        ):
            raise ValueError("Recipients must belong to this organization")
        if fields["model_connection_id"]:
            self.models.agent(principal, fields["model_connection_id"])
        if subagent_id is not None and revision is None:
            raise ValueError("Editing a Subagent requires its current revision")
        subagent_id = subagent_id or "subagent_" + uuid4().hex
        with self.database.document_transaction(
            principal.tenant_id, "subagent:" + subagent_id
        ):
            if revision is not None:
                old = self._row(principal, subagent_id)
                if not self._manager(principal, old):
                    raise PermissionError("Subagent editing requires its manager")
                if old["revision"] != revision:
                    raise SubagentConflict("Subagent changed; reload before saving")
                if old["scope"] != fields["scope"]:
                    raise ValueError("Subagent scope cannot change after creation")
            self.database.execute(
                """INSERT INTO workspace_subagents
                (tenant_id,id,owner_id,name,role_key,description,instructions,model_connection_id,scope,enabled,recipients,timeout_seconds,revision,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1,?) ON CONFLICT(tenant_id,id) DO UPDATE SET
                name=excluded.name,role_key=excluded.role_key,description=excluded.description,
                instructions=excluded.instructions,model_connection_id=excluded.model_connection_id,
                enabled=excluded.enabled,recipients=excluded.recipients,timeout_seconds=excluded.timeout_seconds,
                revision=workspace_subagents.revision+1,updated_at=excluded.updated_at""",
                (
                    principal.tenant_id,
                    subagent_id,
                    principal.user_id,
                    fields["name"],
                    fields["role_key"],
                    fields["description"],
                    fields["instructions"],
                    fields["model_connection_id"],
                    fields["scope"],
                    int(fields["enabled"]),
                    json.dumps(sorted(set(fields["recipients"]))),
                    fields["timeout_seconds"],
                    time(),
                ),
            )
        return self.get(principal, subagent_id)

    @staticmethod
    def _declaration(row):
        return SubagentDeclaration(
            row["id"],
            "nex_sub_" + row["id"].removeprefix("subagent_"),
            row["name"],
            row["description"],
            row["instructions"],
            row["model_connection_id"],
            row["revision"],
            row["timeout_seconds"],
        )

    def selection(self, principal, subagent_ids: tuple[str, ...] | None):
        """Select up to ten enabled, usable children for explicit or autonomous use."""
        if subagent_ids is None:
            return [
                self._declaration(self._active(principal, item["id"]))
                for item in self.list(principal)
                if item["can_run"]
            ][:10]
        selected = [
            self._active(principal, item) for item in dict.fromkeys(subagent_ids)
        ]
        for row in selected:
            self.models.agent(principal, row["model_connection_id"])
        return [self._declaration(row) for row in selected]

    def begin_delegated(self, principal, subagent_id, task):
        """Reserve a caller-owned run after current Subagent/model checks.

        A ticket is for native same-application delegation or a standalone run.
        It must be finalized with finish_delegated even on timeout/cancellation.
        The returned AgentService must never be run under an active parent lock.
        """
        if not task.strip() or len(task) > 20000:
            raise ValueError("A Subagent task must contain 1-20000 characters")
        with self.database.document_transaction(
            principal.tenant_id, "subagent-run:" + principal.user_id + ":" + subagent_id
        ):
            row = self._active(principal, subagent_id)
            agent = self.models.agent(principal, row["model_connection_id"])
            now = time()
            self._recover(principal, subagent_id, now)
            active = self.database.fetch_all(
                "SELECT id FROM workspace_subagent_runs WHERE tenant_id=? AND caller_id=? AND subagent_id=? AND status='running'",
                (principal.tenant_id, principal.user_id, subagent_id),
            )
            if active:
                raise SubagentConflict(
                    "This account already has a running invocation of this Subagent"
                )
            run_id = "subrun_" + uuid4().hex
            self.database.execute(
                """INSERT INTO workspace_subagent_runs
                (tenant_id,id,subagent_id,caller_id,definition_revision,task,model_id,status,created_at,expires_at)
                VALUES (?,?,?,?,?,?,?,'running',?,?)""",
                (
                    principal.tenant_id,
                    run_id,
                    subagent_id,
                    principal.user_id,
                    row["revision"],
                    task,
                    agent.model_id,
                    now,
                    now + row["timeout_seconds"] + 30,
                ),
            )
        return SubagentRunTicket(
            run_id, self._declaration(row), agent.model_id, task, perf_counter(), agent
        )

    def finish_delegated(
        self,
        principal,
        ticket: SubagentRunTicket,
        execution: AgentExecution | None = None,
        *,
        error_code=None,
    ):
        """Persist actual output or a safe failure and suppress revoked output."""
        status, result = "failed", None
        if execution is not None:
            try:
                self._active(principal, ticket.declaration.id)
                self.models.agent(principal, ticket.declaration.model_connection_id)
                result = jsonable_encoder(execution)
                status = "succeeded" if execution.status == "success" else "partial"
            except (PermissionError, KeyError, CapabilityError):
                error_code = "permission_changed"
        if error_code == "cancelled":
            status = "interrupted"
        self.database.execute(
            """UPDATE workspace_subagent_runs SET status=?,result=?,error_code=?,finished_at=?
            WHERE tenant_id=? AND id=? AND caller_id=? AND subagent_id=? AND status='running'""",
            (
                status,
                json.dumps(result) if result is not None else None,
                error_code,
                time(),
                principal.tenant_id,
                ticket.id,
                principal.user_id,
                ticket.declaration.id,
            ),
        )
        return self.run_record(principal, ticket.id)

    async def run(self, principal, subagent_id, task):
        """Execute a standalone child through the existing model/Agent implementation."""
        ticket = await run_in_threadpool(
            self.begin_delegated, principal, subagent_id, task
        )
        try:
            async with asyncio.timeout(ticket.declaration.timeout_seconds):
                execution = await ticket.agent.run_window(
                    AgentWindow(
                        task,
                        instruction="\nSubagent instructions:\n"
                        + ticket.declaration.instruction,
                    ),
                    principal,
                )
            return await run_in_threadpool(
                self.finish_delegated, principal, ticket, execution
            )
        except asyncio.CancelledError:
            await run_in_threadpool(
                self.finish_delegated, principal, ticket, error_code="cancelled"
            )
            raise
        except (TimeoutError, CapabilityError) as error:
            code = "timeout" if isinstance(error, TimeoutError) else error.code
            return await run_in_threadpool(
                self.finish_delegated, principal, ticket, error_code=code
            )
        except Exception:  # noqa: BLE001 - Persist a safe failure and release the run reservation.
            return await run_in_threadpool(
                self.finish_delegated, principal, ticket, error_code="execution_failed"
            )

    def tool(
        self,
        principal,
        selected: list[SubagentDeclaration],
        trace_sink,
        native_invoke: Callable[[SubagentDeclaration, str], Awaitable[AgentExecution]],
        result_sink: Callable[[AgentExecution], None] | None = None,
    ):
        """Build a delegate tool bound to native children of the active FastAgent app.

        native_invoke must invoke an already registered child, not run()/another
        FastAgent lifecycle. result_sink lets the parent merge child evidence for
        citation verification. Access is checked at invocation and before return.
        """
        allowed = {item.id: item for item in selected}

        async def call_subagent(subagent_id: str, task: str) -> dict[str, Any]:
            """Delegate a complete task to an available Subagent by its catalog ID."""
            if subagent_id not in allowed:
                raise PermissionError("Subagent was not available in this turn")
            ticket = await run_in_threadpool(
                self.begin_delegated, principal, subagent_id, task
            )
            try:
                if ticket.declaration.revision != allowed[subagent_id].revision:
                    raise SubagentConflict(
                        "Subagent definition changed; start a new turn"
                    )
                async with asyncio.timeout(ticket.declaration.timeout_seconds):
                    execution = await native_invoke(ticket.declaration, task)
                record = await run_in_threadpool(
                    self.finish_delegated, principal, ticket, execution
                )
                if record["result"] is not None and result_sink:
                    result_sink(execution)
            except asyncio.CancelledError:
                await run_in_threadpool(
                    self.finish_delegated, principal, ticket, error_code="cancelled"
                )
                raise
            except (TimeoutError, CapabilityError, SubagentConflict) as error:
                code = (
                    "timeout"
                    if isinstance(error, TimeoutError)
                    else error.code
                    if isinstance(error, CapabilityError)
                    else "definition_changed"
                )
                record = await run_in_threadpool(
                    self.finish_delegated, principal, ticket, error_code=code
                )
            except Exception:  # noqa: BLE001 - Never expose native provider errors to the caller.
                record = await run_in_threadpool(
                    self.finish_delegated,
                    principal,
                    ticket,
                    error_code="execution_failed",
                )
            result = record["result"]
            trace_sink(
                ToolTrace(
                    "call_subagent",
                    {"subagent_id": subagent_id, "task": task},
                    "success"
                    if record["status"] == "succeeded"
                    else "partial"
                    if record["status"] == "partial"
                    else "error",
                    evidence_ids=tuple(
                        item["id"] for item in result["response"]["evidence"]
                    )
                    if result
                    else (),
                    error=record["error_code"],
                    latency_ms=(perf_counter() - ticket.started_at) * 1000,
                    prompt_tokens=result.get("prompt_tokens") if result else None,
                    completion_tokens=result.get("completion_tokens")
                    if result
                    else None,
                    metadata={
                        "name": ticket.declaration.name,
                        "run_id": ticket.id,
                        "model_id": ticket.model_id,
                        "revision": ticket.declaration.revision,
                        "child_trace": result["response"]["trace"] if result else [],
                    },
                )
            )
            return {
                "status": record["status"],
                "run_id": ticket.id,
                "response": result["response"] if result else None,
                "error_code": record["error_code"],
            }

        return call_subagent

    def _recover(self, principal, subagent_id, now):
        self.database.execute(
            "UPDATE workspace_subagent_runs SET status='interrupted',error_code='execution_lost',finished_at=? WHERE tenant_id=? AND caller_id=? AND subagent_id=? AND status='running' AND expires_at<?",
            (now, principal.tenant_id, principal.user_id, subagent_id, now),
        )

    def run_record(self, principal, run_id):
        """Return only this caller's saved receipt, never another caller's answer."""
        row = self.database.fetch_one(
            "SELECT * FROM workspace_subagent_runs WHERE tenant_id=? AND caller_id=? AND id=?",
            (principal.tenant_id, principal.user_id, run_id),
        )
        return {
            key: row[key]
            for key in (
                "id",
                "subagent_id",
                "definition_revision",
                "task",
                "model_id",
                "status",
                "error_code",
                "created_at",
                "finished_at",
            )
        } | {"result": json.loads(row["result"]) if row["result"] else None}

    def runs(self, principal, subagent_id, *, offset=0, limit=50):
        """Read the caller's paginated history while this definition remains visible."""
        self._row(principal, subagent_id)
        self._recover(principal, subagent_id, time())
        rows = self.database.fetch_all(
            "SELECT id FROM workspace_subagent_runs WHERE tenant_id=? AND caller_id=? AND subagent_id=? ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",
            (principal.tenant_id, principal.user_id, subagent_id, limit, offset),
        )
        return [self.run_record(principal, row["id"]) for row in rows]
