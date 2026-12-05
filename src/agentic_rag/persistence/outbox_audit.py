"""Export exact outbox and lineage rows from one operator-scoped database snapshot."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, ZipFile

FORMAT_VERSION = 1
_TABLES = ("processing_outbox", "lineage_events")
_ENTRY_NAMES = tuple(f"{table}.ndjson" for table in _TABLES)
_MANIFEST_NAME = "manifest.json"
_MAX_MANIFEST_BYTES = 16_384


def export_outbox_audit(
    *,
    tenant_id: str,
    output_path: str | Path,
    database_url: str | None = None,
    database_path: str | Path | None = None,
    batch_size: int = 512,
    max_data_bytes: int | None = None,
) -> dict:
    """Publish a verified ZIP for one tenant and return its manifest.

    Supply exactly one PostgreSQL DSN or existing SQLite file. ``batch_size``
    is 1–1000 rows per fetch. ``max_data_bytes`` optionally limits the sum of
    both NDJSON entry sizes. Crossing the limit fails the whole export.

    Use an existing, operator-controlled parent directory with restrictive
    ACLs. The archive holds raw persisted values. The destination filesystem
    must support hard links. An existing destination raises FileExistsError,
    and database, serialization, verification and filesystem errors propagate.
    """
    _validate_tenant_id(tenant_id)
    if (database_url is None) == (database_path is None):
        raise ValueError("Provide exactly one database location")
    if database_url is not None and (
        not isinstance(database_url, str) or not database_url.strip()
    ):
        raise ValueError("Provide a nonempty PostgreSQL DSN")
    if type(batch_size) is not int or not 1 <= batch_size <= 1000:
        raise ValueError("Batch size must be between 1 and 1000")
    if max_data_bytes is not None and (
        type(max_data_bytes) is not int or max_data_bytes < 1
    ):
        raise ValueError("Data limit must be a positive integer")

    destination = Path(output_path)
    if os.path.lexists(destination):
        raise FileExistsError("Export destination already exists")

    temporary_path = None
    try:
        with NamedTemporaryFile(
            dir=destination.parent, prefix=".outbox-audit-", suffix=".tmp", delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            entries = {}
            remaining_bytes = max_data_bytes
            with (
                ZipFile(temporary, "w", compression=ZIP_STORED) as archive,
                _snapshot(database_url, database_path) as connection,
            ):
                postgres = database_url is not None
                archive_relation = _outbox_archive_relation(connection, postgres)
                parameter = "%s" if postgres else "?"
                for table, name in zip(_TABLES, _ENTRY_NAMES, strict=True):
                    if postgres:
                        cursor = connection.cursor(name=f"audit_{table}")
                    else:
                        cursor = connection.cursor()
                    with closing(cursor):
                        query = f"SELECT * FROM {table} WHERE tenant_id = {parameter}"
                        parameters = (tenant_id,)
                        if (
                            table == "processing_outbox"
                            and archive_relation is not None
                        ):
                            query += f" UNION ALL SELECT * FROM {archive_relation} WHERE tenant_id = {parameter}"
                            parameters += (tenant_id,)
                        cursor.execute(query + " ORDER BY id", parameters)
                        entries[name] = _write_entry(
                            archive, name, cursor, batch_size, remaining_bytes
                        )
                    if remaining_bytes is not None:
                        remaining_bytes -= entries[name]["byte_count"]
                manifest = {
                    "format_version": FORMAT_VERSION,
                    "tenant_id": tenant_id,
                    "entries": entries,
                }
                archive.writestr(_MANIFEST_NAME, _json_bytes(manifest) + b"\n")
            temporary.flush()
            os.fsync(temporary.fileno())

        manifest = verify_outbox_audit(temporary_path)
        # Linking publishes the complete inode and fails atomically if the name exists.
        os.link(temporary_path, destination)
        return manifest
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def verify_outbox_audit(path: str | Path) -> dict:
    """Stream a version-1 archive, verify its entries, and return its manifest.

    Raise ValueError for invalid structure, tenant, counts, or digests. ZIP,
    decoding, and filesystem errors may also propagate.
    """
    with ZipFile(path) as archive:
        if sorted(archive.namelist()) != sorted((*_ENTRY_NAMES, _MANIFEST_NAME)) or any(
            entry.compress_type != ZIP_STORED for entry in archive.infolist()
        ):
            raise ValueError("Unexpected audit archive entries")
        if archive.getinfo(_MANIFEST_NAME).file_size > _MAX_MANIFEST_BYTES:
            raise ValueError("Audit manifest is too large")
        manifest = json.loads(archive.read(_MANIFEST_NAME))
        if (
            not isinstance(manifest, dict)
            or set(manifest) != {"format_version", "tenant_id", "entries"}
            or type(manifest["format_version"]) is not int
            or manifest["format_version"] != FORMAT_VERSION
            or not isinstance(manifest["entries"], dict)
            or set(manifest["entries"]) != set(_ENTRY_NAMES)
        ):
            raise ValueError("Invalid audit manifest")
        tenant_id = manifest["tenant_id"]
        _validate_tenant_id(tenant_id)

        for name in _ENTRY_NAMES:
            digest = sha256()
            row_count = byte_count = 0
            with archive.open(name) as entry:
                for line in entry:
                    row = json.loads(line)
                    if (
                        not line.endswith(b"\n")
                        or not isinstance(row, dict)
                        or row.get("tenant_id") != tenant_id
                    ):
                        raise ValueError("Invalid audit row")
                    digest.update(line)
                    row_count += 1
                    byte_count += len(line)
            expected = manifest["entries"][name]
            if (
                not isinstance(expected, dict)
                or type(expected.get("row_count")) is not int
                or type(expected.get("byte_count")) is not int
                or expected
                != {
                    "row_count": row_count,
                    "byte_count": byte_count,
                    "sha256": digest.hexdigest(),
                }
            ):
                raise ValueError("Audit entry does not match its manifest")
    return manifest


@contextmanager
def _snapshot(database_url, database_path):
    """Open a dedicated read transaction without application schema initialization."""
    if database_url is not None:
        import psycopg
        from psycopg.rows import dict_row

        with (
            psycopg.connect(
                database_url, row_factory=dict_row, connect_timeout=5
            ) as connection,
            connection.transaction(),
        ):
            connection.execute(
                "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
            ).close()
            yield connection
    else:
        uri = Path(database_path).absolute().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN").close()
            yield connection


def _outbox_archive_relation(connection, postgres: bool) -> str | None:
    """Resolve an optional archive table in the same schema as the active outbox."""
    if postgres:
        from psycopg import sql

        with closing(
            connection.execute(
                """SELECT ns.nspname
               FROM pg_catalog.pg_class AS active
               JOIN pg_catalog.pg_namespace AS ns ON ns.oid = active.relnamespace
               JOIN pg_catalog.pg_class AS archive ON archive.relnamespace = ns.oid
               WHERE active.oid = pg_catalog.to_regclass('processing_outbox')
                 AND archive.relname = 'processing_outbox_archive'
                 AND archive.relkind IN ('r', 'p')"""
            )
        ) as cursor:
            row = cursor.fetchone()
        if row is None:
            return None
        return sql.Identifier(row["nspname"], "processing_outbox_archive").as_string(
            connection
        )
    with closing(
        connection.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE name = 'processing_outbox_archive' AND type = 'table'"
        )
    ) as cursor:
        return (
            "main.processing_outbox_archive" if cursor.fetchone() is not None else None
        )


def _write_entry(archive, name, cursor, batch_size, remaining_bytes):
    """Write one stored entry with a digest over the exact encoded records."""
    digest = sha256()
    row_count = byte_count = 0
    with archive.open(name, "w", force_zip64=True) as entry:
        while rows := cursor.fetchmany(batch_size):
            for row in rows:
                line = _json_bytes(dict(row)) + b"\n"
                byte_count += len(line)
                if remaining_bytes is not None and byte_count > remaining_bytes:
                    raise ValueError("Audit export exceeds the data limit")
                entry.write(line)
                digest.update(line)
                row_count += 1
    return {
        "row_count": row_count,
        "byte_count": byte_count,
        "sha256": digest.hexdigest(),
    }


def _json_bytes(value) -> bytes:
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("ascii")


def _validate_tenant_id(tenant_id: str) -> None:
    if not isinstance(tenant_id, str) or not tenant_id.strip() or len(tenant_id) > 256:
        raise ValueError("An explicit tenant ID of at most 256 characters is required")
