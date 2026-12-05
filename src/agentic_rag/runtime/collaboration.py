"""Durable organization conversations with consent and channel-scoped originals."""

import json
from time import time
from uuid import uuid4

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.catalog_contracts import CatalogQuery
from agentic_rag.data_platform.contracts import DocumentStatus, SourceKind
from agentic_rag.persistence.personal_space import PersonalSpaceStore, validate_name
from agentic_rag.runtime.collaboration_bundles import (
    list_entries,
    pack_entries,
    read_entry,
)
from agentic_rag.runtime.user_settings import UserSettings
from agentic_rag.runtime.workspace_notices import WorkspaceNotices

FILE_BYTES = 8 * 1024 * 1024
CHANNEL_BYTES = 64 * 1024 * 1024
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS collaboration_channels (
        id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, kind TEXT NOT NULL,
        name TEXT NOT NULL, creator_id TEXT NOT NULL, recipient_id TEXT,
        pair_key TEXT, status TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
        UNIQUE(tenant_id,pair_key))""",
    """CREATE TABLE IF NOT EXISTS collaboration_members (
        channel_id TEXT NOT NULL REFERENCES collaboration_channels(id),
        user_id TEXT NOT NULL, PRIMARY KEY(channel_id,user_id))""",
    """CREATE TABLE IF NOT EXISTS collaboration_messages (
        id TEXT PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES collaboration_channels(id),
        author_id TEXT NOT NULL, content TEXT NOT NULL, mentions TEXT NOT NULL,
        nonce TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL,
        UNIQUE(channel_id,author_id,nonce))""",
    """CREATE INDEX IF NOT EXISTS collaboration_message_order
        ON collaboration_messages(channel_id,created_at,id)""",
    """CREATE TABLE IF NOT EXISTS collaboration_files (
        id TEXT PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES collaboration_channels(id),
        owner_id TEXT NOT NULL, message_id TEXT REFERENCES collaboration_messages(id),
        name TEXT NOT NULL, content_type TEXT NOT NULL, original BYTEA NOT NULL,
        size_bytes INTEGER NOT NULL, kind TEXT NOT NULL, created_at DOUBLE PRECISION NOT NULL)""",
)


class Collaboration:
    """Require current tenant membership and accepted conversations on every read/write.

    Sharing copies only selected originals or a complete bounded folder/library snapshot. It never
    grants access to the sender's directory or other knowledge-base documents.
    Uploaded drafts remain readable only by their owner until a message binds
    them. Membership is checked again when downloading shared bytes.
    """

    def __init__(
        self, database, accounts, data, notices: WorkspaceNotices | None = None
    ) -> None:
        self.db, self.accounts, self.data = database, accounts, data
        self.notices = notices
        self.settings = UserSettings(database, accounts)
        self.personal = PersonalSpaceStore(database)
        with database.document_transaction("collaboration-schema", "v1"):
            for statement in _SCHEMA:
                database.execute(statement)

    def directory(self, principal: Principal) -> list[dict]:
        """Return safe same-organization member identifiers without credentials."""
        if not self.accounts:
            raise PermissionError("Organization member directory is not configured")
        return self.settings.public_profiles(principal)

    def _channel(self, principal: Principal, channel_id: str, *, active=True):
        self.settings.require_member(principal)
        row = self.db.fetch_one(
            """SELECT c.* FROM collaboration_channels c
               JOIN collaboration_members m ON c.id=m.channel_id
               WHERE c.tenant_id=? AND c.id=? AND m.user_id=?""",
            (principal.tenant_id, channel_id, principal.user_id),
        )
        if active and row["status"] != "active":
            raise PermissionError("The private chat request must be accepted first")
        return row

    def _members(self, channel_id: str) -> list[str]:
        return [
            row["user_id"]
            for row in self.db.fetch_all(
                "SELECT user_id FROM collaboration_members WHERE channel_id=? ORDER BY user_id",
                (channel_id,),
            )
        ]

    def require_active_channel(self, principal: Principal, channel_id: str) -> None:
        """Check channel membership and consent before accepting an attachment body."""
        self._channel(principal, channel_id)

    def _summary(self, row, principal: Principal) -> dict:
        members = self._members(row["id"])
        name = row["name"]
        if row["kind"] == "direct":
            other = next(user for user in members if user != principal.user_id)
            _, username = self.accounts.session_identity(
                Principal(principal.tenant_id, other)
            )
            name = username or "成员"
        return {
            "id": row["id"],
            "name": name,
            "kind": row["kind"],
            "status": row["status"],
            "creator_id": row["creator_id"],
            "recipient_id": row["recipient_id"],
            "members": members,
            "created_at": row["created_at"],
        }

    def channels(self, principal: Principal) -> list[dict]:
        """List only conversations that include the current account."""
        self.settings.require_member(principal)
        rows = self.db.fetch_all(
            """SELECT c.* FROM collaboration_channels c
               JOIN collaboration_members m ON c.id=m.channel_id
               WHERE c.tenant_id=? AND m.user_id=? ORDER BY c.created_at DESC LIMIT 200""",
            (principal.tenant_id, principal.user_id),
        )
        return [self._summary(row, principal) for row in rows]

    def create(
        self, principal: Principal, kind: str, name: str, members: list[str]
    ) -> dict:
        """Create a group or a pending direct request; accepted direct pairs are reused."""
        username = self.settings.require_member(principal)
        others = set(members) - {principal.user_id}
        if (
            not others
            or len(others) > 49
            or any(
                self.accounts.session_identity(Principal(principal.tenant_id, user_id))[
                    1
                ]
                is None
                for user_id in others
            )
        ):
            raise ValueError("Select existing members of this organization")
        if kind == "direct" and len(others) != 1:
            raise ValueError("A private conversation requires one recipient")
        if kind == "group" and not name.strip():
            raise ValueError("A group name is required")
        people = sorted(others | {principal.user_id})
        pair = ":".join(people) if kind == "direct" else None
        with self.db.document_transaction(
            principal.tenant_id, f"conversation:{pair or uuid4().hex}"
        ):
            existing = (
                self.db.fetch_all(
                    "SELECT * FROM collaboration_channels WHERE tenant_id=? AND pair_key=?",
                    (principal.tenant_id, pair),
                )
                if pair
                else []
            )
            if existing:
                channel_id = existing[0]["id"]
                if existing[0]["status"] == "declined":
                    self.db.execute(
                        """UPDATE collaboration_channels SET status='pending',creator_id=?,
                           recipient_id=? WHERE id=?""",
                        (principal.user_id, next(iter(others)), channel_id),
                    )
            else:
                channel_id = f"channel_{uuid4().hex}"
                self.db.execute(
                    """INSERT INTO collaboration_channels
                       (id,tenant_id,kind,name,creator_id,recipient_id,pair_key,status,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        channel_id,
                        principal.tenant_id,
                        kind,
                        name.strip(),
                        principal.user_id,
                        next(iter(others)) if pair else None,
                        pair,
                        "pending" if pair else "active",
                        time(),
                    ),
                )
                for user_id in people:
                    self.db.execute(
                        "INSERT INTO collaboration_members(channel_id,user_id) VALUES (?,?)",
                        (channel_id, user_id),
                    )
            row = self._channel(principal, channel_id, active=False)
            if self.notices and row["status"] == "pending":
                self.notices.notify(
                    Principal(principal.tenant_id, row["recipient_id"]),
                    kind="direct_request",
                    title=f"{username} 的私聊申请",
                    content="同意后可以发送消息和分享文件。",
                    href="/channels",
                    dedup_key=f"request:{channel_id}:{row['creator_id']}",
                )
            return self._summary(row, principal)

    def decide(self, principal: Principal, channel_id: str, accepted: bool) -> dict:
        """Only the intended recipient may accept or decline a pending private request."""
        with self.db.document_transaction(principal.tenant_id, channel_id):
            row = self._channel(principal, channel_id, active=False)
            if row["recipient_id"] != principal.user_id or row["status"] != "pending":
                raise PermissionError("Only the pending request recipient may respond")
            status = "active" if accepted else "declined"
            self.db.execute(
                "UPDATE collaboration_channels SET status=? WHERE id=?",
                (status, channel_id),
            )
            return self._summary({**dict(row), "status": status}, principal)

    def messages(
        self,
        principal: Principal,
        channel_id: str,
        before: float | None = None,
        *,
        before_id: str | None = None,
    ) -> dict:
        """Read 50 messages before a timestamp and optional same-time message ID."""
        self._channel(principal, channel_id)
        if before_id is not None and before is None:
            raise ValueError("Message cursor ID requires a timestamp")
        boundary = ""
        parameters: tuple[str | float, ...] = (channel_id,)
        if before is not None:
            if before_id is None:
                boundary = " AND created_at<?"
                parameters += (before,)
            else:
                boundary = " AND (created_at,id)<(?,?)"
                parameters += (before, before_id)
        rows = self.db.fetch_all(
            "SELECT * FROM collaboration_messages WHERE channel_id=?"
            + boundary
            + " ORDER BY created_at DESC,id DESC LIMIT 51",
            parameters,
        )
        items = [self._message(row) for row in reversed(rows[:50])]
        return {
            "items": items,
            "before": rows[49]["created_at"] if len(rows) > 50 else None,
        }

    def _message(self, row) -> dict:
        files = self.db.fetch_all(
            """SELECT id,name,size_bytes,kind FROM collaboration_files
               WHERE message_id=? ORDER BY created_at,id""",
            (row["id"],),
        )
        return {
            "id": row["id"],
            "author_id": row["author_id"],
            "content": row["content"],
            "mentions": json.loads(row["mentions"]),
            "created_at": row["created_at"],
            "files": [dict(file) for file in files],
        }

    def send(
        self,
        principal: Principal,
        channel_id: str,
        content: str,
        mentions: list[str],
        files: list[str],
        nonce: str,
    ) -> dict:
        """Atomically persist text, valid member mentions and caller-owned file drafts.

        Retrying the same author/nonce returns the existing receipt. Invalid or
        already-sent attachment IDs reject the entire message without side effects.
        """
        with self.db.document_transaction(principal.tenant_id, channel_id):
            channel = self._channel(principal, channel_id)
            if not content.strip() and not files:
                raise ValueError("A message needs text or an attachment")
            if not set(mentions).issubset(self._members(channel_id)):
                raise ValueError("Mentions must identify conversation members")
            old = self.db.fetch_all(
                "SELECT * FROM collaboration_messages WHERE channel_id=? AND author_id=? AND nonce=?",
                (channel_id, principal.user_id, nonce),
            )
            if old:
                return self._message(old[0])
            for file_id in set(files):
                self.db.fetch_one(
                    """SELECT id FROM collaboration_files WHERE id=? AND channel_id=?
                       AND owner_id=? AND message_id IS NULL""",
                    (file_id, channel_id, principal.user_id),
                )
            message_id = f"message_{uuid4().hex}"
            self.db.execute(
                """INSERT INTO collaboration_messages
                   (id,channel_id,author_id,content,mentions,nonce,created_at) VALUES (?,?,?,?,?,?,?)""",
                (
                    message_id,
                    channel_id,
                    principal.user_id,
                    content.strip(),
                    json.dumps(sorted(set(mentions))),
                    nonce,
                    time(),
                ),
            )
            for file_id in set(files):
                self.db.execute(
                    "UPDATE collaboration_files SET message_id=? WHERE id=?",
                    (message_id, file_id),
                )
            if self.notices:
                recipients = set(mentions)
                if channel["kind"] == "direct":
                    recipients.update(self._members(channel_id))
                recipients.discard(principal.user_id)
                author = self.settings.require_member(principal)
                for recipient in recipients:
                    self.notices.notify(
                        Principal(principal.tenant_id, recipient),
                        kind="mention" if recipient in mentions else "message",
                        title=f"{author} {'@ 了你' if recipient in mentions else '发来消息'}",
                        content=content[:200] or "发送了分享文件。",
                        href="/channels",
                        dedup_key=f"message:{message_id}",
                    )
            return self._message(
                self.db.fetch_one(
                    "SELECT * FROM collaboration_messages WHERE id=?", (message_id,)
                )
            )

    def upload(
        self,
        principal: Principal,
        channel_id: str,
        name: str,
        content_type: str,
        body: bytes,
        kind: str = "upload",
    ) -> dict:
        """Retain actual bounded bytes as a draft owned by the sender in this channel."""
        validate_name(name)
        if len(body) > FILE_BYTES:
            raise ValueError("Channel file exceeds 8 MiB")
        with self.db.document_transaction(principal.tenant_id, channel_id):
            self._channel(principal, channel_id)
            usage = self.db.fetch_one(
                "SELECT COALESCE(SUM(size_bytes),0) AS total,COUNT(*) AS count FROM collaboration_files WHERE channel_id=?",
                (channel_id,),
            )
            if usage["total"] + len(body) > CHANNEL_BYTES or usage["count"] >= 1000:
                raise ValueError("Conversation attachment storage limit reached")
            file_id = f"share_{uuid4().hex}"
            self.db.execute(
                """INSERT INTO collaboration_files
                   (id,channel_id,owner_id,name,content_type,original,size_bytes,kind,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    file_id,
                    channel_id,
                    principal.user_id,
                    name,
                    content_type,
                    body,
                    len(body),
                    kind,
                    time(),
                ),
            )
            return {"id": file_id, "name": name, "size_bytes": len(body), "kind": kind}

    def share(
        self, principal: Principal, channel_id: str, kind: str, resource_id: str
    ) -> dict:
        """Copy readable originals or a selected folder/library snapshot for read-only viewing.

        Recipients receive an immutable copy, not live source access. A snapshot
        includes at most 100 entries/8 MiB; oversized selections fail wholly.
        """
        self._channel(principal, channel_id)
        if kind in ("personal_folder", "knowledge_base"):
            name, entries = self._share_entries(principal, kind, resource_id)
            body = pack_entries(entries)
            return self.upload(
                principal,
                channel_id,
                f"{name[:240]}.zip",
                "application/zip",
                body,
                kind,
            )
        if kind == "personal":
            entries = self.personal.snapshot(principal)["entries"]
            entry = next(
                (
                    item
                    for item in entries
                    if item["id"] == resource_id
                    and item["kind"] == "file"
                    and not item.get("trashed")
                ),
                None,
            )
            if not entry:
                raise KeyError(resource_id)
            _, content_type, body = self.personal.read_file(
                principal, entry.get("storageId") or entry["id"]
            )
            name = entry["name"]
        elif kind == "knowledge":
            version = self.data.get_chat_reference(principal, resource_id)
            name = f"{version.name[:240]}.txt"
            content_type, body = (
                "text/plain; charset=utf-8",
                version.cleaned_text.encode("utf-8"),
            )
        else:
            raise ValueError("Unknown share kind")
        return self.upload(principal, channel_id, name, content_type, body, kind)

    def _share_entries(self, principal, kind, resource_id):
        if kind == "personal_folder":
            entries = self.personal.snapshot(principal)["entries"]
            by_id = {
                entry["id"]: entry for entry in entries if not entry.get("trashed")
            }
            root = by_id.get(resource_id)
            if not root or root["kind"] != "folder":
                raise KeyError(resource_id)
            contents = []
            total_bytes = 0
            for entry in by_id.values():
                if entry["id"] == resource_id:
                    continue
                names = [entry["name"]]
                parent = entry.get("parentId")
                while parent and parent != resource_id:
                    ancestor = by_id.get(parent)
                    if not ancestor:
                        break
                    names.insert(0, ancestor["name"])
                    parent = ancestor.get("parentId")
                if parent != resource_id:
                    continue
                path = "/".join(names)
                if len(contents) >= 100 or len(path) > 4096:
                    raise ValueError(
                        "Shared folders support at most 100 entries and paths up to 4096 characters"
                    )
                if entry["kind"] == "folder":
                    contents.append((f"{path}/", "application/x-directory", b""))
                else:
                    _, mime, body = self.personal.read_file(
                        principal, entry.get("storageId") or entry["id"]
                    )
                    total_bytes += len(body)
                    if total_bytes > FILE_BYTES:
                        raise ValueError("Shared folder contents exceed 8 MiB")
                    contents.append((path, mime, body))
            return root["name"], contents
        source = self.data.get_source(principal, resource_id)
        if source.kind == SourceKind.DATABASE:
            raise ValueError("Select a knowledge base, not a database connection")
        page = self.data.catalog.documents(
            principal,
            CatalogQuery(
                source_id=resource_id, status=DocumentStatus.PUBLISHED, limit=100
            ),
        )
        if page.next_after_key:
            raise ValueError("Share at most 100 published documents at once")
        contents = []
        total_bytes = 0
        for item in page.items:
            version = self.data.get_chat_reference(principal, item.id)
            # Version IDs disambiguate documents with the same visible filename.
            name = version.name.replace("/", "_").replace("\\", "_")[:170]
            name = "".join(character for character in name if ord(character) >= 32)
            body = version.cleaned_text.encode("utf-8")
            total_bytes += len(body)
            if total_bytes > FILE_BYTES:
                raise ValueError("Shared knowledge-base text exceeds 8 MiB")
            contents.append(
                (f"{name}-{version.id}.txt", "text/plain; charset=utf-8", body)
            )
        self.data.get_source(principal, resource_id)
        return source.name, contents

    def bundle_entries(self, principal, channel_id, file_id):
        """List a channel snapshot only after membership and sent/draft visibility checks."""
        body = self._bundle(principal, channel_id, file_id)
        return list_entries(body)

    def bundle_entry(self, principal, channel_id, file_id, index):
        """Read one snapshot entry with the same current membership checks as downloading."""
        return read_entry(self._bundle(principal, channel_id, file_id), index)

    def _bundle(self, principal, channel_id, file_id):
        _, _, body = self.download(principal, channel_id, file_id)
        row = self.db.fetch_one(
            "SELECT kind FROM collaboration_files WHERE id=? AND channel_id=?",
            (file_id, channel_id),
        )
        if row["kind"] not in ("personal_folder", "knowledge_base"):
            raise ValueError("File is not a folder or knowledge-base snapshot")
        return body

    def download(
        self, principal: Principal, channel_id: str, file_id: str
    ) -> tuple[str, str, bytes]:
        """Return a bound original only to channel members; drafts stay owner-private."""
        self._channel(principal, channel_id)
        row = self.db.fetch_one(
            """SELECT * FROM collaboration_files WHERE id=? AND channel_id=?
               AND (message_id IS NOT NULL OR owner_id=?)""",
            (file_id, channel_id, principal.user_id),
        )
        return row["name"], row["content_type"], bytes(row["original"])
