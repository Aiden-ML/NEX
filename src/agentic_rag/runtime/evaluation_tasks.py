"""Persist evaluation task definitions, leases and automatic execution receipts."""

import asyncio
import json
import logging
from time import time
from types import SimpleNamespace
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from agentic_rag.contracts import Principal
from agentic_rag.runtime.evaluation_runner import MAX_BACKGROUND_CASES
from agentic_rag.runtime.workspace_schedule import ScheduleRule

LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 45
HEARTBEAT_SECONDS = 10


class EvaluationLeaseLost(ValueError):
    """An expired or superseded attempt cannot start another model call."""


class EvaluationTasks:
    """Run fixed datasets/models/presets with durable claims and no overlap per task.

    A crash or timeout leaves an interrupted receipt. It never silently retries
    that scheduled occurrence. New occurrences remain eligible while enabled.
    Pausing stops future claims; already running model requests finish normally.
    """

    def __init__(self, database, runner, is_admin, notices):
        self.db, self.runner, self.is_admin, self.notices = (
            database,
            runner,
            is_admin,
            notices,
        )
        for statement in (
            """CREATE TABLE IF NOT EXISTS evaluation_tasks (
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,owner_id TEXT NOT NULL,
            payload TEXT NOT NULL,revision INTEGER NOT NULL,enabled INTEGER NOT NULL,
            next_due DOUBLE PRECISION,active_run TEXT,active_until DOUBLE PRECISION,
            updated_at DOUBLE PRECISION NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS evaluation_task_attempts (
            id TEXT PRIMARY KEY,task_id TEXT NOT NULL,caller_id TEXT NOT NULL,
            payload TEXT NOT NULL,status TEXT NOT NULL,evaluation_run_id TEXT,
            error_code TEXT,created_at DOUBLE PRECISION NOT NULL,finished_at DOUBLE PRECISION)""",
            """CREATE TABLE IF NOT EXISTS evaluation_attempt_traces (
            attempt_id TEXT NOT NULL,trace_id TEXT NOT NULL,ordinal INTEGER NOT NULL,
            PRIMARY KEY(attempt_id,trace_id),UNIQUE(attempt_id,ordinal))""",
        ):
            database.execute(statement)

    def _owned(self, principal, task_id):
        if not self.is_admin(principal):
            raise PermissionError("Evaluation task administrator access is required")
        return self.db.fetch_one(
            "SELECT * FROM evaluation_tasks WHERE tenant_id=? AND id=?",
            (principal.tenant_id, task_id),
        )

    def _public(self, row):
        return {
            "id": row["id"],
            "owner_id": row["owner_id"],
            "payload": json.loads(row["payload"]),
            "revision": row["revision"],
            "enabled": bool(row["enabled"]),
            "next_due": row["next_due"],
            "running": bool(row["active_run"] and row["active_until"] > time()),
        }

    def list(self, principal):
        """List actual definitions in the administrator's tenant."""
        if not self.is_admin(principal):
            raise PermissionError("Evaluation task administrator access is required")
        self.recover_expired(principal.tenant_id)
        return [
            self._public(row)
            for row in self.db.fetch_all(
                "SELECT * FROM evaluation_tasks WHERE tenant_id=? ORDER BY updated_at DESC LIMIT 200",
                (principal.tenant_id,),
            )
        ]

    def validate(self, principal, payload):
        """Check model and preset access, then freeze the bounded dataset if configured."""
        if not self.is_admin(principal):
            raise PermissionError("Evaluation task administrator access is required")
        cases = self.runner.service.list_cases(
            principal, dataset_id=payload["dataset_id"]
        )
        if not 1 <= len(cases) <= MAX_BACKGROUND_CASES:
            raise ValueError("Evaluation tasks require one to fifty stored cases")
        self.runner.execution(principal, SimpleNamespace(**payload["execution"]))
        gate_id = payload["execution"].get("gate_preset_id")
        if payload.get("ci_enabled") and (payload.get("schedule") or not gate_id):
            raise ValueError(
                "CI tasks require a saved quality gate and no timer schedule"
            )
        if gate_id:
            self.runner.presets.gate(principal, gate_id)
        if getattr(self.runner, "datasets", None):
            self.runner.datasets.freeze(principal, payload["dataset_id"])

    def save(self, principal, payload, task_id=None, revision=None):
        """Create or replace an idle task and freeze its dataset in the same transaction."""
        enabled = payload["enabled"]
        schedule = payload["schedule"]
        next_due = (
            ScheduleRule.model_validate(schedule).next_due(time())
            if enabled and schedule
            else None
        )
        if enabled and schedule and next_due is None:
            raise ValueError("The next evaluation schedule must be in the future")
        task_id = task_id or f"evaltask_{uuid4().hex}"
        with self.db.document_transaction(principal.tenant_id, task_id):
            if revision is not None:
                row = self._owned(principal, task_id)
                if row["revision"] != revision:
                    raise ValueError("Evaluation task changed; reload before saving")
                if row["active_run"] and row["active_until"] > time():
                    raise ValueError("Evaluation task is running")
            self.validate(principal, payload)
            if revision is None:
                self.db.execute(
                    "INSERT INTO evaluation_tasks(id,tenant_id,owner_id,payload,revision,enabled,next_due,updated_at) VALUES (?,?,?,?,1,?,?,?)",
                    (
                        task_id,
                        principal.tenant_id,
                        principal.user_id,
                        json.dumps(payload),
                        int(enabled),
                        next_due,
                        time(),
                    ),
                )
            else:
                self.db.execute(
                    "UPDATE evaluation_tasks SET payload=?,enabled=?,next_due=?,revision=revision+1,owner_id=?,updated_at=? WHERE id=?",
                    (
                        json.dumps(payload),
                        int(enabled),
                        next_due,
                        principal.user_id,
                        time(),
                        task_id,
                    ),
                )
            return self._public(self._owned(principal, task_id))

    def availability(self, principal, task_id, enabled):
        """Pause/resume future executions, retaining any current run and previous receipts."""
        with self.db.document_transaction(principal.tenant_id, task_id):
            row = self._owned(principal, task_id)
            payload = json.loads(row["payload"])
            if enabled:
                self.validate(principal, payload)
            due = (
                ScheduleRule.model_validate(payload["schedule"]).next_due(time())
                if enabled and payload["schedule"]
                else None
            )
            if enabled and payload["schedule"] and due is None:
                raise ValueError("Scheduled occurrence is in the past; edit the task")
            payload["enabled"] = enabled
            self.db.execute(
                "UPDATE evaluation_tasks SET payload=?,enabled=?,next_due=?,revision=revision+1,updated_at=? WHERE id=?",
                (json.dumps(payload), int(enabled), due, time(), task_id),
            )
            return self._public(self._owned(principal, task_id))

    def attempts(self, principal, task_id):
        """Return the newest actual attempts, including immutable execution definitions."""
        self._owned(principal, task_id)
        self.recover_expired(principal.tenant_id)
        return [
            dict(row)
            | {
                "payload": json.loads(row["payload"]),
                "trace_ids": [
                    trace["trace_id"]
                    for trace in self.db.fetch_all(
                        "SELECT trace_id FROM evaluation_attempt_traces WHERE attempt_id=? ORDER BY ordinal",
                        (row["id"],),
                    )
                ],
            }
            for row in self.db.fetch_all(
                "SELECT * FROM evaluation_task_attempts WHERE task_id=? ORDER BY created_at DESC,id DESC LIMIT 50",
                (task_id,),
            )
        ]

    def reserve(self, principal, task_id, *, scheduled_due=None, trigger=None):
        """Persist a unique claim before inference; stale scheduled reads cannot duplicate work."""
        with self.db.document_transaction(principal.tenant_id, task_id):
            row = self._owned(principal, task_id)
            now = time()
            if scheduled_due is not None and not row["enabled"]:
                return None
            if not row["enabled"]:
                raise PermissionError("Evaluation task is paused")
            if scheduled_due is not None and (
                row["next_due"] != scheduled_due or scheduled_due > now
            ):
                return None
            if row["active_run"] and row["active_until"] > now:
                if scheduled_due is not None:
                    return None
                raise ValueError("Evaluation task is already running")
            if row["active_run"]:
                self.db.execute(
                    "UPDATE evaluation_task_attempts SET status='interrupted',error_code='lease_expired',finished_at=? WHERE id=? AND status='running'",
                    (now, row["active_run"]),
                )
            payload = json.loads(row["payload"])
            if trigger is not None:
                payload["trigger"] = trigger
            run_id = f"evalattempt_{uuid4().hex}"
            due = row["next_due"]
            enabled = True
            if scheduled_due is not None:
                due = ScheduleRule.model_validate(payload["schedule"]).next_due(now)
                enabled = due is not None
            self.db.execute(
                "INSERT INTO evaluation_task_attempts(id,task_id,caller_id,payload,status,created_at) VALUES (?,?,?,?,'running',?)",
                (run_id, task_id, principal.user_id, json.dumps(payload), now),
            )
            self.db.execute(
                "UPDATE evaluation_tasks SET active_run=?,active_until=?,next_due=?,enabled=? WHERE id=?",
                (run_id, now + LEASE_SECONDS, due, int(enabled), task_id),
            )
            return run_id, payload

    def _renew(self, principal, task_id, run_id):
        with self.db.document_transaction(principal.tenant_id, task_id):
            row = self._owned(principal, task_id)
            if row["active_run"] != run_id or row["active_until"] <= time():
                raise EvaluationLeaseLost("Evaluation attempt lost its execution lease")
            self.db.execute(
                "UPDATE evaluation_tasks SET active_until=? WHERE id=? AND active_run=?",
                (time() + LEASE_SECONDS, task_id, run_id),
            )

    def _progress(self, principal, task_id, run_id, trace_id):
        """Attach only the current operator's real, persisted case trace to its live attempt."""
        with self.db.document_transaction(principal.tenant_id, task_id):
            self._renew(principal, task_id, run_id)
            self.runner.service.get_trace(principal, trace_id)
            ordinal = self.db.fetch_one(
                "SELECT COUNT(*) count FROM evaluation_attempt_traces WHERE attempt_id=?",
                (run_id,),
            )["count"]
            self.db.execute(
                "INSERT INTO evaluation_attempt_traces VALUES (?,?,?)",
                (run_id, trace_id, ordinal),
            )

    async def _heartbeat(self, principal, task_id, run_id):
        while True:
            await asyncio.sleep(HEARTBEAT_SECONDS)
            await run_in_threadpool(self._renew, principal, task_id, run_id)

    def recover_expired(self, tenant_id=None):
        """Retain interrupted receipts even for paused/manual jobs; never replay their occurrence."""
        clause = " AND tenant_id=?" if tenant_id else ""
        rows = self.db.fetch_all(
            "SELECT id,tenant_id FROM evaluation_tasks WHERE active_run IS NOT NULL AND active_until<=?"
            + clause
            + " LIMIT 100",
            (time(), tenant_id) if tenant_id else (time(),),
        )
        for candidate in rows:
            with self.db.document_transaction(candidate["tenant_id"], candidate["id"]):
                row = self.db.fetch_one(
                    "SELECT * FROM evaluation_tasks WHERE tenant_id=? AND id=?",
                    (candidate["tenant_id"], candidate["id"]),
                )
                if not row["active_run"] or row["active_until"] > time():
                    continue
                run_id = row["active_run"]
                self.db.execute(
                    "UPDATE evaluation_task_attempts SET status='interrupted',error_code='lease_expired',finished_at=? WHERE id=? AND status='running'",
                    (time(), run_id),
                )
                self.db.execute(
                    "UPDATE evaluation_tasks SET active_run=NULL,active_until=NULL WHERE id=? AND active_run=?",
                    (row["id"], run_id),
                )
                self.notices.notify(
                    Principal(row["tenant_id"], row["owner_id"]),
                    kind="evaluation",
                    title=f"评测任务：{json.loads(row['payload'])['name']}",
                    content="执行已中断，已保存的用例 Trace 保留；本次任务未自动重试。",
                    href="/evaluations",
                    dedup_key=run_id,
                )

    async def execute(self, principal, task_id, *, scheduled_due=None):
        """Execute one claimed task through the shared real-model runner and retain outcome."""
        claim = await run_in_threadpool(
            self.reserve, principal, task_id, scheduled_due=scheduled_due
        )
        if claim is None:
            return None
        run_id, payload = claim
        return await self.execute_claim(principal, task_id, run_id, payload)

    async def execute_claim(self, principal, task_id, run_id, payload):
        """Execute an already persisted claim, including a CI claim committed before its HTTP receipt."""
        status, error, evaluation = "failed", None, None
        heartbeat = asyncio.create_task(self._heartbeat(principal, task_id, run_id))
        try:
            self.validate(principal, payload)
            options = SimpleNamespace(**payload["execution"], gate=None)
            async with asyncio.timeout(950):
                result = await self.runner.dataset(
                    principal,
                    payload["dataset_id"],
                    options,
                    max_cases=MAX_BACKGROUND_CASES,
                    before_case=lambda: self._renew(principal, task_id, run_id),
                    on_trace=lambda trace_id: self._progress(
                        principal, task_id, run_id, trace_id
                    ),
                )
            evaluation = result.id
            status = "gate_failed" if result.passed is False else "succeeded"
        except asyncio.CancelledError:
            status, error = "interrupted", "cancelled"
            raise
        except EvaluationLeaseLost:
            status, error = "interrupted", "lease_lost"
        except TimeoutError:
            status, error = "interrupted", "timeout"
        except Exception as failure:
            error = getattr(failure, "code", None) or type(failure).__name__
            LOGGER.exception("Evaluation task attempt failed: %s", error)
        finally:
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            with self.db.document_transaction(principal.tenant_id, task_id):
                row = self._owned(principal, task_id)
                if row["active_run"] == run_id:
                    self.db.execute(
                        "UPDATE evaluation_task_attempts SET status=?,evaluation_run_id=?,error_code=?,finished_at=? WHERE id=?",
                        (status, evaluation, error, time(), run_id),
                    )
                    self.db.execute(
                        "UPDATE evaluation_tasks SET active_run=NULL,active_until=NULL WHERE id=? AND active_run=?",
                        (task_id, run_id),
                    )
                    self.notices.notify(
                        principal,
                        kind="evaluation",
                        title=f"评测任务：{payload['name']}",
                        content=f"执行结果：{status}"
                        + (f"；运行 {evaluation}" if evaluation else ""),
                        href="/evaluations",
                        dedup_key=run_id,
                    )
        return next(
            attempt
            for attempt in self.attempts(principal, task_id)
            if attempt["id"] == run_id
        )

    async def poll(self):
        """Dispatch persisted due tasks under each owner's current administrator/model access."""
        while True:
            try:
                await run_in_threadpool(self.recover_expired)
                rows = await run_in_threadpool(
                    self.db.fetch_all,
                    "SELECT id,tenant_id,owner_id,next_due FROM evaluation_tasks WHERE enabled=1 AND next_due<=? ORDER BY next_due LIMIT 10",
                    (time(),),
                )
                for row in rows:
                    owner = Principal(row["tenant_id"], row["owner_id"])
                    if not self.is_admin(owner):
                        self.db.execute(
                            "UPDATE evaluation_tasks SET enabled=0,next_due=NULL WHERE id=?",
                            (row["id"],),
                        )
                        continue
                    await self.execute(owner, row["id"], scheduled_due=row["next_due"])
            except Exception:
                LOGGER.exception("Evaluation task dispatch failed")
            await asyncio.sleep(2)
