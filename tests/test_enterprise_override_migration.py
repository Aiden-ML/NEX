"""Upgrade a real pre-override database while preserving its existing grants."""

import tempfile
import unittest
from pathlib import Path

from agentic_rag.persistence.enterprise_access import ENTERPRISE_ACCESS_SCHEMA
from agentic_rag.persistence.sqlite import SQLiteDatabase


class EnterpriseOverrideMigrationTests(unittest.TestCase):
    def test_existing_v12_database_receives_service_tables_without_losing_roles(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "services-upgrade.db"
            old = SQLiteDatabase(path)
            old.execute("DROP TABLE enterprise_member_service_overrides")
            old.execute("DROP TABLE enterprise_role_services")
            old.execute(
                "INSERT INTO enterprise_roles VALUES ('org','engineer','Engineer')"
            )
            old.execute(
                "INSERT INTO enterprise_member_roles VALUES ('org','member','engineer')"
            )
            old.execute("PRAGMA user_version=12")
            old.close()
            for _attempt in range(2):
                upgraded = SQLiteDatabase(path)
                try:
                    self.assertEqual(13, upgraded.fetch_one("PRAGMA user_version")[0])
                    self.assertEqual(
                        "engineer",
                        upgraded.fetch_one(
                            "SELECT role_id FROM enterprise_member_roles"
                        )[0],
                    )
                    self.assertEqual(
                        [], upgraded.fetch_all("SELECT * FROM enterprise_role_services")
                    )
                    self.assertEqual(
                        [],
                        upgraded.fetch_all(
                            "SELECT * FROM enterprise_member_service_overrides"
                        ),
                    )
                finally:
                    upgraded.close()

    def test_existing_v11_database_gets_override_table_and_new_reader_view(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.db"
            old = SQLiteDatabase(path)
            # Reconstruct the actual old schema, rather than testing only a fresh database.
            old.execute("DROP VIEW enterprise_source_readers")
            old.execute("DROP TABLE enterprise_member_source_overrides")
            for statement in ENTERPRISE_ACCESS_SCHEMA.split(";"):
                if statement.strip():
                    old.execute(statement)
            old.execute("INSERT INTO enterprise_roles VALUES ('one','role','Staff')")
            old.execute(
                "INSERT INTO enterprise_member_roles VALUES ('one','alice','role')"
            )
            old.execute("PRAGMA user_version=11")
            old.close()
            upgraded = SQLiteDatabase(path)
            try:
                self.assertEqual(13, upgraded.fetch_one("PRAGMA user_version")[0])
                self.assertEqual(
                    "role",
                    upgraded.fetch_one(
                        "SELECT role_id FROM enterprise_member_roles WHERE tenant_id='one' AND user_id='alice'"
                    )[0],
                )
                self.assertEqual(
                    [],
                    upgraded.fetch_all(
                        "SELECT * FROM enterprise_member_source_overrides"
                    ),
                )
                sql = upgraded.fetch_one(
                    "SELECT sql FROM sqlite_master WHERE type='view' AND name='enterprise_source_readers'"
                )[0]
                self.assertIn("enterprise_member_source_overrides", sql)
            finally:
                upgraded.close()
            reopened = SQLiteDatabase(path)
            try:
                self.assertEqual(13, reopened.fetch_one("PRAGMA user_version")[0])
            finally:
                reopened.close()
