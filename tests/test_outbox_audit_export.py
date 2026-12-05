"""Verify raw audit snapshots, integrity checks, and no-clobber publication."""

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_STORED, ZipFile

from agentic_rag.persistence import outbox_audit
from agentic_rag.persistence.outbox_audit import (
    export_outbox_audit,
    verify_outbox_audit,
)
from agentic_rag.persistence.sqlite import SQLiteDatabase

OUTBOX = "processing_outbox"
LINEAGE = "lineage_events"
TENANT = "tenant-a"
CREATED_AT = "2026-11-28T06:07:08.123456+00:00"


def _insert_rows(connection, suffix, tenant_id, *, attempt=0, status="pending"):
    """Insert exact persisted values using the production SQLite schema."""
    connection.execute(
        "INSERT INTO processing_outbox VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            f"delivery-{suffix}",
            tenant_id,
            f"job-{tenant_id}",
            f"version-{tenant_id}",
            "process_document",
            attempt,
            status,
            2,
            CREATED_AT,
            CREATED_AT,
            CREATED_AT if status == "delivered" else None,
            "Synthetic error\nwith Unicode: \u96ea" if status == "pending" else None,
        ),
    )
    connection.execute(
        "INSERT INTO lineage_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            f"lineage-{suffix}",
            tenant_id,
            f"job-{tenant_id}",
            "ingested",
            '["input-1",  "input-2"]',
            '["version-1"]',
            '{"z": null, "text": "\u96ea", "escaped": "\\n"}',
            "2026-11-28T14:07:08+08:00",
        ),
    )


def _stored_rows(path, table):
    """Read the actual SQLite columns and values for independent comparison."""
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        return [
            dict(row)
            for row in connection.execute(f"SELECT * FROM {table} ORDER BY id")
        ]


class OutboxAuditExportTests(unittest.TestCase):
    """Exercise the operator entry point against the current WAL-mode schema."""

    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.database_path = self.directory / "current data #1.db"
        self.output = self.directory / "audit.zip"
        with closing(SQLiteDatabase(self.database_path)):
            pass
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            _insert_rows(connection, "z", TENANT, attempt=1)
            _insert_rows(connection, "a", TENANT, status="delivered")
            _insert_rows(connection, "m", TENANT, attempt=2, status="cancelled")
            _insert_rows(connection, "foreign", "tenant-b")

    def export(self, **options):
        """Export the selected tenant from the test database."""
        return export_outbox_audit(
            database_path=self.database_path,
            tenant_id=TENANT,
            output_path=self.output,
            **options,
        )

    def assert_no_temporary_file(self):
        self.assertEqual(list(self.directory.glob(".outbox-audit-*.tmp")), [])

    def test_export_preserves_exact_current_rows_and_verifies(self):
        before = {
            table: _stored_rows(self.database_path, table)
            for table in (OUTBOX, LINEAGE)
        }
        manifest = self.export(batch_size=1)

        self.assertEqual(verify_outbox_audit(self.output), manifest)
        self.assertEqual(manifest["format_version"], 1)
        self.assertEqual(manifest["tenant_id"], TENANT)
        with ZipFile(self.output) as archive:
            self.assertEqual(
                archive.namelist(),
                [f"{OUTBOX}.ndjson", f"{LINEAGE}.ndjson", "manifest.json"],
            )
            self.assertTrue(
                all(entry.compress_type == ZIP_STORED for entry in archive.infolist())
            )
            self.assertEqual(json.loads(archive.read("manifest.json")), manifest)
            for table, persisted in before.items():
                name = f"{table}.ndjson"
                raw = archive.read(name)
                rows = [json.loads(line) for line in raw.splitlines()]
                self.assertEqual(
                    rows, [row for row in persisted if row["tenant_id"] == TENANT]
                )
                self.assertEqual(len(rows), 3)
                self.assertEqual(
                    manifest["entries"][name],
                    {
                        "row_count": 3,
                        "byte_count": len(raw),
                        "sha256": sha256(raw).hexdigest(),
                    },
                )
                self.assertEqual(_stored_rows(self.database_path, table), persisted)
        if os.name == "posix":
            self.assertEqual(self.output.stat().st_mode & 0o077, 0)
        self.assert_no_temporary_file()

    def test_sqlite_tables_share_snapshot_during_concurrent_commit(self):
        write_entry = outbox_audit._write_entry

        def insert_between_reads(archive, name, cursor, batch_size, remaining_bytes):
            result = write_entry(archive, name, cursor, batch_size, remaining_bytes)
            if name == f"{OUTBOX}.ndjson":
                with closing(sqlite3.connect(self.database_path)) as writer, writer:
                    _insert_rows(writer, "concurrent", TENANT, attempt=3)
            return result

        with patch.object(outbox_audit, "_write_entry", insert_between_reads):
            manifest = self.export()

        with ZipFile(self.output) as archive:
            for table in (OUTBOX, LINEAGE):
                name = f"{table}.ndjson"
                self.assertEqual(manifest["entries"][name]["row_count"], 3)
                self.assertNotIn(b"concurrent", archive.read(name))
                self.assertTrue(
                    any(
                        row["id"].endswith("concurrent")
                        for row in _stored_rows(self.database_path, table)
                    )
                )

    def test_export_includes_archived_rows_in_the_same_entry(self):
        initial = _stored_rows(self.database_path, OUTBOX)
        with closing(sqlite3.connect(self.database_path)) as writer, writer:
            writer.execute(
                "INSERT INTO processing_outbox_archive SELECT * FROM processing_outbox WHERE status = 'delivered'"
            )
            writer.execute("DELETE FROM processing_outbox WHERE status = 'delivered'")
        manifest = self.export(batch_size=1)
        self.assertEqual(manifest["entries"][f"{OUTBOX}.ndjson"]["row_count"], 3)
        with ZipFile(self.output) as archive:
            rows = [
                json.loads(line)
                for line in archive.read(f"{OUTBOX}.ndjson").splitlines()
            ]
        self.assertEqual(rows, [row for row in initial if row["tenant_id"] == TENANT])

    def test_verifier_rejects_changed_payload_with_valid_zip_crc(self):
        self.export()
        modified = self.directory / "modified.zip"
        with ZipFile(self.output) as source, ZipFile(modified, "w") as target:
            for name in source.namelist():
                contents = source.read(name)
                if name == f"{OUTBOX}.ndjson":
                    contents = contents.replace(b"delivery-a", b"delivery-x", 1)
                target.writestr(name, contents)

        with self.assertRaisesRegex(ValueError, "does not match its manifest"):
            verify_outbox_audit(modified)

    def test_existing_output_is_protected(self):
        original = b"another operator's output"
        self.output.write_bytes(original)

        with self.assertRaises(FileExistsError):
            self.export()

        self.assertEqual(self.output.read_bytes(), original)
        self.assert_no_temporary_file()

    def test_output_created_during_verification_is_protected(self):
        original = b"another operator's output"

        def verify_then_create(path):
            manifest = verify_outbox_audit(path)
            self.output.write_bytes(original)
            return manifest

        with (
            patch.object(outbox_audit, "verify_outbox_audit", verify_then_create),
            self.assertRaises(FileExistsError),
        ):
            self.export()

        self.assertEqual(self.output.read_bytes(), original)
        self.assert_no_temporary_file()

    def test_failed_second_table_removes_temporary_file(self):
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.execute("DROP TABLE lineage_events")

        with self.assertRaisesRegex(
            sqlite3.OperationalError, "no such table: lineage_events"
        ):
            self.export()

        self.assertFalse(self.output.exists())
        self.assert_no_temporary_file()

    def test_limit_covers_both_entries(self):
        manifest = self.export()
        total = sum(entry["byte_count"] for entry in manifest["entries"].values())
        self.output = self.directory / "limited.zip"

        with self.assertRaisesRegex(ValueError, "exceeds the data limit"):
            self.export(max_data_bytes=total - 1)

        self.assertFalse(self.output.exists())
        self.assert_no_temporary_file()
        self.assertEqual(self.export(max_data_bytes=total), manifest)

    def test_cli_reports_counts_or_safe_error_type(self):
        backend = Path(__file__).resolve().parents[1]
        script = backend / "scripts" / "export_data_outbox_audit.py"
        config = {
            "database_path": str(self.database_path),
            "tenant_id": TENANT,
            "output_path": str(self.output),
        }
        for expected_code, expected_status in (
            (
                0,
                {
                    "passed": True,
                    "format_version": 1,
                    "row_counts": {OUTBOX: 3, LINEAGE: 3},
                },
            ),
            (1, {"passed": False, "error_type": "ValueError"}),
        ):
            with self.subTest(expected_code=expected_code):
                if expected_code:
                    config["database_url"] = (
                        "postgresql://operator:synthetic-secret@invalid/db"
                    )
                result = subprocess.run(
                    [sys.executable, str(script)],
                    input=json.dumps(config) + "\n",
                    env={**os.environ, "PYTHONPATH": str(backend / "src")},
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=10,
                )
                self.assertEqual(result.returncode, expected_code)
                self.assertEqual(json.loads(result.stdout), expected_status)
                self.assertEqual(result.stderr, "")
