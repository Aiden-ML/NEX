"""Encrypted API model connections, effective account access and service requests."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from collections.abc import Callable
from time import perf_counter, time
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet, InvalidToken

from agentic_rag.agent.service import AgentService
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.providers.model import ModelConnection
from agentic_rag.runtime.usage import UsageMeter


class ModelConflict(ValueError):
    """An editor or reviewer submitted an outdated model/request state."""


class ModelProviderError(ValueError):
    """A provider request failed; messages must never contain its credentials/body."""


async def _provider_payload(client, method, url, headers, body=None):
    """Bound provider metadata/test responses to 2 MiB without reflecting errors."""
    async with client.stream(method, url, headers=headers, json=body) as response:
        if not response.is_success:
            raise ModelProviderError(
                f"Model provider returned HTTP {response.status_code}"
            )
        content = bytearray()
        async for chunk in response.aiter_bytes():
            if len(content) + len(chunk) > 2 * 1024 * 1024:
                raise ModelProviderError(
                    "Model provider response exceeded its size limit"
                )
            content.extend(chunk)
    payload = json.loads(content)
    if not isinstance(payload, dict):
        raise ModelProviderError("Model provider returned an invalid response object")
    return payload


class ModelServices:
    """Keep model secrets on the server and resolve access again for every run.

    Private models belong to their owner. Enterprise metadata is discoverable
    within the organization, while credentials and editing remain manager-only.
    An approved request adds actual use access in the same transaction. A saved
    default that becomes unavailable fails closed until the user chooses again.
    """

    def __init__(
        self,
        database: SQLiteDatabase | PostgresDatabase,
        secret: str,
        executor: CapabilityExecutor,
        fallback: AgentService | None,
        is_admin: Callable[[Principal], bool],
        member_exists: Callable[[Principal, str], bool] | None = None,
        display_name: Callable[[Principal], str | None] | None = None,
        service_access: Callable[..., bool] | None = None,
        clear_service_deny: Callable[..., None] | None = None,
    ):
        self.database, self.executor, self.fallback = database, executor, fallback
        self.is_admin, self.member_exists = is_admin, member_exists
        self.display_name = display_name
        self.service_access = service_access
        self.clear_service_deny = clear_service_deny
        self.usage = UsageMeter(database)
        if isinstance(fallback, AgentService):
            fallback.usage_recorder = self.usage.record
        self._cipher = Fernet(
            base64.urlsafe_b64encode(
                hashlib.sha256(b"nex-model-services-v1\0" + secret.encode()).digest()
            )
        )
        self._execution_lock = (
            fallback.execution_lock
            if isinstance(fallback, AgentService)
            else asyncio.Lock()
        )
        with database.document_transaction("workspace-model-services-schema", "v1"):
            for statement in (
                """CREATE TABLE IF NOT EXISTS workspace_models (
                    tenant_id TEXT NOT NULL,id TEXT NOT NULL,owner_id TEXT NOT NULL,
                    name TEXT NOT NULL,scope TEXT NOT NULL,enabled INTEGER NOT NULL,
                    config TEXT NOT NULL,encrypted_key TEXT NOT NULL,recipients TEXT NOT NULL,
                    revision INTEGER NOT NULL,updated_at DOUBLE PRECISION NOT NULL,test_result TEXT,
                    PRIMARY KEY(tenant_id,id))""",
                """CREATE TABLE IF NOT EXISTS workspace_model_defaults (
                    tenant_id TEXT NOT NULL,user_id TEXT NOT NULL,model_id TEXT NOT NULL,
                    PRIMARY KEY(tenant_id,user_id))""",
                """CREATE TABLE IF NOT EXISTS workspace_model_policy (
                    tenant_id TEXT PRIMARY KEY,allow_personal INTEGER NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS workspace_model_requests (
                    tenant_id TEXT NOT NULL,id TEXT NOT NULL,model_id TEXT NOT NULL,
                    applicant_id TEXT NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL,
                    note TEXT NOT NULL,reviewer_id TEXT,created_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY(tenant_id,id))""",
            ):
                database.execute(statement)

    def _row(self, principal, model_id):
        return self.database.fetch_one(
            "SELECT * FROM workspace_models WHERE tenant_id=? AND id=?",
            (principal.tenant_id, model_id),
        )

    def _manager(self, principal, row):
        return (
            row["scope"] == "personal" and row["owner_id"] == principal.user_id
        ) or (row["scope"] == "enterprise" and self.is_admin(principal))

    def _allowed(self, principal, row):
        legacy = principal.user_id in json.loads(row["recipients"])
        return self._manager(principal, row) or (
            row["scope"] == "enterprise"
            and (
                self.service_access(principal, "model", row["id"], legacy)
                if self.service_access
                else legacy
            )
        )

    def _require_use(self, principal, row):
        if not row["enabled"] or not self._allowed(principal, row):
            raise PermissionError(
                "Model is disabled or not authorized for this account"
            )

    def _require_manager(self, principal, row):
        if not self._manager(principal, row):
            raise PermissionError("Model configuration requires its manager")

    def _public(self, principal, row):
        manager = self._manager(principal, row)
        config = json.loads(row["config"])
        test = json.loads(row["test_result"]) if row["test_result"] else None
        return {
            "id": row["id"],
            "name": row["name"],
            "model": config["model"],
            "scope": row["scope"],
            "enabled": bool(row["enabled"]),
            "revision": row["revision"],
            "can_manage": manager,
            "can_use": bool(row["enabled"]) and self._allowed(principal, row),
            "recipients": json.loads(row["recipients"]) if manager else [],
            "test_result": test
            if test and test["revision"] == row["revision"]
            else None,
            **({**config, "has_api_key": True} if manager else {}),
        }

    def list(self, principal):
        """List owned models and enterprise offerings, never another user's private config."""
        rows = self.database.fetch_all(
            "SELECT * FROM workspace_models WHERE tenant_id=? AND (owner_id=? OR scope='enterprise') ORDER BY updated_at DESC,id",
            (principal.tenant_id, principal.user_id),
        )
        records = [self._public(principal, row) for row in rows]
        if self.fallback:
            records.append(
                {
                    "id": "deployment",
                    "name": "部署模型",
                    "model": self.fallback.model_id,
                    "scope": "deployment",
                    "enabled": True,
                    "can_manage": False,
                    "can_use": True,
                    "revision": 1,
                    "recipients": [],
                    "test_result": None,
                }
            )
        return records

    def policy(self, principal):
        """Return the actual organization policy governing employee-owned API models."""
        rows = self.database.fetch_all(
            "SELECT allow_personal FROM workspace_model_policy WHERE tenant_id=?",
            (principal.tenant_id,),
        )
        return {"allow_personal_models": bool(rows and rows[0]["allow_personal"])}

    def set_policy(self, principal, allow_personal_models):
        """Administrators may enable/disable employee creation of private API models."""
        if not self.is_admin(principal):
            raise PermissionError("Model policy requires an administrator")
        self.database.execute(
            "INSERT INTO workspace_model_policy VALUES (?,?) ON CONFLICT(tenant_id) DO UPDATE SET allow_personal=excluded.allow_personal",
            (principal.tenant_id, int(allow_personal_models)),
        )
        return self.policy(principal)

    def save(self, principal, fields: dict, *, model_id=None, revision=None):
        """Save a validated model with optimistic concurrency and retained secret support.

        A missing API key retains the prior key on edits. Keys never appear in
        the returned representation. Ownership and identity are server-derived.
        """
        scope = fields["scope"]
        if scope == "enterprise" and not self.is_admin(principal):
            raise PermissionError("Enterprise model creation requires an administrator")
        if (
            scope == "personal"
            and not self.is_admin(principal)
            and not self.policy(principal)["allow_personal_models"]
        ):
            raise PermissionError(
                "Personal API models are disabled by organization policy"
            )
        if scope == "personal" and fields["recipients"]:
            raise ValueError("Only enterprise models can be assigned")
        if self.member_exists and any(
            not self.member_exists(principal, member) for member in fields["recipients"]
        ):
            raise ValueError("Recipients must belong to this organization")
        if model_id is not None and revision is None:
            raise ValueError("Editing a model requires its revision")
        model_id = model_id or "model_" + uuid4().hex
        with self.database.document_transaction(
            principal.tenant_id, "model:" + model_id
        ):
            key = fields["api_key"]
            if revision is not None:
                old = self._row(principal, model_id)
                self._require_manager(principal, old)
                if old["revision"] != revision:
                    raise ModelConflict("Model changed; reload before saving")
                if old["scope"] != scope:
                    raise ValueError("Model scope cannot change after creation")
                if key is None:
                    key = self._key(old)
            endpoint = fields["base_url"].rstrip("/")
            if endpoint.endswith("/chat/completions"):
                endpoint = endpoint.removesuffix("/chat/completions")
            connection = ModelConnection(
                endpoint, fields["model"], key or "", fields["extra_body"]
            )
            config = {
                "base_url": connection.base_url,
                "model": connection.model,
                "extra_body": connection.extra_body,
                "max_tokens": fields["max_tokens"],
            }
            encrypted = self._cipher.encrypt(connection.api_key.encode()).decode()
            self.database.execute(
                """INSERT INTO workspace_models
                (tenant_id,id,owner_id,name,scope,enabled,config,encrypted_key,recipients,revision,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,1,?) ON CONFLICT(tenant_id,id) DO UPDATE SET
                name=excluded.name,enabled=excluded.enabled,config=excluded.config,encrypted_key=excluded.encrypted_key,
                recipients=excluded.recipients,revision=workspace_models.revision+1,updated_at=excluded.updated_at""",
                (
                    principal.tenant_id,
                    model_id,
                    principal.user_id,
                    fields["name"],
                    scope,
                    int(fields["enabled"]),
                    json.dumps(config),
                    encrypted,
                    json.dumps(sorted(set(fields["recipients"]))),
                    time(),
                ),
            )
        return self._public(principal, self._row(principal, model_id))

    def _key(self, row):
        try:
            return self._cipher.decrypt(row["encrypted_key"].encode()).decode()
        except InvalidToken:
            raise ValueError(
                "Saved model key cannot be decrypted; reconfigure it"
            ) from None

    def selection(self, principal):
        """Choose the persisted default, failing closed when its permission changed."""
        rows = self.database.fetch_all(
            "SELECT model_id FROM workspace_model_defaults WHERE tenant_id=? AND user_id=?",
            (principal.tenant_id, principal.user_id),
        )
        models = [item for item in self.list(principal) if item["can_use"]]
        preferred = rows[0]["model_id"] if rows else None
        selected = (
            next((item for item in models if item["id"] == preferred), None)
            if preferred
            else next(iter(models), None)
        )
        return {
            "selected_id": selected["id"] if selected else None,
            "model": selected["model"] if selected else None,
            "unavailable_default": bool(preferred and not selected),
            "models": models,
        }

    def set_default(self, principal, model_id):
        """Persist only an enabled model currently usable by this account."""
        if model_id != "deployment" or self.fallback is None:
            self._require_use(principal, self._row(principal, model_id))
        self.database.execute(
            "INSERT INTO workspace_model_defaults VALUES (?,?,?) ON CONFLICT(tenant_id,user_id) DO UPDATE SET model_id=excluded.model_id",
            (principal.tenant_id, principal.user_id, model_id),
        )
        return self.selection(principal)

    def resolve_connection(self, principal, model_id=None) -> ModelConnection:
        """Resolve an authorized server-only connection; never serialize its credentials."""
        model_id = model_id or self.selection(principal)["selected_id"]
        if not model_id:
            raise CapabilityError("not_configured", "No authorized model is configured")
        if model_id == "deployment" and isinstance(self.fallback, AgentService):
            return self.fallback._connection
        row = self._row(principal, model_id)
        self._require_use(principal, row)
        config = json.loads(row["config"])
        return ModelConnection(
            config["base_url"], config["model"], self._key(row), config["extra_body"]
        )

    def agent(self, principal, model_id=None):
        """Construct an Agent under current access, sharing the Fast Agent lifecycle lock."""
        model_id = model_id or self.selection(principal)["selected_id"]
        if not model_id:
            raise CapabilityError("not_configured", "No authorized model is configured")
        if model_id == "deployment" and self.fallback:
            return self.fallback
        connection = self.resolve_connection(principal, model_id)
        config = json.loads(self._row(principal, model_id)["config"])
        return AgentService(
            self.executor,
            connection,
            max_tokens=config["max_tokens"],
            execution_lock=self._execution_lock,
            allow_general_chat=True,
            usage_recorder=self.usage.record,
            model_connection_id=model_id,
            model_authorizer=lambda: self.resolve_connection(principal, model_id),
        )

    async def provider(self, principal, model_id, *, discover=False):
        """Actually query the configured provider. No static/offline success fallback."""
        row = self._row(principal, model_id)
        self._require_manager(principal, row)
        config = json.loads(row["config"])
        started = perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=False, trust_env=False
            ) as client:
                headers = {"Authorization": "Bearer " + self._key(row)}
                if discover:
                    payload = await _provider_payload(
                        client, "GET", config["base_url"] + "/models", headers
                    )
                else:
                    payload = await _provider_payload(
                        client,
                        "POST",
                        config["base_url"] + "/chat/completions",
                        headers,
                        {
                            "model": config["model"],
                            "messages": [{"role": "user", "content": "Reply with OK."}],
                            "max_tokens": 32,
                            "stream": False,
                            **config["extra_body"],
                        },
                    )
                if discover:
                    if not isinstance(payload.get("data"), list):
                        raise ModelProviderError("Provider returned no model list")
                    models = [
                        item["id"]
                        for item in payload.get("data", [])
                        if isinstance(item, dict)
                        and isinstance(item.get("id"), str)
                        and 0 < len(item["id"]) <= 200
                    ]
                    if not models:
                        raise ModelProviderError(
                            "Provider returned no model identifiers; enter a model ID manually"
                        )
                    result = {"models": list(dict.fromkeys(models))[:200]}
                else:
                    choices = payload.get("choices")
                    if (
                        not isinstance(choices, list)
                        or not choices
                        or not isinstance(choices[0], dict)
                        or not isinstance(choices[0].get("message"), dict)
                    ):
                        raise ModelProviderError(
                            "Provider returned no assistant message"
                        )
                    content = choices[0]["message"].get("content")
                    if not isinstance(content, str) or not content.strip():
                        raise ModelProviderError("Provider returned no assistant text")
                    result = {
                        "connected": True,
                        "model": payload.get("model")
                        if isinstance(payload.get("model"), str)
                        else config["model"],
                        "latency_ms": round((perf_counter() - started) * 1000),
                    }
            latest = self._row(principal, model_id)
            self._require_manager(principal, latest)
            if latest["revision"] != row["revision"]:
                raise ModelConflict(
                    "Model configuration changed during the provider request"
                )
            if not discover:
                self._test_result(
                    principal, model_id, row["revision"], "success", result
                )
            return result
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
            if isinstance(error, ModelConflict):
                raise
            safe = (
                str(error)
                if isinstance(error, ModelProviderError)
                else "Model provider could not complete the request"
            )
            if not discover:
                self._test_result(
                    principal, model_id, row["revision"], "failed", {"error": safe}
                )
            raise ModelProviderError(safe) from None

    def _test_result(self, principal, model_id, revision, status, result):
        self.database.execute(
            "UPDATE workspace_models SET test_result=? WHERE tenant_id=? AND id=? AND revision=?",
            (
                json.dumps(
                    {
                        **result,
                        "status": status,
                        "revision": revision,
                        "tested_at": time(),
                    }
                ),
                principal.tenant_id,
                model_id,
                revision,
            ),
        )

    def submit(self, principal, model_id, reason):
        """Request an enterprise offering; no authorization is granted before approval."""
        with self.database.document_transaction(principal.tenant_id, "model-requests"):
            row = self._row(principal, model_id)
            if row["scope"] != "enterprise" or not row["enabled"]:
                raise PermissionError("This model is not an active enterprise offering")
            if self._allowed(principal, row):
                raise ModelConflict("This account already has model access")
            pending = self.database.fetch_all(
                "SELECT id FROM workspace_model_requests WHERE tenant_id=? AND model_id=? AND applicant_id=? AND status='pending'",
                (principal.tenant_id, model_id, principal.user_id),
            )
            if pending:
                raise ModelConflict("A pending model request already exists")
            request_id = "model_request_" + uuid4().hex
            self.database.execute(
                "INSERT INTO workspace_model_requests VALUES (?,?,?,?,?,'pending','',NULL,?)",
                (
                    principal.tenant_id,
                    request_id,
                    model_id,
                    principal.user_id,
                    reason,
                    time(),
                ),
            )
        return {"id": request_id, "status": "pending"}

    def requests(self, principal):
        """Read the admin queue or the caller's own request history without secrets."""
        clause, parameters = (
            ("", (principal.tenant_id,))
            if self.is_admin(principal)
            else (" AND r.applicant_id=?", (principal.tenant_id, principal.user_id))
        )
        rows = self.database.fetch_all(
            "SELECT r.*,m.name AS model_name FROM workspace_model_requests r JOIN workspace_models m ON m.tenant_id=r.tenant_id AND m.id=r.model_id WHERE r.tenant_id=?"
            + clause
            + " ORDER BY r.created_at DESC,r.id",
            parameters,
        )
        return [
            {
                **dict(row),
                "applicant_name": (
                    self.display_name(
                        Principal(principal.tenant_id, row["applicant_id"])
                    )
                    if self.display_name
                    else None
                )
                or row["applicant_id"],
            }
            for row in rows
        ]

    def decide(self, principal, request_id, *, approved, note):
        """Approve and grant use atomically, or reject without changing access."""
        if not self.is_admin(principal):
            raise PermissionError("Model request approval requires an administrator")
        with self.database.document_transaction(principal.tenant_id, "model-requests"):
            request = self.database.fetch_one(
                "SELECT * FROM workspace_model_requests WHERE tenant_id=? AND id=?",
                (principal.tenant_id, request_id),
            )
            if request["status"] != "pending":
                raise ModelConflict("Model request already has a decision")
            with self.database.document_transaction(
                principal.tenant_id, "model:" + request["model_id"]
            ):
                row = self._row(principal, request["model_id"])
                if approved:
                    if row["scope"] != "enterprise" or not row["enabled"]:
                        raise ModelConflict(
                            "The requested model is no longer available"
                        )
                    recipients = sorted(
                        set(json.loads(row["recipients"])) | {request["applicant_id"]}
                    )
                    self.database.execute(
                        "UPDATE workspace_models SET recipients=?,revision=revision+1 WHERE tenant_id=? AND id=?",
                        (json.dumps(recipients), principal.tenant_id, row["id"]),
                    )
                    if self.clear_service_deny:
                        self.clear_service_deny(
                            principal, request["applicant_id"], "model", row["id"]
                        )
                self.database.execute(
                    "UPDATE workspace_model_requests SET status=?,note=?,reviewer_id=? WHERE tenant_id=? AND id=?",
                    (
                        "approved" if approved else "rejected",
                        note,
                        principal.user_id,
                        principal.tenant_id,
                        request_id,
                    ),
                )
        return {"id": request_id, "status": "approved" if approved else "rejected"}
