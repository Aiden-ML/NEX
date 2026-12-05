"""Bounded PipesHub knowledge API client for the data publication boundary.

Use host-owned per-user PipesHub tokens, never platform bearer credentials or
model arguments. Upload acceptance is not index completion. No HTTP write is
retried: lost responses carry uncertain=True so orchestration can reconcile
its durable intent before repeating a non-idempotent KB/upload operation.
"""

import json
import re
from contextlib import closing
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


class KnowledgeApiError(RuntimeError):
    """Safe upstream failure; uncertain writes require caller-owned reconciliation."""

    def __init__(self, code: str, *, uncertain: bool = False) -> None:
        super().__init__(f"PipesHub knowledge operation failed ({code})")
        self.code, self.uncertain = code, uncertain


@dataclass(frozen=True, slots=True)
class UploadedRecord:
    """Transport acceptance only; indexingStatus must be inspected separately."""

    record_id: str
    knowledge_base_id: str


@dataclass(frozen=True, slots=True)
class KnowledgeBaseSummary:
    """KB list projection; OWNER does not prove private sharing or unique name."""

    knowledge_base_id: str
    name: str
    created_by: str
    user_role: str | None
    connector_id: str | None
    status: str | None


@dataclass(frozen=True, slots=True)
class KnowledgeBasePage:
    """One offset page; short/empty items do not override upstream has_next.

    The upstream may filter inaccessible rows after paging, leaving totals high.
    Neither one page nor a name-search hit proves a unique reconciliation match.
    """

    items: tuple[KnowledgeBaseSummary, ...]
    page: int
    limit: int
    total_count: int
    total_pages: int
    has_next: bool
    has_prev: bool


@dataclass(frozen=True, slots=True)
class KnowledgeNode:
    """Browse projection, preserving provenance and nullable ACL/sharing facts.

    A record's connector_id identifies its collection, while parent_id identifies
    its placement. Browse sharing_status is a display classification. In current
    PipesHub, personal identifies a collection created by the caller and can
    include shared collections. Verify sharing independently of this field.
    """

    node_id: str
    name: str
    node_type: str
    parent_id: str | None
    origin: str
    connector_id: str | None
    record_type: str | None
    indexing_status: str | None
    mime_type: str | None
    user_role: str | None
    sharing_status: str | None
    has_children: bool
    is_internal: bool
    is_placeholder: bool


@dataclass(frozen=True, slots=True)
class KnowledgeNodePage:
    """One direct browse page, with lossless continuation and bounded totals.

    Follow has_next, preferably next_cursor. Servers without a signing key may
    omit cursors even with has_next; page-number fallback stops at 50. Capped
    totals, short pages and empty pages cannot establish listing completeness.
    The caller owns page traversal, duplicate detection and reconciliation.
    On a root page, user_role is an organization role (ADMIN or MEMBER).
    Check each item's user_role for access to that knowledge base or node.
    """

    parent_id: str | None
    parent_type: str | None
    items: tuple[KnowledgeNode, ...]
    limit: int
    total_items: int
    total_capped: bool
    has_next: bool
    has_prev: bool
    next_cursor: str | None
    prev_cursor: str | None
    page: int | None
    total_pages: int | None
    user_role: str | None


class PipesHubKnowledgeClient:
    """Synchronous credential-scoped KB/record/reader API with bounded responses.

    HTTPS verifies certificates. HTTP permits explicit internal deployments.
    This client owns only its created pool. Injected pools are caller-owned and
    must preserve verified TLS/nonretrying transport. Every request disables
    redirects and ignores default auth/query parameters on injected clients.
    """

    def __init__(self, base_url: str, *, client: httpx.Client | None = None) -> None:
        try:
            url = urlsplit(base_url)
            valid = isinstance(base_url, str) and not (
                url.scheme not in {"http", "https"}
                or not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
                or url.path not in {"", "/"}
                or any(char.isspace() for char in base_url)
                or "\\" in base_url
                or url.port == 0
                or "?" in base_url
                or "#" in base_url
                or any(ord(char) < 32 or ord(char) == 127 for char in base_url)
            )
        except (ValueError, TypeError, AttributeError):
            valid = False
        if not valid:
            raise ValueError("PipesHub base URL must be an explicit HTTP origin")
        self._origin = base_url.rstrip("/")
        self._owns_client = client is None
        self._client = client or httpx.Client(
            trust_env=False,
            follow_redirects=False,
            timeout=30,
            transport=httpx.HTTPTransport(verify=True, retries=0),
        )

    def close(self) -> None:
        """Close the owned pool; credentials never persist in the client instance."""
        if self._owns_client:
            self._client.close()

    def create_knowledge_base(self, token: str, name: str) -> str:
        """Create a private KB owned by the token's account; do not retry blindly."""
        if not isinstance(name, str) or not re.fullmatch(
            r"[A-Za-z0-9 _-]{1,200}", name
        ):
            raise ValueError("Managed knowledge base name must be plain bounded text")
        payload = self._request("POST", "/knowledgeBase", token, json={"kbName": name})
        try:
            return _identifier(payload["id"])
        except (KeyError, TypeError, ValueError):
            raise KnowledgeApiError("invalid_response", uncertain=True) from None

    def get_knowledge_base(self, token: str, kb_id: str) -> dict:
        """Read the account-authorized KB metadata; 403/404 never become empty success."""
        payload = self._object(
            self._request("GET", f"/knowledgeBase/{_identifier(kb_id)}", token)
        )
        if payload.get("id") != kb_id:
            raise KnowledgeApiError("resource_mismatch")
        return payload

    def has_owner_only_permissions(
        self, token: str, kb_id: str, upstream_user_id: str
    ) -> bool:
        """Check the full owner-visible grant list without returning user details.

        Only one direct USER/OWNER grant for the expected document-store user
        qualifies. An invalid response fails closed with KnowledgeApiError.
        """
        kb_id, upstream_user_id = _identifier(kb_id), _identifier(upstream_user_id)
        payload = self._object(
            self._request("GET", f"/knowledgeBase/{kb_id}/permissions", token)
        )
        grants, total = payload.get("permissions"), payload.get("totalCount")
        if (
            payload.get("success", True) is not True
            or payload.get("kbId") != kb_id
            or not isinstance(grants, list)
            or type(total) is not int
            or total != len(grants)
            or any(not isinstance(grant, dict) for grant in grants)
        ):
            raise KnowledgeApiError("invalid_workspace_permissions")
        return total == 1 and (
            grants[0].get("type"),
            grants[0].get("role"),
            grants[0].get("userId"),
        ) == (
            "USER",
            "OWNER",
            upstream_user_id,
        )

    def list_knowledge_bases_page(
        self,
        token: str,
        *,
        page: int = 1,
        limit: int = 20,
        search: str | None = None,
        owner_only: bool = False,
    ) -> KnowledgeBasePage:
        """Read one native KB page, optionally searching a managed plain name.

        Search is a substring filter, not an exact/unique match. Only the native
        role filter is sent. Verify the KB's grants separately before adoption.
        Invalid inputs raise ValueError before HTTP; malformed/mismatched pages
        raise safe KnowledgeApiError. This method performs exactly one GET.
        """
        _integer(page, 1, 90_071_992_547_409)
        _integer(limit, 1, 100)
        if type(owner_only) is not bool:
            raise ValueError("owner_only must be boolean")
        params = {"page": page, "limit": limit, "sortBy": "name", "sortOrder": "asc"}
        if search is not None:
            if (
                not isinstance(search, str)
                or not re.fullmatch(r"[A-Za-z0-9 _-]{1,200}", search)
                or not search.strip()
            ):
                raise ValueError("Managed KB search must be bounded plain text")
            params["search"] = search
        if owner_only:
            params["permissions"] = "OWNER"
        payload = self._request("GET", "/knowledgeBase", token, params=params)
        try:
            payload = _mapping(payload)
            if payload.get("success", True) is not True:
                raise ValueError
            rows = _rows(payload["knowledgeBases"], limit)
            pagination = _mapping(payload["pagination"])
            actual_page = _integer(pagination["page"], 1, 90_071_992_547_409)
            actual_limit = _integer(pagination["limit"], 1, 100)
            total = _integer(pagination["totalCount"])
            pages = _integer(pagination["totalPages"])
            has_next = _boolean(pagination["hasNext"])
            has_prev = _boolean(pagination["hasPrev"])
            if (
                (actual_page, actual_limit) != (page, limit)
                or pages != (total + limit - 1) // limit
                or has_next != (page < pages)
                or has_prev != (page > 1)
                or len(rows) > max(0, total - (page - 1) * limit)
            ):
                raise ValueError
            items = tuple(_knowledge_base(row) for row in rows)
            if owner_only and any(item.user_role != "OWNER" for item in items):
                raise ValueError
            return KnowledgeBasePage(
                items, page, limit, total, pages, has_next, has_prev
            )
        except (KeyError, TypeError, ValueError):
            raise KnowledgeApiError("invalid_listing_response") from None

    def list_root_nodes_page(
        self, token: str, *, page: int = 1, limit: int = 50, cursor: str | None = None
    ) -> KnowledgeNodePage:
        """Read one direct root page; collection apps carry sharing_status.

        Includes permissions; does not search descendants or filter out nodes.
        Missing/preparing source copies fail closed rather than prove absence.
        """
        return self._list_nodes_page(token, None, None, page, limit, cursor)

    def list_child_nodes_page(
        self,
        token: str,
        parent_type: str,
        parent_id: str,
        *,
        page: int = 1,
        limit: int = 50,
        cursor: str | None = None,
    ) -> KnowledgeNodePage:
        """Read one direct child page, including files/folders and their KB ids.

        Parent type is app/recordGroup/folder/record and id is a canonical UUID.
        A collection KB is browsed as app. Root upload filenames are compared
        locally by the caller; a folder requires its own child-page traversal.
        Cursors are opaque and must originate from the same browse operation.
        """
        if not isinstance(parent_type, str) or parent_type not in {
            "app",
            "recordGroup",
            "folder",
            "record",
        }:
            raise ValueError("Invalid knowledge hub parent type")
        if not isinstance(parent_id, str) or not re.fullmatch(
            r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", parent_id
        ):
            raise ValueError("Knowledge hub parent must be a canonical UUID")
        return self._list_nodes_page(token, parent_type, parent_id, page, limit, cursor)

    def _list_nodes_page(self, token, parent_type, parent_id, page, limit, cursor):
        _integer(page, 1, 50)
        _integer(limit, 1, 200)
        cursor = _cursor(cursor)
        if cursor is not None and page != 1:
            raise ValueError("Use cursor or page number, not both")
        params = {"limit": limit, "include": "permissions"}
        if cursor is None:
            params.update(page=page, sortBy="name", sortOrder="asc", flattened="false")
        else:
            params["cursor"] = cursor
        path = "/knowledgeBase/knowledge-hub/nodes"
        if parent_id is not None:
            path += f"/{parent_type}/{parent_id}"
        payload = self._request("GET", path, token, params=params)
        try:
            return _node_page(payload, parent_type, parent_id, page, limit, cursor)
        except (KeyError, TypeError, ValueError):
            raise KnowledgeApiError("invalid_listing_response") from None

    def get_record(self, token: str, record_id: str) -> dict:
        """Read indexing/tombstone state under the upstream account's current ACL."""
        payload = self._object(
            self._request(
                "GET", f"/knowledgeBase/record/{_identifier(record_id)}", token
            )
        )
        record = payload.get("record")
        if not isinstance(record, dict) or record.get("id") != record_id:
            raise KnowledgeApiError("resource_mismatch")
        return payload

    def delete_record(self, token: str, record_id: str) -> None:
        """Delete the scoped record; absent is an idempotent terminal result."""
        self._request(
            "DELETE",
            f"/knowledgeBase/record/{_identifier(record_id)}",
            token,
            absent_ok=True,
        )

    def delete_knowledge_base(self, token: str, kb_id: str) -> None:
        """Delete only an explicitly selected owned KB; never enumerate/delete by name."""
        self._request(
            "DELETE", f"/knowledgeBase/{_identifier(kb_id)}", token, absent_ok=True
        )

    def grant_reader(self, token: str, kb_id: str, upstream_user_id: str) -> None:
        """Grant READER to an upstream document-store user id; never grant OWNER/WRITER."""
        self._request(
            "POST",
            f"/knowledgeBase/{_identifier(kb_id)}/permissions",
            token,
            json={"userIds": [_identifier(upstream_user_id)], "role": "READER"},
        )

    def revoke_reader(self, token: str, kb_id: str, upstream_user_id: str) -> None:
        """Revoke the explicit user grant; inherited teams may still grant access."""
        self._request(
            "DELETE",
            f"/knowledgeBase/{_identifier(kb_id)}/permissions",
            token,
            json={"userIds": [_identifier(upstream_user_id)]},
        )

    def upload_text(
        self, token: str, kb_id: str, filename: str, text: str
    ) -> UploadedRecord:
        """Upload one already cleaned UTF-8 text file; validate JSON or SSE acceptance.

        Caller owns exact version/KB mapping and source provenance. This method
        does not make the local version PUBLISHED or imply semantic index ready.
        """
        kb_id = _identifier(kb_id)
        if not isinstance(filename, str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{1,180}\.txt", filename
        ):
            raise ValueError("Managed upload requires a bounded plain .txt filename")
        if not isinstance(text, str) or not text.strip() or len(text) > 2_000_000:
            raise ValueError("Published text must be nonempty and bounded")
        content = text.encode("utf-8")
        payload = self._request(
            "POST",
            f"/knowledgeBase/{kb_id}/upload",
            token,
            files={"files": (filename, content, "text/plain")},
            upload=True,
        )
        try:
            if (
                not isinstance(payload, list)
                or len(payload) != 1
                or not isinstance(payload[0], dict)
                or payload[0].get("error")
                or payload[0].get("failed")
                or payload[0].get("success") is False
                or str(payload[0].get("status", "")).lower() in {"failed", "error"}
                or any(
                    name in payload[0] and payload[0][name] != kb_id
                    for name in ("kbId", "knowledgeBaseId", "recordGroupId")
                )
            ):
                raise ValueError
            return UploadedRecord(_identifier(payload[0]["recordId"]), kb_id)
        except (KeyError, TypeError, ValueError):
            raise KnowledgeApiError("invalid_upload_response", uncertain=True) from None

    def _request(
        self,
        method,
        path,
        token,
        *,
        absent_ok=False,
        upload=False,
        read_timeout=30,
        **body,
    ):
        if (
            not isinstance(token, str)
            or not 1 <= len(token) <= 8192
            or any(not 33 <= ord(char) <= 126 for char in token)
        ):
            raise ValueError("Invalid PipesHub credential")
        mutation = method != "GET"
        try:
            request = httpx.Request(
                method,
                self._origin + "/api/v1" + path,
                headers={
                    "Authorization": "Bearer " + token,
                    "Accept-Encoding": "identity",
                },
                extensions={"timeout": httpx.Timeout(30, read=read_timeout).as_dict()},
                **body,
            )
            with closing(
                self._client.send(
                    request, stream=True, auth=None, follow_redirects=False
                )
            ) as response:
                if response.status_code == 404 and absent_ok:
                    return None
                if not 200 <= response.status_code < 300:
                    raise KnowledgeApiError(
                        f"http_{response.status_code}",
                        uncertain=mutation and response.status_code >= 500,
                    )
                if (
                    response.headers.get("content-encoding", "identity").lower()
                    != "identity"
                ):
                    raise KnowledgeApiError("unsupported_encoding", uncertain=mutation)
                if response.status_code == 204:
                    return None
                raw = bytearray()
                for block in response.iter_bytes(chunk_size=8192):
                    if len(raw) + len(block) > 4 * 1024**2:
                        raise KnowledgeApiError("response_limit", uncertain=mutation)
                    raw.extend(block)
                mime = (
                    response.headers.get("content-type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                if upload and mime == "text/event-stream":
                    return _upload_events(raw.decode("utf-8"))
                if mime != "application/json":
                    raise KnowledgeApiError("invalid_response_type", uncertain=mutation)
                return json.loads(raw, object_pairs_hook=_unique_object)
        except KnowledgeApiError:
            raise
        except Exception:  # noqa: BLE001 - tokens and provider bodies stay private
            raise KnowledgeApiError(
                "transport_or_protocol", uncertain=mutation
            ) from None

    @staticmethod
    def _object(payload):
        if not isinstance(payload, dict):
            raise KnowledgeApiError("invalid_response")
        return payload


def _identifier(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value):
        raise ValueError("Invalid upstream resource identifier")
    return value


def _integer(value, minimum=0, maximum=2**53 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Invalid bounded integer")
    return value


def _boolean(value):
    if type(value) is not bool:
        raise ValueError("Invalid boolean")
    return value


def _mapping(value):
    if not isinstance(value, dict):
        raise TypeError("Invalid listing object")
    return value


def _rows(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError("Invalid listing rows")
    ids = [_identifier(_mapping(row)["id"]) for row in value]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate listing identity")
    return value


def _text(value):
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 4096
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("Invalid bounded listing text")
    return value


def _optional(value, validate):
    return None if value is None else validate(value)


def _choice(value, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValueError("Invalid listing choice")
    return value


def _role(value):
    return _choice(value, {"OWNER", "WRITER", "READER"})


def _cursor(value):
    # Current upstream tokens are opaque signed URL-safe base64 segments; keep
    # encoding/query separators out without decoding or trusting cursor content.
    if value is not None and (
        not isinstance(value, str)
        or not re.fullmatch(r"[A-Za-z0-9_.=-]{1,16384}", value)
    ):
        raise ValueError("Invalid bounded listing cursor")
    return value


def _knowledge_base(row):
    return KnowledgeBaseSummary(
        _identifier(row["id"]),
        _text(row["name"]),
        _identifier(row["createdBy"]),
        _optional(row.get("userRole"), _role),
        _optional(row.get("connectorId"), _identifier),
        _optional(row.get("status"), _text),
    )


def _node(row):
    permission = row.get("permission")
    role = None
    if permission is not None:
        permission = _mapping(permission)
        role = _role(permission["role"])
        _boolean(permission["canEdit"])
        _boolean(permission["canDelete"])
    return KnowledgeNode(
        _identifier(row["id"]),
        _text(row["name"]),
        _choice(row["nodeType"], {"app", "recordGroup", "folder", "record"}),
        _optional(row.get("parentId"), _identifier),
        _choice(row["origin"], {"COLLECTION", "CONNECTOR"}),
        _optional(row.get("connectorId"), _identifier),
        _optional(row.get("recordType"), _text),
        _optional(row.get("indexingStatus"), _text),
        _optional(row.get("mimeType"), _text),
        role,
        _optional(
            row.get("sharingStatus"),
            lambda value: _choice(
                value, {"private", "shared", "workspace", "personal", "team"}
            ),
        ),
        _boolean(row["hasChildren"]),
        _boolean(row.get("isInternal", False)),
        _boolean(row.get("isPlaceholder", False)),
    )


def _node_page(payload, parent_type, parent_id, page, limit, cursor):
    """Validate native browse identity and continuation without inferring totals."""
    payload = _mapping(payload)
    if payload["success"] is not True or payload.get("error") is not None:
        raise ValueError("Unsuccessful listing")
    preparing = _optional(payload.get("preparing"), _boolean)
    not_ready = payload.get("notReady")
    if not_ready is not None and not isinstance(not_ready, list):
        raise ValueError("Invalid source readiness")
    if preparing or not_ready:
        raise KnowledgeApiError("listing_not_ready")
    current = payload.get("currentNode")
    if payload.get("id") != parent_id:
        raise ValueError("Wrong listing parent")
    if parent_id is None:
        if current is not None:
            raise ValueError("Wrong root listing")
    else:
        current = _mapping(current)
        # The connector deliberately accepts folder and record aliases for a
        # folder's actual node type. Do not require an invented KB records field.
        actual = current["nodeType"]
        aliases = {"folder": "record"}
        if current["id"] != parent_id or aliases.get(actual, actual) != aliases.get(
            parent_type, parent_type
        ):
            raise ValueError("Wrong current node")
    rows = _rows(payload["items"], limit)
    items = tuple(_node(row) for row in rows)
    if any(item.parent_id not in {None, parent_id} for item in items):
        raise ValueError("Wrong child placement")
    if parent_type == "app" and any(
        item.origin == "COLLECTION"
        and item.connector_id is not None
        and item.connector_id != parent_id
        for item in items
    ):
        raise ValueError("Wrong child collection")
    pagination = _mapping(payload["pagination"])
    if _integer(pagination["limit"], 1, 200) != limit:
        raise ValueError("Wrong page limit")
    total = _integer(pagination["totalItems"])
    capped = _boolean(pagination.get("totalCapped", False))
    has_next = _boolean(pagination["hasNext"])
    has_prev = _boolean(pagination["hasPrev"])
    following = _cursor(pagination.get("nextCursor"))
    previous = _cursor(pagination.get("prevCursor"))
    if (following is not None and (not has_next or following == cursor)) or (
        previous is not None and (not has_prev or previous == cursor)
    ):
        raise ValueError("Invalid listing continuation")
    actual_page = _optional(
        pagination.get("page"), lambda value: _integer(value, 1, 50)
    )
    pages = _optional(pagination.get("totalPages"), _integer)
    if cursor is None and actual_page != page:
        raise ValueError("Wrong numbered page")
    if cursor is not None and (actual_page is not None or pages is not None):
        raise ValueError("Cursor page must not report an offset page")
    # Access-bound routers may remove rows after counting, while capped totals
    # may be lower than actual rows. Neither relation establishes has_next.
    count = pagination.get("currentPageItems")
    if count is not None and _integer(count) < len(items):
        raise ValueError("Invalid page item count")
    permissions = payload.get("permissions")
    role = None
    if permissions is not None:
        value = _mapping(permissions)["role"]
        role = (
            _choice(value, {"ADMIN", "MEMBER"}) if parent_id is None else _role(value)
        )
    return KnowledgeNodePage(
        parent_id,
        parent_type,
        items,
        limit,
        total,
        capped,
        has_next,
        has_prev,
        following,
        previous,
        actual_page,
        pages,
        role,
    )


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate JSON field")
        result[name] = value
    return result


def _upload_events(text: str) -> list[dict]:
    """Require one terminal success and a final done, never trust HTTP 200 alone."""
    successes, done = [], False
    for frame in text.replace("\r\n", "\n").split("\n\n"):
        event, data = "message", []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip(" "))
        if not data:
            continue
        payload = json.loads("\n".join(data), object_pairs_hook=_unique_object)
        if event in {"file:failed", "error"}:
            raise KnowledgeApiError("upload_rejected", uncertain=True)
        if event == "file:succeeded":
            if done or not isinstance(payload, dict):
                raise KnowledgeApiError("invalid_upload_stream", uncertain=True)
            successes.append(payload)
        elif event == "done":
            summary = payload.get("summary") if isinstance(payload, dict) else None
            if (
                done
                or not isinstance(summary, dict)
                or type(summary.get("total")) is not int
                or summary["total"] != 1
                or type(summary.get("failed")) is not int
                or summary["failed"] != 0
                or type(summary.get("succeeded")) is not int
                or summary["succeeded"] != 1
            ):
                raise KnowledgeApiError("invalid_upload_summary", uncertain=True)
            done = True
    if not done or len(successes) != 1:
        raise KnowledgeApiError("incomplete_upload", uncertain=True)
    return successes
