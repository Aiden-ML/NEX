"""Authenticated CI intake with atomic idempotency and immutable build receipts."""

import json
from time import time


class EvaluationCiConflict(ValueError):
    """Reload a changed task, or use a new request key for a genuinely new build."""


class EvaluationCi:
    """Bind one CI request key to one persisted evaluation attempt.

    The current account must remain an administrator. New requests require an
    enabled CI task, exact revision and enabled saved quality gate. Duplicates
    return their original outcome, even after pause/edit, without reserving or
    replaying model calls. Build references are audit labels, not attestations of
    deployed source. Existing bearer authentication remains the only authority.
    """

    def __init__(self, tasks):
        self.tasks, self.db = tasks, tasks.db
        self.db.execute("""CREATE TABLE IF NOT EXISTS evaluation_ci_requests (
            tenant_id TEXT NOT NULL,task_id TEXT NOT NULL,request_key TEXT NOT NULL,
            context_json TEXT NOT NULL,attempt_id TEXT NOT NULL,created_at DOUBLE PRECISION NOT NULL,
            PRIMARY KEY(tenant_id,task_id,request_key))""")

    def _request(self, principal, task_id, key):
        return self.db.fetch_one(
            "SELECT * FROM evaluation_ci_requests WHERE tenant_id=? AND task_id=? AND request_key=?",
            (principal.tenant_id, task_id, key),
        )

    def _receipt(self, principal, task_id, request, *, deduplicated=False):
        context = json.loads(request["context_json"])
        if context["caller_id"] != principal.user_id:
            raise PermissionError("CI request belongs to another executing account")
        attempt = self.db.fetch_one(
            "SELECT * FROM evaluation_task_attempts WHERE task_id=? AND id=?",
            (task_id, request["attempt_id"]),
        )
        gate_passed = None
        if attempt["evaluation_run_id"]:
            gate_passed = self.tasks.runner.service.get_run(
                principal, attempt["evaluation_run_id"]
            ).passed
        return {
            "request_key": request["request_key"],
            "task_id": task_id,
            "task_revision": context["revision"],
            "external_run_id": context["external_run_id"],
            "source_ref": context["source_ref"],
            "attempt_id": attempt["id"],
            "status": attempt["status"],
            "evaluation_run_id": attempt["evaluation_run_id"],
            "gate_passed": gate_passed,
            "error_code": attempt["error_code"],
            "created_at": attempt["created_at"],
            "finished_at": attempt["finished_at"],
            "trace_ids": [
                row["trace_id"]
                for row in self.db.fetch_all(
                    "SELECT trace_id FROM evaluation_attempt_traces WHERE attempt_id=? ORDER BY ordinal",
                    (attempt["id"],),
                )
            ],
            "deduplicated": deduplicated,
        }

    def claim(self, principal, task_id, fields):
        """Commit intake and model reservation together; return receipt and optional new claim."""
        self.tasks._owned(principal, task_id)
        self.tasks.recover_expired(principal.tenant_id)
        context = {**fields, "caller_id": principal.user_id}
        key = context.pop("request_key")
        encoded = json.dumps(context, sort_keys=True)
        with self.db.document_transaction(principal.tenant_id, task_id):
            task = self.tasks._owned(principal, task_id)
            try:
                previous = self._request(principal, task_id, key)
            except KeyError:
                previous = None
            if previous is not None:
                if previous["context_json"] != encoded:
                    raise EvaluationCiConflict(
                        "This request key is already bound to different build inputs"
                    )
                return self._receipt(
                    principal, task_id, previous, deduplicated=True
                ), None
            if task["revision"] != fields["revision"]:
                raise EvaluationCiConflict(
                    "CI task revision changed; review the current configuration"
                )
            payload = json.loads(task["payload"])
            if not payload.get("ci_enabled"):
                raise EvaluationCiConflict("This task does not accept CI triggers")
            if not task["enabled"]:
                raise PermissionError("CI task is paused")
            self.tasks.validate(principal, payload)
            if task["active_run"]:
                raise EvaluationCiConflict("Another attempt is active for this task")
            claim = self.tasks.reserve(
                principal,
                task_id,
                trigger={"kind": "ci", "request_key": key, **context},
            )
            self.db.execute(
                "INSERT INTO evaluation_ci_requests VALUES (?,?,?,?,?,?)",
                (principal.tenant_id, task_id, key, encoded, claim[0], time()),
            )
            return self._receipt(
                principal, task_id, self._request(principal, task_id, key)
            ), claim

    def receipt(self, principal, task_id, key):
        """Poll an owned build without replaying it, including an interrupted prior process."""
        self.tasks._owned(principal, task_id)
        self.tasks.recover_expired(principal.tenant_id)
        return self._receipt(principal, task_id, self._request(principal, task_id, key))
