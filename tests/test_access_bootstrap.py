"""Explicit legacy ownership provisioning, atomic audit and refusal to replace owners."""

import unittest
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_bootstrap import bootstrap_resource_access
from agentic_rag.data_platform.access_contracts import ResourceKind
from agentic_rag.data_platform.contracts import DataSource, DocumentVersion, SourceKind
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class AccessBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.store = SQLiteDataPlatformStore(self.database)
        self.source = DataSource("source", "tenant", "Legacy", SourceKind.FILE)
        self.version = DocumentVersion(
            "version", "tenant", "source", "raw", "key", 1, "fixture.txt", "text/plain"
        )
        self.store.save_source(self.source)
        self.store.save_version(self.version)
        self.arguments = {
            "tenant_id": "tenant",
            "source_id": "source",
            "owner_id": "selected-owner",
            "operator_id": "operator",
            "document_keys": ("key",),
        }

    def test_dry_run_then_apply_uses_explicit_owner_and_operator_audit(self):
        plan = bootstrap_resource_access(self.store, **self.arguments)
        self.assertEqual(
            plan, {"applied": False, "selected_resources": 2, "missing_policies": 2}
        )
        self.assertIsNone(
            self.store.get_resource_policy("tenant", ResourceKind.SOURCE, "source")
        )
        bootstrap_resource_access(self.store, **self.arguments, apply=True)
        service = DataPlatformService(self.store, InMemoryIndexPublisher())
        self.assertEqual(
            service.get_version(Principal("tenant", "selected-owner"), "version"),
            self.version,
        )
        with self.assertRaises(PermissionError):
            service.get_version(Principal("tenant", "operator"), "version")
        audit = self.store.list_access_events("tenant", ResourceKind.DOCUMENT, "key")
        self.assertEqual(
            (audit[0].actor_id, audit[0].subject_id, audit[0].action),
            ("operator", "selected-owner", "bootstrap"),
        )
        repeated = bootstrap_resource_access(self.store, **self.arguments, apply=True)
        self.assertEqual(repeated["missing_policies"], 0)
        self.assertEqual(
            len(self.store.list_access_events("tenant", ResourceKind.DOCUMENT, "key")),
            1,
        )
        with self.assertRaises(ValueError):
            bootstrap_resource_access(
                self.store, **{**self.arguments, "owner_id": "new-owner"}, apply=True
            )

    def test_invalid_selection_and_audit_failure_leave_no_partial_policy(self):
        for changes in ({"document_keys": ("missing",)}, {"tenant_id": "other"}):
            with (
                self.subTest(changes=changes),
                self.assertRaises((KeyError, PermissionError)),
            ):
                bootstrap_resource_access(
                    self.store, **{**self.arguments, **changes}, apply=True
                )
        with (
            patch.object(
                self.store,
                "save_access_event",
                side_effect=RuntimeError("audit offline"),
            ),
            self.assertRaises(RuntimeError),
        ):
            bootstrap_resource_access(self.store, **self.arguments, apply=True)
        self.assertIsNone(
            self.store.get_resource_policy("tenant", ResourceKind.SOURCE, "source")
        )

    def test_wrong_parent_and_ambiguous_or_unbounded_inputs_are_rejected(self):
        self.store.save_version(
            DocumentVersion(
                "wrong-parent",
                "tenant",
                "different",
                "raw",
                "other-key",
                1,
                "fixture.txt",
                "text/plain",
            )
        )
        for changes in (
            {"document_keys": ("other-key",)},
            {"owner_id": " owner "},
            {"document_keys": "key"},
            {"apply": "true"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                bootstrap_resource_access(self.store, **{**self.arguments, **changes})
