"""Persist authorized SKILL.md instructions and expose request-scoped skill tools."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from time import time
from uuid import uuid4

from fast_agent.skills.registry import SkillRegistry

from agentic_rag.contracts import Principal, ToolTrace
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase


class SkillConflict(ValueError):
    """The edited skill changed since the client read it."""


class Skills:
    """Keep private skills owner-only and enterprise skills explicitly assigned.

    Enterprise managers can edit enterprise definitions in their own tenant,
    never another member's private definitions. Disabling or revoking a skill
    takes effect on the next tool read, including in an already running turn.
    SKILL.md is parsed by Fast Agent. This instruction catalog does not grant
    shell execution or additional business-resource access.
    """

    def __init__(
        self,
        database: SQLiteDatabase | PostgresDatabase,
        is_admin: Callable[[Principal], bool],
        member_exists: Callable[[Principal, str], bool] | None = None,
    ):
        self.database, self.is_admin = database, is_admin
        self.member_exists = member_exists
        with database.document_transaction("workspace-skills-schema", "v1"):
            database.execute("""CREATE TABLE IF NOT EXISTS workspace_skills (
                tenant_id TEXT NOT NULL, id TEXT NOT NULL, owner_id TEXT NOT NULL,
                scope TEXT NOT NULL, manifest TEXT NOT NULL, name TEXT NOT NULL,
                description TEXT NOT NULL, enabled INTEGER NOT NULL, recipients TEXT NOT NULL,
                revision INTEGER NOT NULL, updated_at DOUBLE PRECISION NOT NULL,
                PRIMARY KEY(tenant_id,id)
            )""")

    def _manager(self, principal, row):
        return (
            row["scope"] == "personal" and row["owner_id"] == principal.user_id
        ) or (row["scope"] == "enterprise" and self.is_admin(principal))

    def _visible(self, principal, row):
        return self._manager(principal, row) or (
            row["scope"] == "enterprise"
            and principal.user_id in json.loads(row["recipients"])
        )

    def _row(self, principal: Principal, skill_id: str):
        row = self.database.fetch_one(
            "SELECT * FROM workspace_skills WHERE tenant_id=? AND id=?",
            (principal.tenant_id, skill_id),
        )
        if not self._visible(principal, row):
            raise PermissionError("Skill is not assigned to this account")
        return row

    def _public(self, principal, row):
        manager = self._manager(principal, row)
        return {
            key: row[key]
            for key in (
                "id",
                "name",
                "description",
                "scope",
                "manifest",
                "revision",
                "updated_at",
            )
        } | {
            "enabled": bool(row["enabled"]),
            "can_manage": manager,
            "recipients": json.loads(row["recipients"]) if manager else [],
        }

    def list(self, principal: Principal):
        """List only visible instructions, without other users' private drafts."""
        rows = self.database.fetch_all(
            "SELECT * FROM workspace_skills WHERE tenant_id=? ORDER BY updated_at DESC,id",
            (principal.tenant_id,),
        )
        return [
            self._public(principal, row)
            for row in rows
            if self._visible(principal, row)
        ]

    def get(self, principal: Principal, skill_id: str):
        """Return current authorized content; unknown tenant/ID raises KeyError."""
        return self._public(principal, self._row(principal, skill_id))

    def save(
        self,
        principal: Principal,
        *,
        manifest: str,
        scope: str,
        enabled: bool,
        recipients: list[str],
        skill_id: str | None = None,
        revision: int | None = None,
    ):
        """Validate and save instructions atomically; stale edits raise SkillConflict.

        Personal definitions cannot grant recipients. Only tenant administrators
        can create, change or assign enterprise definitions. Identities and names
        are resolved on the server; the client supplies no owner or tenant.
        """
        parsed, error = SkillRegistry.parse_manifest_text(manifest)
        if not parsed or error or not parsed.body.strip():
            raise ValueError(
                "SKILL.md requires name, description and instruction content"
            )
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?", parsed.name):
            raise ValueError(
                "Skill name must contain lowercase letters, digits or hyphens (1-64)"
            )
        if len(parsed.description) > 1000 or len(manifest.encode()) > 65536:
            raise ValueError("Skill manifest exceeds its content limit")
        if scope not in {"personal", "enterprise"} or (
            scope == "personal" and recipients
        ):
            raise ValueError("Only enterprise skills can be assigned to members")
        if scope == "enterprise" and not self.is_admin(principal):
            raise PermissionError("Only administrators can manage enterprise skills")
        if (
            recipients
            and self.member_exists
            and any(not self.member_exists(principal, member) for member in recipients)
        ):
            raise ValueError("Skill recipients must belong to this organization")
        if skill_id is not None and revision is None:
            raise ValueError("Editing a skill requires its current revision")
        skill_id = skill_id or "skill_" + uuid4().hex
        with self.database.document_transaction(
            principal.tenant_id, "skill:" + skill_id
        ):
            owner = principal.user_id
            if revision is not None:
                row = self._row(principal, skill_id)
                if not self._manager(principal, row):
                    raise PermissionError("Skill editing is not allowed")
                if revision != row["revision"]:
                    raise SkillConflict("Skill changed; reload before saving")
                if scope != row["scope"] and row["owner_id"] != principal.user_id:
                    raise PermissionError("Only the owner can change skill scope")
                if row["scope"] == "enterprise" and not self.is_admin(principal):
                    raise PermissionError(
                        "Only administrators can manage enterprise skills"
                    )
                owner = row["owner_id"]
            elif not skill_id.startswith("skill_"):
                raise ValueError("Invalid skill identifier")
            self.database.execute(
                """INSERT INTO workspace_skills
                (tenant_id,id,owner_id,scope,manifest,name,description,enabled,recipients,revision,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,1,?) ON CONFLICT(tenant_id,id) DO UPDATE SET
                scope=excluded.scope,manifest=excluded.manifest,name=excluded.name,
                description=excluded.description,enabled=excluded.enabled,recipients=excluded.recipients,
                revision=workspace_skills.revision+1,updated_at=excluded.updated_at""",
                (
                    principal.tenant_id,
                    skill_id,
                    owner,
                    scope,
                    manifest,
                    parsed.name,
                    parsed.description,
                    int(enabled),
                    json.dumps(sorted(set(recipients))),
                    time(),
                ),
            )
        return self.get(principal, skill_id)

    def selection(self, principal: Principal, skill_ids: tuple[str, ...] | None):
        """Resolve explicit selection, or the enabled visible catalog for auto use."""
        if skill_ids is None:
            return [item for item in self.list(principal) if item["enabled"]][:50]
        chosen = [
            self.get(principal, skill_id) for skill_id in dict.fromkeys(skill_ids)
        ]
        if any(not item["enabled"] for item in chosen):
            raise ValueError("A selected skill is disabled")
        return chosen

    def tool(self, principal: Principal, selected: list[dict], trace_sink):
        """Create a function tool limited to this turn's catalog and current ACLs."""
        allowed = {item["id"] for item in selected}

        def read_skill(skill_id: str) -> dict:
            """Load an available skill's full instructions before applying its workflow.

            skill_id must be an ID from the available skills catalog. Skills
            guide the answer and do not expand file, tool or data permissions.
            """
            try:
                if skill_id not in allowed:
                    raise PermissionError("Skill was not available in this turn")
                item = self.get(principal, skill_id)
                if not item["enabled"]:
                    raise PermissionError("Skill is disabled")
                parsed, _ = SkillRegistry.parse_manifest_text(item["manifest"])
                assert parsed is not None
                trace_sink(
                    ToolTrace(
                        "read_skill",
                        {"skill_id": skill_id},
                        "success",
                        metadata={"name": item["name"], "revision": item["revision"]},
                    )
                )
                return {"name": item["name"], "instructions": parsed.body}
            except (KeyError, PermissionError):
                trace_sink(
                    ToolTrace(
                        "read_skill",
                        {"skill_id": skill_id},
                        "error",
                        error="Skill is no longer available",
                    )
                )
                return {"error": "Skill is no longer available"}

        return read_skill
