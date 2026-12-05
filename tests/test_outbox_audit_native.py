"""Prove tenant audit export reads both tables from one real PostgreSQL snapshot."""

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.persistence.outbox_audit import verify_outbox_audit
from agentic_rag.persistence.postgres import PostgresDatabase

POSTGRES_DSN = os.getenv("TEST_OUTBOX_AUDIT_POSTGRES_DSN")
CLI = Path(__file__).resolve().parents[1] / "scripts/export_data_outbox_audit.py"
TENANT_ID = "audit-native-tenant"
STAMP = "2026-11-28T08:00:00+00:00"


def insert_fixture(connection, tenant_id, marker):
    """Insert one wholly synthetic delivery and its linked audit event."""
    connection.execute(
        """INSERT INTO processing_outbox
           (id, tenant_id, job_id, version_id, operation, job_attempt, status,
            delivery_attempts, available_at, created_at, delivered_at, last_error)
           VALUES (%s, %s, %s, %s, 'process_document', 0, 'delivered', 1, %s, %s, %s, NULL)""",
        (
            "delivery-" + marker,
            tenant_id,
            "job-" + marker,
            "version-" + marker,
            STAMP,
            STAMP,
            STAMP,
        ),
    )
    connection.execute(
        """INSERT INTO lineage_events
           (id, tenant_id, job_id, event_type, input_ids_json, output_ids_json,
            metadata_json, created_at)
           VALUES (%s, %s, %s, 'ingested', %s, %s, %s, %s)""",
        (
            "event-" + marker,
            tenant_id,
            "job-" + marker,
            '["raw-' + marker + '"]',
            '["version-' + marker + '"]',
            '{"verbatim":"合成审计记录"}',
            STAMP,
        ),
    )


@unittest.skipUnless(POSTGRES_DSN, "requires a disposable PostgreSQL test DSN")
class NativeOutboxAuditTests(unittest.TestCase):
    def test_concurrent_insert_is_excluded_from_both_archive_entries(self):
        suffix = uuid4().hex
        schema_name = "outbox_audit_" + suffix
        role_name = "outbox_reader_" + suffix
        schema = sql.Identifier(schema_name)
        role = sql.Identifier(role_name)
        dsn = make_conninfo(POSTGRES_DSN, options=f"-c search_path={schema_name}")
        application_name = "outbox-export-" + suffix
        reader_dsn = make_conninfo(
            dsn,
            options=f"-c search_path={schema_name} -c role={role_name}",
            application_name=application_name,
        )
        admin = self.enterContext(
            psycopg.connect(POSTGRES_DSN, autocommit=True, connect_timeout=5)
        )
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        self.addCleanup(admin.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
        admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(role))
        self.addCleanup(self.drop_role, admin, role)
        database = PostgresDatabase(dsn)
        database.close()
        writer = self.enterContext(
            psycopg.connect(dsn, autocommit=True, connect_timeout=5)
        )
        writer.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(schema, role))
        writer.execute(
            sql.SQL(
                "GRANT SELECT ON processing_outbox, processing_outbox_archive, lineage_events TO {}"
            ).format(role)
        )
        insert_fixture(writer, TENANT_ID, "visible")
        insert_fixture(writer, TENANT_ID, "archived")
        insert_fixture(writer, "excluded-neighbor", "foreign")
        with writer.transaction():
            writer.execute(
                "INSERT INTO processing_outbox_archive SELECT * FROM processing_outbox WHERE id = 'delivery-archived'"
            )
            writer.execute(
                "DELETE FROM processing_outbox WHERE id = 'delivery-archived'"
            )
        with psycopg.connect(reader_dsn, connect_timeout=5) as read_role:
            self.assertEqual(
                read_role.execute(
                    "SELECT current_user, has_table_privilege('processing_outbox', 'INSERT')"
                ).fetchone(),
                (role_name, False),
            )

        archive_path = Path(self.enterContext(TemporaryDirectory())) / "audit.zip"
        configuration = {
            "tenant_id": TENANT_ID,
            "database_url": reader_dsn,
            "output_path": str(archive_path),
            "batch_size": 1,
        }
        with subprocess.Popen(
            [sys.executable, "-B", str(CLI)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        ) as exporter:
            try:
                with writer.transaction():
                    writer.execute("LOCK TABLE lineage_events IN ACCESS EXCLUSIVE MODE")
                    exporter.stdin.write(json.dumps(configuration) + "\n")
                    exporter.stdin.close()
                    self.await_lineage_read(
                        admin, application_name, schema_name, exporter
                    )
                    self.assertFalse(archive_path.exists())
                    insert_fixture(writer, TENANT_ID, "arrived-during-export")
                self.assertEqual(exporter.wait(timeout=15), 0)
                result = json.load(exporter.stdout)
            finally:
                if exporter.poll() is None:
                    exporter.kill()
                    exporter.wait(timeout=5)

        self.assertEqual(
            result["row_counts"], {"processing_outbox": 2, "lineage_events": 2}
        )
        self.assertNotIn(reader_dsn, json.dumps(result))
        self.assertEqual(verify_outbox_audit(archive_path)["tenant_id"], TENANT_ID)
        with ZipFile(archive_path) as archive:
            outbox = [
                json.loads(line)
                for line in archive.read("processing_outbox.ndjson").splitlines()
            ]
            lineage = [
                json.loads(line)
                for line in archive.read("lineage_events.ndjson").splitlines()
            ]
        self.assertEqual(
            [row["id"] for row in outbox], ["delivery-archived", "delivery-visible"]
        )
        self.assertEqual(
            [row["id"] for row in lineage], ["event-archived", "event-visible"]
        )
        self.assertEqual(lineage[0]["metadata_json"], '{"verbatim":"合成审计记录"}')
        for table, count in (
            ("processing_outbox", 2),
            ("processing_outbox_archive", 1),
            ("lineage_events", 3),
        ):
            query = sql.SQL("SELECT count(*) FROM {} WHERE tenant_id = %s").format(
                sql.Identifier(table)
            )
            self.assertEqual(writer.execute(query, (TENANT_ID,)).fetchone(), (count,))

    def drop_role(self, connection, role):
        connection.execute(sql.SQL("DROP OWNED BY {}").format(role))
        connection.execute(sql.SQL("DROP ROLE {}").format(role))

    def await_lineage_read(self, connection, application_name, schema_name, exporter):
        """Wait for the named cursor to block after the outbox SELECT took its snapshot."""
        deadline = time.monotonic() + 12
        while exporter.poll() is None and time.monotonic() < deadline:
            if connection.execute(
                """SELECT 1 FROM pg_locks locks JOIN pg_stat_activity activity USING (pid)
                   WHERE activity.application_name = %s AND NOT locks.granted
                     AND locks.relation = to_regclass(%s)""",
                (application_name, schema_name + ".lineage_events"),
            ).fetchone():
                return
            time.sleep(0.08)
        self.fail("Exporter did not wait for the expected lineage table lock")
