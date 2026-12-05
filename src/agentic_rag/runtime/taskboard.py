"""Authenticated, organization-scoped adapter over the existing Taskboard API."""

from __future__ import annotations

import json
import os
import re
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from uuid import uuid4

import httpx


class TaskboardUnavailable(ValueError):
    """The fixed Taskboard service did not return a usable bounded response."""


class TaskboardGateway:
    """Reuse Taskboard persistence/UI while deriving identity and scope in NEX.

    Only NEX-created or explicitly operator-approved imported projects are
    visible. Browser-supplied actor/host headers never reach the upstream.
    Machine-local Codex, Jira and cloud credential APIs are not proxied.
    """

    def __init__(
        self, database, is_admin, display_name=None, *, origin=None, import_ids=None
    ):
        self.database, self.is_admin, self.display_name = (
            database,
            is_admin,
            display_name,
        )
        self.origin = (
            origin or os.getenv("AGENTIC_RAG_TASKBOARD_URL", "http://127.0.0.1:47823")
        ).rstrip("/")
        endpoint = urlsplit(self.origin)
        if (
            endpoint.scheme not in {"http", "https"}
            or not endpoint.hostname
            or endpoint.username
            or endpoint.password
            or endpoint.path
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError("Taskboard URL must be a fixed HTTP(S) origin")
        self.import_ids = set(
            import_ids
            if import_ids is not None
            else filter(
                None, os.getenv("AGENTIC_RAG_TASKBOARD_IMPORT_IDS", "").split(",")
            )
        )
        with database.document_transaction("nex-taskboard-schema", "v1"):
            for statement in (
                """CREATE TABLE IF NOT EXISTS nex_taskboard_projects (
                id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,created_by TEXT NOT NULL)""",
                """CREATE TABLE IF NOT EXISTS nex_taskboard_objects (
                kind TEXT NOT NULL,id TEXT NOT NULL,tenant_id TEXT NOT NULL,project_id TEXT NOT NULL,
                PRIMARY KEY(kind,id))""",
                """CREATE TABLE IF NOT EXISTS nex_taskboard_storage (
                tenant_id TEXT NOT NULL,user_id TEXT NOT NULL,key TEXT NOT NULL,value TEXT NOT NULL,
                PRIMARY KEY(tenant_id,user_id,key))""",
                """CREATE TABLE IF NOT EXISTS nex_taskboard_revisions (
                tenant_id TEXT PRIMARY KEY,revision INTEGER NOT NULL)""",
            ):
                database.execute(statement)

    def projects(self, principal):
        """Return mapped project identifiers without disclosing other tenants' projects."""
        return {
            row["id"]
            for row in self.database.fetch_all(
                "SELECT id FROM nex_taskboard_projects WHERE tenant_id=?",
                (principal.tenant_id,),
            )
        }

    def require_project(self, principal, project_id):
        if project_id not in self.projects(principal):
            raise PermissionError("Taskboard project is outside this organization")

    def changed(self, principal):
        self.database.execute(
            "INSERT INTO nex_taskboard_revisions VALUES (?,1) ON CONFLICT(tenant_id) DO UPDATE SET revision=nex_taskboard_revisions.revision+1",
            (principal.tenant_id,),
        )

    def revision(self, principal):
        rows = self.database.fetch_all(
            "SELECT revision FROM nex_taskboard_revisions WHERE tenant_id=?",
            (principal.tenant_id,),
        )
        return rows[0]["revision"] if rows else 0

    async def request(
        self, principal, method, path, *, body=None, headers=None, agent=False
    ):
        """Call only the configured service, bounding its body and hiding transport errors."""
        actor_name = (
            self.display_name(principal) if self.display_name else None
        ) or principal.user_id
        forwarded = {
            key: value
            for key, value in (headers or {}).items()
            if key.lower()
            in {"content-type", "x-taskboard-filename", "x-taskboard-attachment-kind"}
        }
        forwarded.update(
            {
                "X-Taskboard-User-Id": principal.user_id,
                "X-Taskboard-User-Name": quote(actor_name, safe=""),
            }
        )
        if agent:
            # This header is set only by the server's actual execution path.
            forwarded["X-Taskboard-Client"] = "taskctl"
        try:
            async with (
                httpx.AsyncClient(
                    timeout=25, follow_redirects=False, trust_env=False
                ) as client,
                client.stream(
                    method, self.origin + path, headers=forwarded, content=body
                ) as response,
            ):
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(content) + len(chunk) > 26 * 1024 * 1024:
                        raise TaskboardUnavailable("Taskboard response exceeded 26 MiB")
                    content.extend(chunk)
                response_headers = {
                    key: response.headers[key]
                    for key in (
                        "content-type",
                        "content-disposition",
                        "content-security-policy",
                    )
                    if key in response.headers
                }
                return response.status_code, response_headers, bytes(content)
        except (httpx.HTTPError, OSError):
            raise TaskboardUnavailable(
                "Taskboard service is unavailable; check its configured connection"
            ) from None

    async def json(self, principal, method, path, fields=None, *, agent=False):
        """Use the upstream's actual JSON contract; callers must check project access first."""
        status, _, body = await self.request(
            principal,
            method,
            path,
            body=json.dumps(fields).encode() if fields is not None else None,
            headers={"content-type": "application/json"},
            agent=agent,
        )
        if status == 404:
            raise KeyError("Taskboard record not found")
        if status == 409:
            raise ValueError("Taskboard record changed; refresh before retrying")
        if not 200 <= status < 300:
            raise TaskboardUnavailable(f"Taskboard operation returned HTTP {status}")
        try:
            return json.loads(body) if body else None
        except (ValueError, UnicodeDecodeError):
            raise TaskboardUnavailable("Taskboard returned invalid JSON") from None

    async def task(self, principal, task_id):
        """Resolve ID or issue identifier and enforce its current project mapping."""
        task = (
            await self.json(principal, "GET", "/api/tasks/" + quote(task_id, safe=""))
        )["task"]
        self.require_project(principal, task["projectId"])
        return task

    async def import_project(self, principal, project_id):
        """Enroll an existing local project only when the operator explicitly allowed its ID."""
        if not self.is_admin(principal) or project_id not in self.import_ids:
            raise PermissionError("This local project is not approved for NEX import")
        projects = (await self.json(principal, "GET", "/api/projects"))["projects"]
        project = next((item for item in projects if item["id"] == project_id), None)
        if project is None:
            raise KeyError("Taskboard project not found")
        with self.database.document_transaction("nex-taskboard-import", project_id):
            rows = self.database.fetch_all(
                "SELECT tenant_id FROM nex_taskboard_projects WHERE id=?", (project_id,)
            )
            if rows and rows[0]["tenant_id"] != principal.tenant_id:
                raise PermissionError(
                    "Project already belongs to another NEX organization"
                )
            self.database.execute(
                "INSERT INTO nex_taskboard_projects VALUES (?,?,?) ON CONFLICT(id) DO NOTHING",
                (project_id, principal.tenant_id, principal.user_id),
            )
        self.changed(principal)
        return project

    def _remember(self, principal, kind, items, project_id):
        for item in items:
            self.database.execute(
                "INSERT INTO nex_taskboard_objects VALUES (?,?,?,?) ON CONFLICT(kind,id) DO NOTHING",
                (kind, item["id"], principal.tenant_id, project_id),
            )

    def _object_project(self, principal, kind, identifier):
        row = self.database.fetch_one(
            "SELECT project_id FROM nex_taskboard_objects WHERE kind=? AND id=? AND tenant_id=?",
            (kind, identifier, principal.tenant_id),
        )
        self.require_project(principal, row["project_id"])
        return row["project_id"]

    def _scope_result(self, principal, value):
        """Remove legacy cross-project relation summaries outside the current tenant."""
        projects = self.projects(principal)

        def scoped(item):
            if isinstance(item, dict):
                if "projectId" in item and item["projectId"] not in projects:
                    return None
                return {key: scoped(child) for key, child in item.items()}
            if isinstance(item, list):
                return [
                    result for child in item if (result := scoped(child)) is not None
                ]
            return item

        return scoped(value)

    async def bridge(self, principal, method, path, query="", body=b"", headers=None):
        """Serve the original UI/assets and scoped CRUD via the same authenticated origin.

        Unsupported machine/credential routes fail closed. The original frontend
        supports poll-based revision updates, so no unfiltered event stream is used.
        """
        if not re.fullmatch(r"[A-Za-z0-9_./@+-]*", path) or any(
            part in {".", ".."} for part in path.split("/")
        ):
            raise ValueError("Invalid Taskboard path")
        if not path.startswith("api/"):
            if method not in {"GET", "HEAD"} or not (
                path in {"", "index.html", "favicon.svg"}
                or re.fullmatch(r"assets/[A-Za-z0-9_.-]+", path)
            ):
                raise KeyError("Taskboard asset not found")
            return await self.request(principal, method, "/" + path)
        params = parse_qs(query.lstrip("?"), keep_blank_values=True)
        fields = None
        if body and (headers or {}).get("content-type", "").startswith(
            "application/json"
        ):
            try:
                fields = json.loads(body)
            except ValueError:
                raise ValueError("Invalid Taskboard JSON") from None
            if not isinstance(fields, dict):
                raise ValueError("Taskboard body must be an object")
        if path == "api/meta" and method == "GET":
            return self.response(
                {
                    "mode": "cloud",
                    "capabilities": {"localAiChat": False},
                    "localCapabilities": {"available": False},
                    "realtime": {"transport": "poll", "intervalMs": 2000},
                }
            )
        if path == "api/device-workspaces" and method == "GET":
            return self.response({"workspaces": {}})
        if path == "api/revisions" and method == "GET":
            revision = self.revision(principal)
            return self.response(
                {
                    "revision": revision,
                    "changed": revision > int(params.get("since", ["0"])[0]),
                }
            )
        if path == "api/client-storage":
            return self._storage(principal, method, fields)
        if path == "api/projects":
            if method == "GET":
                payload = await self.json(principal, "GET", "/api/projects")
                return self.response(
                    {
                        "projects": [
                            {**item, "workspacePath": None}
                            for item in payload["projects"]
                            if item["id"] in self.projects(principal)
                        ]
                    }
                )
            if (
                method != "POST"
                or not fields
                or not isinstance(fields.get("name"), str)
            ):
                raise ValueError("Invalid Taskboard project creation")
            if set(fields) - {"id", "name", "workspacePath"} or fields.get(
                "workspacePath"
            ):
                raise ValueError("NEX projects do not grant machine workspace access")
            project_id = fields.get("id") or "nex-" + uuid4().hex
            if not isinstance(project_id, str) or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,128}", project_id
            ):
                raise ValueError("Invalid project identifier")
            if self.database.fetch_all(
                "SELECT id FROM nex_taskboard_projects WHERE id=?", (project_id,)
            ):
                raise ValueError("Project identifier already exists")
            payload = await self.json(
                principal,
                "POST",
                "/api/projects",
                {"id": project_id, "name": fields["name"], "workspacePath": None},
            )
            self.database.execute(
                "INSERT INTO nex_taskboard_projects VALUES (?,?,?)",
                (project_id, principal.tenant_id, principal.user_id),
            )
            self.changed(principal)
            return self.response(payload, 201)
        if path == "api/tasks" and method == "GET":
            project_id = params.get("projectId", [None])[0]
            if project_id == "local":
                return self.response({"tasks": []})
            if project_id not in {None, "all", "global", "__all__", "__all_projects__"}:
                self.require_project(principal, project_id)
            tasks = []
            for target in (
                [project_id]
                if project_id in self.projects(principal)
                else sorted(self.projects(principal))
            ):
                filters = {**params, "projectId": [target]}
                payload = await self.json(
                    principal, "GET", "/api/tasks?" + urlencode(filters, doseq=True)
                )
                tasks.extend(payload["tasks"])
            return self.response(self._scope_result(principal, {"tasks": tasks}))
        project_match = re.fullmatch(
            r"api/projects/([^/]+)(?:/(labels|readme)(?:/(attachments))?)?", path
        )
        task_match = re.fullmatch(
            r"api/tasks/([^/]+)(?:/(archive|restore|move|activities|comments|attachments|tree|relations/(?:parent|blocks|blocked_by|related)/[^/]+))?",
            path,
        )
        object_match = re.fullmatch(
            r"api/(comments|attachments)/([^/]+)(?:/(content|download|attachments))?",
            path,
        )
        project_id = None
        if project_match:
            project_id = project_match[1]
            self.require_project(principal, project_id)
            if method == "DELETE" and project_match[2] is None:
                raise PermissionError(
                    "Archive issues instead of permanently deleting a NEX project"
                )
        elif task_match:
            task = await self.task(principal, task_match[1])
            project_id = task["projectId"]
            if task_match[2] and task_match[2].startswith("relations/"):
                await self.task(principal, task_match[2].rsplit("/", 1)[1])
        elif object_match:
            project_id = self._object_project(
                principal,
                "comment" if object_match[1] == "comments" else "attachment",
                object_match[2],
            )
        elif path == "api/tasks" and method == "POST" and fields:
            project_id = fields.get("projectId")
            self.require_project(principal, project_id)
        else:
            raise KeyError("This Taskboard endpoint is unavailable in NEX")
        if fields:
            if "projectId" in fields:
                self.require_project(principal, fields["projectId"])
            if (
                any(
                    fields.get(key)
                    for key in (
                        "threadId",
                        "threadBinding",
                        "agentSession",
                        "developmentContext",
                    )
                )
                or fields.get("assigneeTarget") == "codex-agent"
            ):
                raise PermissionError(
                    "NEX task execution uses its authorized model, not a machine Codex session"
                )
        status, response_headers, content = await self.request(
            principal,
            method,
            "/" + path + ("?" + query.lstrip("?") if query else ""),
            body=body,
            headers=headers,
        )
        if 200 <= status < 300:
            if method not in {"GET", "HEAD"}:
                self.changed(principal)
            if (
                "application/json" in response_headers.get("content-type", "")
                and content
            ):
                payload = json.loads(content)
                for key, kind in (
                    ("comments", "comment"),
                    ("attachments", "attachment"),
                ):
                    items = payload.get(key, [])
                    if key[:-1] in payload:
                        items = [payload[key[:-1]]]
                    if items:
                        self._remember(principal, kind, items, project_id)
                return self.response(self._scope_result(principal, payload), status)
        return status, response_headers, content

    def _storage(self, principal, method, fields):
        if method == "GET":
            return self.response(
                {
                    "entries": {
                        row["key"]: row["value"]
                        for row in self.database.fetch_all(
                            "SELECT key,value FROM nex_taskboard_storage WHERE tenant_id=? AND user_id=?",
                            (principal.tenant_id, principal.user_id),
                        )
                    }
                }
            )
        if method != "PATCH" or not fields or set(fields) != {"key", "value"}:
            raise ValueError("Invalid Taskboard preferences")
        key, value = fields["key"], fields["value"]
        if (
            not isinstance(key, str)
            or not 1 <= len(key) <= 512
            or (
                value is not None
                and (not isinstance(value, str) or len(value) > 100000)
            )
        ):
            raise ValueError("Taskboard preference exceeds its limit")
        if value is None:
            self.database.execute(
                "DELETE FROM nex_taskboard_storage WHERE tenant_id=? AND user_id=? AND key=?",
                (principal.tenant_id, principal.user_id, key),
            )
        else:
            self.database.execute(
                "INSERT INTO nex_taskboard_storage VALUES (?,?,?,?) ON CONFLICT(tenant_id,user_id,key) DO UPDATE SET value=excluded.value",
                (principal.tenant_id, principal.user_id, key, value),
            )
        return 204, {}, b""

    @staticmethod
    def response(payload, status=200):
        return (
            status,
            {"content-type": "application/json"},
            json.dumps(payload, ensure_ascii=False).encode(),
        )
