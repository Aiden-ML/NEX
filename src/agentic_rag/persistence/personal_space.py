"""Owner-scoped personal directories and immutable original file contents."""

import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import PurePath
from typing import Any

from agentic_rag.contracts import Principal
from agentic_rag.persistence.postgres import PostgresDatabase
from agentic_rag.persistence.sqlite import SQLiteDatabase

UPLOAD_BYTES = 8 * 1024 * 1024
QUOTA_BYTES = 1024 * 1024 * 1024
ENTRY_LIMIT = 5000

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS personal_space_catalogues (
        tenant_id TEXT NOT NULL, owner_id TEXT NOT NULL, revision INTEGER NOT NULL,
        entries_json TEXT NOT NULL, PRIMARY KEY (tenant_id,owner_id)
    )""",
    """CREATE TABLE IF NOT EXISTS personal_space_files (
        tenant_id TEXT NOT NULL, owner_id TEXT NOT NULL, id TEXT NOT NULL,
        name TEXT NOT NULL, content_type TEXT NOT NULL, original BYTEA NOT NULL,
        size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
        PRIMARY KEY (tenant_id,owner_id,id)
    )""",
)


class PersonalSpaceConflict(ValueError):
    """A stale directory or reused immutable file ID cannot replace newer data."""


def validate_name(name: str) -> None:
    """Reject names that are empty, contain path separators or control characters."""
    if (
        not name.strip()
        or len(name) > 255
        or name in {".", ".."}
        or any(character in name for character in "/\\")
        or any(ord(character) < 32 or ord(character) == 127 for character in name)
    ):
        raise ValueError("Invalid personal file or folder name")


class PersonalSpaceStore:
    """Persist originals and a versioned directory under the authenticated owner.

    Files are immutable so existing references keep their original contents.
    Retained originals, including trash and older edits, count toward the quota.
    Directory updates use optimistic revisions inside the owner's transaction.
    """

    def __init__(
        self,
        database: SQLiteDatabase | PostgresDatabase,
        *,
        quota_bytes: int = QUOTA_BYTES,
    ) -> None:
        self._db = database
        self.quota_bytes = quota_bytes
        with database.document_transaction("personal-space-schema", "v1"):
            for statement in _SCHEMA:
                database.execute(statement)

    def _scope(self, principal: Principal) -> tuple[str, str]:
        return principal.tenant_id, principal.user_id

    def _transaction(self, principal: Principal):
        return self._db.document_transaction(
            principal.tenant_id, f"personal-space:{principal.user_id}"
        )

    def snapshot(self, principal: Principal) -> dict[str, Any]:
        """Return the caller's catalogue and server-measured storage usage."""
        with self._transaction(principal):
            rows = self._db.fetch_all(
                """SELECT revision,entries_json FROM personal_space_catalogues
                   WHERE tenant_id=? AND owner_id=?""",
                self._scope(principal),
            )
            return {
                "revision": rows[0]["revision"] if rows else 0,
                "entries": json.loads(rows[0]["entries_json"]) if rows else [],
                "used_bytes": self._usage(principal),
                "quota_bytes": self.quota_bytes,
            }

    def _usage(self, principal: Principal) -> int:
        return self._db.fetch_one(
            """SELECT COALESCE(SUM(size_bytes),0) AS total FROM personal_space_files
               WHERE tenant_id=? AND owner_id=?""",
            self._scope(principal),
        )["total"]

    def save_file(
        self,
        principal: Principal,
        file_id: str,
        name: str,
        content_type: str,
        body: bytes,
    ) -> None:
        """Save bounded immutable bytes; retries with the same contents are safe.

        Raises ValueError for invalid names, upload limits or quota exhaustion,
        and PersonalSpaceConflict if the ID already identifies different bytes.
        """
        validate_name(name)
        if len(body) > UPLOAD_BYTES:
            raise ValueError("File exceeds the upload limit")
        digest = sha256(body).hexdigest()
        with self._transaction(principal):
            existing = self._db.fetch_all(
                """SELECT sha256,content_type,name FROM personal_space_files
                   WHERE tenant_id=? AND owner_id=? AND id=?""",
                (*self._scope(principal), file_id),
            )
            if existing:
                item = existing[0]
                if (item["sha256"], item["content_type"], item["name"]) != (
                    digest,
                    content_type,
                    name,
                ):
                    raise PersonalSpaceConflict(
                        "File ID already contains another original"
                    )
                return
            count = self._db.fetch_one(
                """SELECT COUNT(*) AS total FROM personal_space_files
                   WHERE tenant_id=? AND owner_id=?""",
                self._scope(principal),
            )["total"]
            if (
                count >= ENTRY_LIMIT
                or self._usage(principal) + len(body) > self.quota_bytes
            ):
                raise ValueError("Personal storage quota exceeded")
            self._db.execute(
                """INSERT INTO personal_space_files
                   (tenant_id,owner_id,id,name,content_type,original,size_bytes,sha256)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    *self._scope(principal),
                    file_id,
                    name,
                    content_type,
                    body,
                    len(body),
                    digest,
                ),
            )

    def read_file(self, principal: Principal, file_id: str) -> tuple[str, str, bytes]:
        """Read one owned original; another owner receives the same missing result."""
        row = self._db.fetch_one(
            """SELECT name,content_type,original FROM personal_space_files
               WHERE tenant_id=? AND owner_id=? AND id=?""",
            (*self._scope(principal), file_id),
        )
        return row["name"], row["content_type"], bytes(row["original"])

    def write_text(
        self, principal: Principal, operation_id: str, arguments: dict
    ) -> dict:
        """Atomically save an Agent text file against the reviewed directory revision.

        Existing entries require their explicit ID; no name collision silently
        overwrites a file. New immutable originals preserve older references.
        The caller must enforce execution permission before invoking this method.
        """
        name, content = arguments["name"], arguments["content"]
        validate_name(name)
        mime = {
            ".md": "text/markdown",
            ".txt": "text/plain",
            ".csv": "text/csv",
            ".json": "application/json",
            ".yaml": "text/yaml",
            ".yml": "text/yaml",
            ".log": "text/plain",
        }.get(PurePath(name).suffix.lower())
        if mime is None or len(content) > 64000:
            raise ValueError("Agent saves support text files up to 64000 characters")
        body = content.encode("utf-8")
        with self._transaction(principal):
            current = self.snapshot(principal)
            if current["revision"] != arguments["revision"]:
                raise PersonalSpaceConflict(
                    "Directory changed since this write was requested; request a new operation"
                )
            entries = current["entries"]
            parent_id = arguments.get("parent_id")
            target = arguments.get("replace_entry_id")
            if parent_id and not any(
                entry["id"] == parent_id
                and entry["kind"] == "folder"
                and not entry.get("trashed")
                for entry in entries
            ):
                raise ValueError("Target folder is unavailable")
            previous = (
                next(
                    (
                        entry
                        for entry in entries
                        if entry["id"] == target
                        and not entry.get("trashed")
                        and entry["kind"] == "file"
                    ),
                    None,
                )
                if target
                else None
            )
            if target and previous is None:
                raise KeyError("Target file is unavailable")
            identifier = "agent_" + operation_id.removeprefix("operation_")
            entry = {
                "id": target or identifier,
                "storageId": identifier,
                "name": name,
                "kind": "file",
                "parentId": parent_id,
                "size": len(body),
                "type": mime,
                "updatedAt": datetime.now(UTC).isoformat(),
            }
            self.save_file(principal, identifier, name, mime, body)
            updated = (
                [entry if item["id"] == target else item for item in entries]
                if target
                else [*entries, entry]
            )
            saved = self.replace_catalogue(principal, current["revision"], updated)
        return {
            "entry_id": entry["id"],
            "storage_id": identifier,
            "name": name,
            "parent_id": parent_id,
            "size_bytes": len(body),
            "sha256": sha256(body).hexdigest(),
            "revision": saved["revision"],
            "updated_existing": previous is not None,
        }

    def replace_catalogue(
        self, principal: Principal, revision: int, entries: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Atomically replace a validated tree, rejecting stale client revisions."""
        with self._transaction(principal):
            current = self.snapshot(principal)
            if current["revision"] != revision:
                raise PersonalSpaceConflict(
                    "Personal directory changed; reload before saving"
                )
            self._validate_entries(principal, entries)
            self._db.execute(
                """INSERT INTO personal_space_catalogues
                   (tenant_id,owner_id,revision,entries_json) VALUES (?,?,?,?)
                   ON CONFLICT (tenant_id,owner_id) DO UPDATE SET
                   revision=excluded.revision,entries_json=excluded.entries_json""",
                (*self._scope(principal), revision + 1, json.dumps(entries)),
            )
            return self.snapshot(principal)

    def _validate_entries(
        self, principal: Principal, entries: list[dict[str, Any]]
    ) -> None:
        if len(entries) > ENTRY_LIMIT:
            raise ValueError("Too many personal files and folders")
        by_id = {entry["id"]: entry for entry in entries}
        if len(by_id) != len(entries):
            raise ValueError("Duplicate personal entry ID")
        names: set[tuple[str | None, str]] = set()
        checked_parent_chains: set[str] = set()
        blobs = {
            row["id"]: row
            for row in self._db.fetch_all(
                """SELECT id,size_bytes,content_type FROM personal_space_files
                   WHERE tenant_id=? AND owner_id=?""",
                self._scope(principal),
            )
        }
        for entry in entries:
            validate_name(entry["name"])
            parent_id = entry.get("parentId")
            if parent_id:
                parent = by_id.get(parent_id)
                if not parent or parent["kind"] != "folder":
                    raise ValueError("Personal entry parent must be an existing folder")
                if not entry.get("trashed") and parent.get("trashed"):
                    raise ValueError(
                        "An active entry cannot be inside a trashed folder"
                    )
            seen = {entry["id"]}
            while parent_id and parent_id not in checked_parent_chains:
                if parent_id in seen:
                    raise ValueError("Personal folders cannot contain a cycle")
                seen.add(parent_id)
                parent = by_id.get(parent_id)
                if not parent or parent["kind"] != "folder":
                    raise ValueError("Personal entry parent must be an existing folder")
                parent_id = parent.get("parentId")
            checked_parent_chains.update(seen)
            name_key = (entry.get("parentId"), entry["name"].casefold())
            if not entry.get("trashed"):
                if name_key in names:
                    raise ValueError("Duplicate name inside a personal folder")
                names.add(name_key)
            trash_root = entry.get("trashRoot")
            if entry.get("trashed") and (
                not trash_root or not by_id.get(trash_root, {}).get("trashed")
            ):
                raise ValueError("A trashed entry must belong to a valid trash group")
            if entry["kind"] == "file":
                blob = blobs.get(entry.get("storageId") or entry["id"])
                if not blob or (
                    entry["size"],
                    entry["type"] or "application/octet-stream",
                ) != (blob["size_bytes"], blob["content_type"]):
                    raise ValueError(
                        "Personal file metadata must match its owned original"
                    )
            elif entry["size"] != 0 or entry.get("storageId"):
                raise ValueError("Folders cannot identify file contents")
