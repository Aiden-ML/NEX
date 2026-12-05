"""Durable, owner-scoped confirmation receipts for Agent writes and MCP calls."""

import asyncio
import json
from time import time
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from agentic_rag.runtime.mcp_services import McpConnectionError


class WriteOperations:
    """Execute each reviewed payload at most once, rechecking current resources.

    A pending operation expires after 15 minutes. An interrupted external call
    becomes unknown and is never automatically replayed. Approval cannot edit
    stored arguments or widen the authenticated account's resource access.
    """

    def __init__(self, database, workspace, personal_space, mcp_services=None):
        self.db, self.workspace, self.space, self.mcp = (
            database,
            workspace,
            personal_space,
            mcp_services,
        )
        database.execute("""CREATE TABLE IF NOT EXISTS workspace_write_operations (
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,owner_id TEXT NOT NULL,
            chat_id TEXT NOT NULL REFERENCES workspace_records(id) ON DELETE CASCADE,
            run_id TEXT NOT NULL,kind TEXT NOT NULL,arguments TEXT NOT NULL,status TEXT NOT NULL,
            result TEXT,error TEXT,created_at DOUBLE PRECISION NOT NULL,updated_at DOUBLE PRECISION NOT NULL,
            expires_at DOUBLE PRECISION NOT NULL,lease_until DOUBLE PRECISION)""")

    def _row(self, principal, chat_id, identifier):
        self.workspace.get(principal, "chat", chat_id)
        return self.db.fetch_one(
            "SELECT * FROM workspace_write_operations WHERE tenant_id=? AND owner_id=? AND chat_id=? AND id=?",
            (principal.tenant_id, principal.user_id, chat_id, identifier),
        )

    def _expire(self, principal, chat_id):
        now = time()
        self.db.execute(
            "UPDATE workspace_write_operations SET status='expired',updated_at=? WHERE tenant_id=? AND owner_id=? AND chat_id=? AND status='pending' AND expires_at<?",
            (now, principal.tenant_id, principal.user_id, chat_id, now),
        )
        self.db.execute(
            "UPDATE workspace_write_operations SET status='unknown',error='Execution was interrupted; do not retry automatically',updated_at=? WHERE tenant_id=? AND owner_id=? AND chat_id=? AND status='executing' AND lease_until<?",
            (now, principal.tenant_id, principal.user_id, chat_id, now),
        )

    @staticmethod
    def _public(row):
        return {
            key: json.loads(row[key])
            if key in {"arguments", "result"} and row[key]
            else row[key]
            for key in (
                "id",
                "run_id",
                "kind",
                "arguments",
                "status",
                "result",
                "error",
                "created_at",
                "expires_at",
            )
        }

    def list(self, principal, chat_id):
        """List this chat owner's recent operations, including exact reviewable arguments."""
        self.workspace.get(principal, "chat", chat_id)
        self._expire(principal, chat_id)
        return [
            self._public(row)
            for row in self.db.fetch_all(
                "SELECT * FROM workspace_write_operations WHERE tenant_id=? AND owner_id=? AND chat_id=? ORDER BY created_at DESC,id DESC LIMIT 50",
                (principal.tenant_id, principal.user_id, chat_id),
            )
        ]

    def get(self, principal, chat_id, identifier):
        """Read a receipt in the same account/chat scope; foreign IDs are missing."""
        self._expire(principal, chat_id)
        return self._public(self._row(principal, chat_id, identifier))

    def _create(self, principal, chat_id, run_id, kind, arguments):
        with self.workspace.transaction(principal, chat_id):
            return self._create_once(principal, chat_id, run_id, kind, arguments)

    def _create_once(self, principal, chat_id, run_id, kind, arguments):
        """Coalesce the same requested effect within a run, including uncertain prior attempts."""
        self.workspace.get(principal, "chat", chat_id)
        encoded_arguments = json.dumps(arguments, ensure_ascii=False, allow_nan=False)
        if (
            kind not in {"personal_text", "mcp_call"}
            or len(encoded_arguments.encode("utf-8")) > 256 * 1024
        ):
            raise ValueError("Unsupported or oversized write operation")
        effect = {key: value for key, value in arguments.items() if key != "revision"}
        for previous in self.db.fetch_all(
            "SELECT id,arguments FROM workspace_write_operations WHERE tenant_id=? AND owner_id=? AND chat_id=? AND run_id=? AND kind=?",
            (principal.tenant_id, principal.user_id, chat_id, run_id, kind),
        ):
            saved = json.loads(previous["arguments"])
            if {
                key: value for key, value in saved.items() if key != "revision"
            } == effect:
                return previous["id"]
        identifier, now = "operation_" + uuid4().hex, time()
        self.db.execute(
            "INSERT INTO workspace_write_operations (id,tenant_id,owner_id,chat_id,run_id,kind,arguments,status,created_at,updated_at,expires_at) VALUES (?,?,?,?,?,?,?,'pending',?,?,?)",
            (
                identifier,
                principal.tenant_id,
                principal.user_id,
                chat_id,
                run_id,
                kind,
                encoded_arguments,
                now,
                now,
                now + 900,
            ),
        )
        return identifier

    async def submit(self, principal, chat_id, run_id, kind, arguments, permission):
        """Reject read-only writes, request explicit confirmation, or execute an automatic write."""
        if permission not in {"confirm_write", "auto_write"}:
            raise PermissionError("Read-only mode forbids writes")
        identifier = await run_in_threadpool(
            self._create, principal, chat_id, run_id, kind, arguments
        )
        if permission == "auto_write":
            return await self.decide(principal, chat_id, identifier, True)
        return await run_in_threadpool(self.get, principal, chat_id, identifier)

    def _claim(self, principal, chat_id, identifier, approve):
        with self.db.document_transaction(
            principal.tenant_id, "write-operation:" + identifier
        ):
            self._expire(principal, chat_id)
            row = self._row(principal, chat_id, identifier)
            if row["status"] != "pending":
                return False, self._public(row)
            self.db.execute(
                "UPDATE workspace_write_operations SET status=?,updated_at=?,lease_until=? WHERE id=?",
                (
                    "executing" if approve else "rejected",
                    time(),
                    time() + 180 if approve else None,
                    identifier,
                ),
            )
            return approve, self._public(self._row(principal, chat_id, identifier))

    def _finish(self, principal, chat_id, identifier, status, result=None, error=None):
        with self.db.document_transaction(
            principal.tenant_id, "write-operation:" + identifier
        ):
            row = self._row(principal, chat_id, identifier)
            if row["status"] != "executing":
                return self._public(row)
            self.db.execute(
                "UPDATE workspace_write_operations SET status=?,result=?,error=?,updated_at=?,lease_until=NULL WHERE id=?",
                (
                    status,
                    json.dumps(result) if result is not None else None,
                    error,
                    time(),
                    identifier,
                ),
            )
            return self._public(self._row(principal, chat_id, identifier))

    async def decide(self, principal, chat_id, identifier, approve):
        """Apply this user's decision once; repeat requests only return the retained receipt."""
        execute, operation = await run_in_threadpool(
            self._claim, principal, chat_id, identifier, approve
        )
        if not execute:
            return operation
        try:
            if operation["kind"] == "personal_text":
                result = await run_in_threadpool(
                    self.space.write_text, principal, identifier, operation["arguments"]
                )
            else:
                if self.mcp is None:
                    raise PermissionError("MCP service is unavailable")
                arguments = operation["arguments"]
                result = await self.mcp.invoke(
                    principal,
                    arguments["service_id"],
                    arguments["tool_name"],
                    arguments["arguments"],
                    allow_write=True,
                    expected_revision=arguments["revision"],
                )
            status = "failed" if result.get("status") == "error" else "succeeded"
            return await run_in_threadpool(
                self._finish, principal, chat_id, identifier, status, result
            )
        except McpConnectionError:
            return await run_in_threadpool(
                self._finish,
                principal,
                chat_id,
                identifier,
                "unknown",
                error="MCP 请求可能已执行，但未取得可确认的回执；请核对目标，不要自动重试。",
            )
        except (KeyError, PermissionError, ValueError):
            return await run_in_threadpool(
                self._finish,
                principal,
                chat_id,
                identifier,
                "failed",
                error="Resource access or directory/service revision changed; review a new request",
            )
        except asyncio.CancelledError:
            await run_in_threadpool(
                self._finish,
                principal,
                chat_id,
                identifier,
                "unknown",
                error="Execution was interrupted; check the destination before retrying",
            )
            raise
        except Exception:
            await run_in_threadpool(
                self._finish,
                principal,
                chat_id,
                identifier,
                "unknown",
                error="No definitive execution receipt was received; do not retry automatically",
            )
            raise
