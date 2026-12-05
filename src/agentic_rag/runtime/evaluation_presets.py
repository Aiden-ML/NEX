"""Immutable tenant evaluation prompt and quality-gate versions."""

import json
from time import time
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.evaluation.rules import CUSTOM_METRIC

QUALITY_METRICS = (
    "correctness",
    "answer_relevance",
    "context_relevance",
    "groundedness",
    "citation_precision",
    "citation_recall",
    "precision_at_k",
    "recall_at_k",
    "case_coverage",
)


class EvaluationPresets:
    """Save reproducible versions; disabling prevents future selection, not history reads.

    HTTP routes supply the evaluation administrator dependency. Version conflicts
    reject the new record rather than overwriting definitions used by old traces.
    """

    def __init__(self, database) -> None:
        self.db = database
        database.execute("""CREATE TABLE IF NOT EXISTS evaluation_presets (
            id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, kind TEXT NOT NULL,
            name TEXT NOT NULL, version INTEGER NOT NULL, payload TEXT NOT NULL,
            enabled INTEGER NOT NULL, created_by TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
            UNIQUE(tenant_id,kind,name,version))""")

    def list(self, principal: Principal, kind: str) -> list[dict]:
        """Return up to 200 stored definitions for the current tenant and kind."""
        return [
            self._public(row)
            for row in self.db.fetch_all(
                "SELECT * FROM evaluation_presets WHERE tenant_id=? AND kind=? ORDER BY created_at DESC,id DESC LIMIT 200",
                (principal.tenant_id, kind),
            )
        ]

    def _public(self, row):
        return {
            "id": row["id"],
            "kind": row["kind"],
            "name": row["name"],
            "version": row["version"],
            "payload": json.loads(row["payload"]),
            "enabled": bool(row["enabled"]),
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }

    def get(
        self, principal: Principal, kind: str, preset_id: str, *, require_enabled=False
    ) -> dict:
        """Resolve one exact version; foreign IDs are missing, disabled execution is denied."""
        row = self.db.fetch_one(
            "SELECT * FROM evaluation_presets WHERE tenant_id=? AND kind=? AND id=?",
            (principal.tenant_id, kind, preset_id),
        )
        if require_enabled and not row["enabled"]:
            raise PermissionError("Evaluation preset is disabled")
        return self._public(row)

    def create(
        self, principal: Principal, kind: str, name: str, version: int, payload: dict
    ) -> dict:
        """Append an immutable version; a duplicate name/version raises ValueError."""
        with self.db.document_transaction(
            principal.tenant_id, f"evaluation-preset:{kind}:{name}"
        ):
            if self.db.fetch_all(
                "SELECT id FROM evaluation_presets WHERE tenant_id=? AND kind=? AND name=? AND version=?",
                (principal.tenant_id, kind, name, version),
            ):
                raise ValueError("This preset name and version already exists")
            identifier = f"evalpreset_{uuid4().hex}"
            self.db.execute(
                """INSERT INTO evaluation_presets
                (id,tenant_id,kind,name,version,payload,enabled,created_by,created_at)
                VALUES (?,?,?,?,?,?,1,?,?)""",
                (
                    identifier,
                    principal.tenant_id,
                    kind,
                    name,
                    version,
                    json.dumps(payload),
                    principal.user_id,
                    time(),
                ),
            )
            return self.get(principal, kind, identifier)

    def create_gate(self, principal, name, version, minimums):
        """Snapshot every custom rule version referenced by an immutable gate."""
        evaluators = []
        for metric in minimums:
            if metric in QUALITY_METRICS:
                continue
            if not CUSTOM_METRIC.fullmatch(metric):
                raise ValueError("Gate references an unsupported quality metric")
            rule = self.get(
                principal,
                "evaluator",
                metric.removeprefix("custom:"),
                require_enabled=True,
            )
            evaluators.append(
                {key: rule[key] for key in ("id", "name", "version", "payload")}
            )
        payload = {"minimums": minimums}
        if evaluators:
            payload["evaluators"] = evaluators
        return self.create(principal, "gate", name, version, payload)

    def gate(self, principal, preset_id):
        """Recheck availability of a gate and all exact custom rule versions before execution."""
        gate = self.get(principal, "gate", preset_id, require_enabled=True)
        for evaluator in gate["payload"].get("evaluators", []):
            self.get(principal, "evaluator", evaluator["id"], require_enabled=True)
        return gate

    def enable(
        self, principal: Principal, kind: str, preset_id: str, enabled: bool
    ) -> dict:
        """Change availability without modifying the immutable definition/version."""
        with self.db.document_transaction(principal.tenant_id, preset_id):
            self.get(principal, kind, preset_id)
            self.db.execute(
                "UPDATE evaluation_presets SET enabled=? WHERE id=?",
                (int(enabled), preset_id),
            )
            return self.get(principal, kind, preset_id)
