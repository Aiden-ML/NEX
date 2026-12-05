"""Tenant search-engine configuration and real bounded provider requests."""

import base64
import hashlib
import json
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet
from pydantic import Field

from agentic_rag.capabilities.contracts import (
    CapabilityError,
    CapabilityInput,
    CapabilityOutput,
    CapabilityRegistration,
)
from agentic_rag.contracts import Evidence

PROVIDERS = {
    "brave": "https://api.search.brave.com/res/v1/web/search",
    "tavily": "https://api.tavily.com/search",
}


class WebSearchInput(CapabilityInput):
    """Only the query and result limit are model-controlled, never endpoints or credentials."""

    query: str = Field(min_length=1, max_length=2000)
    limit: int = Field(default=5, ge=1, le=10)


class WebSearch:
    """Admins configure trusted endpoints; use is granted per organization member.

    SearXNG can target an internal administrator-operated service. Commercial
    provider credentials go only to their fixed HTTPS endpoint. No redirects,
    environment-secret lookup, arbitrary result fetching or provider-body errors.
    """

    def __init__(
        self,
        database,
        secret,
        is_admin,
        member_exists,
        executor,
        service_access=None,
        service_removed=None,
    ):
        self.db, self.is_admin, self.member_exists = database, is_admin, member_exists
        self.service_access = service_access
        self.service_removed = service_removed
        self.executor = executor
        self.cipher = Fernet(
            base64.urlsafe_b64encode(
                hashlib.sha256(b"nex-web-search-v1\0" + secret.encode()).digest()
            )
        )
        database.execute("""CREATE TABLE IF NOT EXISTS workspace_web_search (
            tenant_id TEXT PRIMARY KEY,revision INTEGER NOT NULL,configuration TEXT NOT NULL)""")
        self.sync_catalog()

    def _read(self, tenant_id):
        rows = self.db.fetch_all(
            "SELECT * FROM workspace_web_search WHERE tenant_id=?", (tenant_id,)
        )
        return (
            (rows[0]["revision"], json.loads(rows[0]["configuration"]))
            if rows
            else (0, {"engines": [], "default_id": None})
        )

    def configuration(self, principal):
        """Return manager metadata with presence flags; encrypted credentials never leave the server."""
        if not self.is_admin(principal):
            raise PermissionError("Search configuration requires an administrator")
        revision, configuration = self._read(principal.tenant_id)
        return {
            "revision": revision,
            "default_id": configuration["default_id"],
            "engines": [
                {key: value for key, value in engine.items() if key != "encrypted_key"}
                | {"has_api_key": bool(engine.get("encrypted_key"))}
                for engine in configuration["engines"]
            ],
        }

    def save(self, principal, revision, engines, default_id):
        """Replace an up-to-date snapshot, preserving omitted keys for the same provider only."""
        if not self.is_admin(principal):
            raise PermissionError("Search configuration requires an administrator")
        if len({engine["id"] for engine in engines}) != len(engines):
            raise ValueError("Duplicate engine ID")
        if len({engine["name"].casefold() for engine in engines}) != len(engines):
            raise ValueError("Duplicate engine name")
        with self.db.document_transaction(principal.tenant_id, "web-search"):
            current_revision, previous = self._read(principal.tenant_id)
            if current_revision != revision:
                raise ValueError("Search configuration changed; reload before saving")
            saved = []
            for fields in engines:
                engine = {
                    key: value for key, value in fields.items() if key != "api_key"
                }
                url = urlsplit(engine["endpoint"])
                if (
                    url.scheme not in {"http", "https"}
                    or not url.hostname
                    or url.username
                    or url.password
                    or url.query
                    or url.fragment
                ):
                    raise ValueError(
                        "Search endpoint must be HTTP(S) without credentials, query or fragment"
                    )
                if (
                    engine["provider"] in PROVIDERS
                    and engine["endpoint"] != PROVIDERS[engine["provider"]]
                ):
                    raise ValueError(
                        "Commercial search providers require their official endpoint"
                    )
                if self.member_exists and any(
                    not self.member_exists(principal, user)
                    for user in engine["recipients"]
                ):
                    raise ValueError(
                        "Search recipients must belong to this organization"
                    )
                old = next(
                    (
                        row
                        for row in previous["engines"]
                        if row["id"] == engine["id"]
                        and row["provider"] == engine["provider"]
                    ),
                    {},
                )
                key = fields.get("api_key")
                if engine["provider"] == "searxng":
                    if key:
                        raise ValueError(
                            "SearXNG configuration does not accept a commercial API key"
                        )
                    engine["encrypted_key"] = ""
                else:
                    engine["encrypted_key"] = (
                        self.cipher.encrypt(key.encode()).decode()
                        if key
                        else old.get("encrypted_key", "")
                    )
                    if not engine["encrypted_key"]:
                        raise ValueError("This search provider requires an API key")
                saved.append(engine)
            if default_id is not None and not any(
                row["id"] == default_id and row["enabled"] for row in saved
            ):
                raise ValueError("Default search engine must be enabled")
            self.db.execute(
                "INSERT INTO workspace_web_search VALUES(?,?,?) ON CONFLICT(tenant_id) DO UPDATE SET revision=excluded.revision,configuration=excluded.configuration",
                (
                    principal.tenant_id,
                    revision + 1,
                    json.dumps({"engines": saved, "default_id": default_id}),
                ),
            )
            if self.service_removed:
                retained = {item["id"] for item in saved}
                for item in previous["engines"]:
                    if item["id"] not in retained:
                        self.service_removed(principal, "search_engine", item["id"])
        self.sync_catalog()
        return self.configuration(principal)

    def sync_catalog(self):
        """Publish the native search tool only while at least one tenant configures an enabled engine."""
        configured = any(
            any(
                engine["enabled"]
                for engine in json.loads(row["configuration"])["engines"]
            )
            for row in self.db.fetch_all(
                "SELECT configuration FROM workspace_web_search"
            )
        )

        async def handler(request, context):
            result = await self.search(context.principal, request.query, request.limit)
            return CapabilityOutput(
                evidence=tuple(
                    Evidence(hit["id"], hit["title"], hit["snippet"], hit["url"])
                    for hit in result["hits"]
                ),
                structured_data={
                    "engine": result["engine"],
                    "latency_ms": result["latency_ms"],
                },
                status="success"
                if result["hits"] and not result["warnings"]
                else "partial",
                warnings=tuple(result["warnings"])
                if result["hits"]
                else ("The search provider returned no usable results.",),
            )

        self.executor.configure(
            "web_search",
            CapabilityRegistration(
                "web_search",
                "通过当前账号获授权的企业搜索引擎联网搜索，返回真实摘要与可引用来源。",
                WebSearchInput,
                handler,
            )
            if configured
            else None,
        )

    def _select(self, principal, engine_id):
        revision, config = self._read(principal.tenant_id)
        chosen = engine_id or config["default_id"]
        engine = next((row for row in config["engines"] if row["id"] == chosen), None)
        if not engine or not engine["enabled"]:
            raise CapabilityError(
                "not_configured", "No enabled default search engine is configured"
            )
        legacy = principal.user_id in engine["recipients"]
        allowed = (
            self.service_access(principal, "search_engine", engine["id"], legacy)
            if self.service_access
            else legacy
        )
        if not self.is_admin(principal) and not allowed:
            raise CapabilityError(
                "access_denied", "Search engine is not authorized for this account"
            )
        return revision, engine

    async def search(self, principal, query, limit=5, engine_id=None):
        """Execute an actual query; recheck mutable grants/configuration before returning results."""
        request = WebSearchInput(query=query, limit=limit)
        revision, engine = self._select(principal, engine_id)
        headers = {"Accept": "application/json"}
        params, body, method = None, None, "GET"
        provider = engine["provider"]
        if provider == "searxng":
            params = {"q": request.query, "format": "json"}
        elif provider == "brave":
            headers["X-Subscription-Token"] = self.cipher.decrypt(
                engine["encrypted_key"].encode()
            ).decode()
            params = {"q": request.query, "count": request.limit}
        else:
            method = "POST"
            headers["Authorization"] = (
                "Bearer "
                + self.cipher.decrypt(engine["encrypted_key"].encode()).decode()
            )
            body = {
                "query": request.query,
                "max_results": request.limit,
                "search_depth": "basic",
            }
        started = perf_counter()
        try:
            async with (
                httpx.AsyncClient(
                    timeout=30, trust_env=False, follow_redirects=False
                ) as client,
                client.stream(
                    method,
                    engine["endpoint"],
                    headers=headers,
                    params=params,
                    json=body,
                ) as response,
            ):
                if not response.is_success:
                    raise CapabilityError(
                        "search_provider_error",
                        f"Search provider returned HTTP {response.status_code}",
                    )
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > 2 * 1024 * 1024:
                        raise CapabilityError(
                            "search_provider_error",
                            "Search response exceeded 2 MiB",
                        )
                payload = json.loads(content)
        except (httpx.HTTPError, ValueError, TypeError) as error:
            raise CapabilityError(
                "search_provider_error",
                "Search provider could not complete a valid JSON response",
            ) from error
        if not isinstance(payload, dict):
            raise CapabilityError(
                "search_provider_error", "Search response must be an object"
            )
        web = payload.get("web")
        rows = (
            web.get("results")
            if provider == "brave" and isinstance(web, dict)
            else payload.get("results")
            if provider != "brave"
            else None
        )
        if not isinstance(rows, list):
            raise CapabilityError(
                "search_provider_error", "Search response is missing its result list"
            )
        hits, urls = [], set()
        for row in rows[:100]:
            if not isinstance(row, dict):
                continue
            url, title = row.get("url"), row.get("title")
            snippet = (
                row.get("description") if provider == "brave" else row.get("content")
            )
            if not all(
                isinstance(value, str) and value.strip()
                for value in (url, title, snippet)
            ):
                continue
            if len(url) > 2000:
                continue
            try:
                parsed = urlsplit(url)
            except ValueError:
                continue
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or url in urls
            ):
                continue
            urls.add(url)
            hits.append(
                {
                    "id": "web_" + uuid4().hex,
                    "title": title[:300],
                    "url": url[:2000],
                    "snippet": snippet[:4000],
                }
            )
            if len(hits) >= request.limit:
                break
        latest_revision, _ = self._select(principal, engine["id"])
        if latest_revision != revision:
            raise CapabilityError(
                "search_configuration_changed",
                "Search configuration changed during this request; retry explicitly",
            )
        return {
            "engine": engine["name"],
            "hits": hits,
            "latency_ms": round((perf_counter() - started) * 1000),
            "warnings": [
                "Some upstream search engines did not complete; these results may be incomplete."
            ]
            if payload.get("unresponsive_engines")
            else [],
        }
