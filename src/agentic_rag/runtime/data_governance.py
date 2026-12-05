"""Tenant-owned additive redaction policies, immutable audit and scoped cleaning snapshots."""

import json
from dataclasses import replace
from time import time
from uuid import uuid4

from agentic_rag.data_platform.cleaning import CleaningError


class GovernanceConflict(ValueError):
    """The policy changed; reload its revision before saving."""


EXTRA_RULES = {
    "mask_credentials": (
        ("api_secret", r"\bsk-[A-Za-z0-9_-]{12,}"),
        ("bearer_secret", r"(?i)\bBearer\s+[A-Za-z0-9_.~+/=-]{12,}"),
        ("database_secret", r"(?i)\bpostgres(?:ql)?://[^\s<>\"']+"),
    ),
    "mask_bank": (("bank_candidate", r"(?<!\d)\d{16,19}(?!\d)"),),
}


class DataGovernance:
    """Keep built-in PII and tenant ACLs mandatory; opt in to additional fixed rules.

    Additive rules never accept caller regular expressions or relax the existing
    worker policy. Changes affect future processing/rebuilds; stored originals
    and already published versions are not silently rewritten.
    """

    def __init__(self, database, is_admin):
        self.db, self.is_admin = database, is_admin
        database.execute("""CREATE TABLE IF NOT EXISTS data_governance_policies (
            tenant_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,payload TEXT NOT NULL)""")
        database.execute("""CREATE TABLE IF NOT EXISTS data_governance_events (
            id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,actor_id TEXT NOT NULL,
            revision INTEGER NOT NULL,payload TEXT NOT NULL,created_at DOUBLE PRECISION NOT NULL)""")

    def policy(self, tenant_id):
        """Read a worker-safe snapshot, including a truthful unconfigured revision zero."""
        try:
            row = self.db.fetch_one(
                "SELECT * FROM data_governance_policies WHERE tenant_id=?", (tenant_id,)
            )
        except KeyError:
            return {"revision": 0, "mask_credentials": False, "mask_bank": False}
        return {"revision": row["revision"], **json.loads(row["payload"])}

    def require_admin(self, principal):
        if not self.is_admin(principal):
            raise PermissionError("Data governance requires an administrator")

    def inspect(self, principal):
        """Return current policy and safe historical changes in this tenant only."""
        self.require_admin(principal)
        return {
            "policy": self.policy(principal.tenant_id),
            "mandatory": [
                "tenant_acl",
                "authorized_views",
                "email",
                "phone_cn",
                "id_card_cn",
            ],
            "audit": [
                {**dict(row), "payload": json.loads(row["payload"])}
                for row in self.db.fetch_all(
                    "SELECT id,actor_id,revision,payload,created_at FROM data_governance_events WHERE tenant_id=? ORDER BY created_at DESC,id DESC LIMIT 100",
                    (principal.tenant_id,),
                )
            ],
        }

    def save(self, principal, payload, revision):
        """Atomically save a strict additive rule set and its audit, preserving baseline rules."""
        self.require_admin(principal)
        if set(payload) != set(EXTRA_RULES) or any(
            type(value) is not bool for value in payload.values()
        ):
            raise ValueError("Unsupported redaction policy")
        with self.db.document_transaction(principal.tenant_id, "data-governance"):
            if self.policy(principal.tenant_id)["revision"] != revision:
                raise GovernanceConflict(
                    "Governance policy changed; reload before saving"
                )
            encoded = json.dumps(payload)
            self.db.execute(
                "INSERT INTO data_governance_policies VALUES (?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET revision=excluded.revision,payload=excluded.payload",
                (principal.tenant_id, revision + 1, encoded),
            )
            self.db.execute(
                "INSERT INTO data_governance_events VALUES (?,?,?,?,?,?)",
                (
                    "governance_" + uuid4().hex,
                    principal.tenant_id,
                    principal.user_id,
                    revision + 1,
                    encoded,
                    time(),
                ),
            )
        return self.inspect(principal)


class GovernedCleaner:
    """Resolve one tenant policy at document start, retaining the existing cleaner and proofs."""

    def __init__(self, base, governance):
        self.base, self.governance = base, governance

    def clean(self, text):
        """Keep legacy unscoped callers on the deployment's existing base policy."""
        return self.base.clean(text)

    def for_principal(self, principal):
        """Freeze additional rules for this document; metadata cannot override its identity."""
        policy = self.governance.policy(principal.tenant_id)
        if policy["revision"] == 0:
            return self.base
        patterns = tuple(
            rule for key, rules in EXTRA_RULES.items() if policy[key] for rule in rules
        )
        return _PolicySnapshot(self.base.with_redactions(patterns), policy["revision"])


class _PolicySnapshot:
    """Attach effective governance revision to successful and rejected section reports."""

    def __init__(self, cleaner, revision):
        self.cleaner, self.revision = cleaner, revision

    def report(self, report):
        return replace(
            report, policy_version=f"{report.policy_version}+governance-{self.revision}"
        )

    def clean(self, text):
        try:
            result = self.cleaner.clean(text)
        except CleaningError as error:
            if error.report is not None:
                error.report = self.report(error.report)
            raise
        return replace(result, report=self.report(result.report))
