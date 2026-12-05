"""Exercise resource authorization on real SQLite, including revocation before publication."""

import unittest
from dataclasses import replace
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole, ResourceKind
from agentic_rag.data_platform.contracts import DataSource, JobStatus, SourceKind
from agentic_rag.data_platform.parsing import StandardDocumentParser
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.runtime.auth import HmacBearerAuthenticator, _encode


class DataAccessTests(unittest.TestCase):
    def setUp(self):
        self.database = SQLiteDatabase(":memory:")
        self.addCleanup(self.database.close)
        self.store = SQLiteDataPlatformStore(self.database)
        self.publisher = InMemoryIndexPublisher()
        self.service = DataPlatformService(self.store, self.publisher)
        self.owner, self.peer = (
            Principal("tenant", "owner"),
            Principal("tenant", "peer"),
        )
        self.source = self.service.register_source(
            self.owner, name="Private source", kind=SourceKind.FILE
        )
        self.version, self.job = self.ingest(self.owner)

    def ingest(self, principal, *, key="fixture", source=None):
        return self.service.ingest_text(
            principal,
            source_id=(source or self.source).id,
            document_key=key,
            name="fixture.txt",
            text="Synthetic permission test content",
        )

    def test_same_tenant_without_grant_cannot_read_or_mutate_resources(self):
        self.assertEqual(self.service.list_sources(self.peer), [])
        for operation in (
            lambda: self.service.get_source(self.peer, self.source.id),
            lambda: self.service.get_version(self.peer, self.version.id),
            lambda: self.service.get_job(self.peer, self.job),
            lambda: self.service.get_delivery(self.peer, self.job),
            lambda: self.service.get_lineage(self.peer, self.version.id),
            lambda: self.service.process_document(self.peer, self.version.id, self.job),
            lambda: self.service.rebuild_document(self.peer, self.version.id),
            lambda: self.service.delete_version(self.peer, self.version.id),
            lambda: self.service.retry_job(self.peer, self.job),
            lambda: self.ingest(self.peer, key="unauthorized"),
        ):
            with self.subTest(operation=operation), self.assertRaises(PermissionError):
                operation()
        self.assertEqual(
            self.service.get_job(self.owner, self.job).status, JobStatus.QUEUED
        )
        self.assertIsNone(self.store.get_lease("tenant", self.job))

    def test_reader_can_inspect_document_but_cannot_write_or_manage(self):
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.READER
        )
        self.assertEqual(self.service.list_sources(self.peer), [self.source])
        self.assertEqual(
            self.service.get_version(self.peer, self.version.id), self.version
        )
        self.assertEqual(
            self.service.get_job(self.peer, self.job).status, JobStatus.QUEUED
        )
        self.assertTrue(self.service.get_lineage(self.peer, self.version.id))
        for operation in (
            lambda: self.ingest(self.peer, key="new"),
            lambda: self.service.rebuild_document(self.peer, self.version.id),
            lambda: self.service.delete_version(self.peer, self.version.id),
            lambda: self.service.process_document(self.peer, self.version.id, self.job),
            lambda: self.service.access.grant(
                self.peer, self.source, "third", AccessRole.EDITOR
            ),
            lambda: self.service.access.inspect(self.peer, self.version),
            lambda: self.service.access.set_inheritance(self.peer, self.version, False),
        ):
            with self.subTest(operation=operation), self.assertRaises(PermissionError):
                operation()

    def test_authorization_does_not_enumerate_other_resource_members(self):
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.READER
        )
        with patch.object(
            self.store,
            "list_resource_grants",
            side_effect=AssertionError("must not enumerate members"),
        ):
            self.assertEqual(
                self.service.get_version(self.peer, self.version.id), self.version
            )

    def test_source_editor_can_ingest_but_cannot_take_ownership_or_manage(self):
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.EDITOR
        )
        version, job = self.ingest(self.peer, key="peer-upload")
        policy = self.store.get_resource_policy(
            "tenant", ResourceKind.DOCUMENT, version.document_key
        )
        self.assertEqual(policy.owner_id, self.owner.user_id)
        self.service.process_document(self.peer, version.id, job)
        with self.assertRaises(PermissionError):
            self.service.access.set_inheritance(self.peer, version, False)
        self.service.access.revoke(self.owner, self.source, self.peer.user_id)
        with self.assertRaises(PermissionError):
            self.service.get_version(self.peer, version.id)

    def test_document_editor_can_rebuild_without_source_editor_access(self):
        self.service.access.set_inheritance(self.owner, self.version, False)
        self.service.access.grant(
            self.owner, self.version, self.peer.user_id, AccessRole.EDITOR
        )
        rebuilt, job = self.service.rebuild_document(self.peer, self.version.id)
        self.assertEqual(rebuilt.version, 2)
        self.assertEqual(self.service.get_version(self.peer, rebuilt.id), rebuilt)
        self.service.process_document(self.peer, rebuilt.id, job)
        with self.assertRaises(PermissionError):
            self.service.get_source(self.peer, self.source.id)
        with self.assertRaises(PermissionError):
            self.ingest(self.peer, key="unshared-document")

    def test_inheritance_toggle_explicit_grants_and_parent_revoke_are_dynamic(self):
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.READER
        )
        self.service.access.set_inheritance(self.owner, self.version, False)
        with self.assertRaises(PermissionError):
            self.service.get_version(self.peer, self.version.id)
        self.service.access.grant(
            self.owner, self.version, self.peer.user_id, AccessRole.READER
        )
        self.service.access.revoke(self.owner, self.source, self.peer.user_id)
        self.assertEqual(
            self.service.get_version(self.peer, self.version.id), self.version
        )
        self.service.access.revoke(self.owner, self.version, self.peer.user_id)
        with self.assertRaises(PermissionError):
            self.service.get_version(self.peer, self.version.id)

    def test_revocation_during_parse_prevents_user_publication(self):
        self.service.access.grant(
            self.owner, self.source, self.peer.user_id, AccessRole.EDITOR
        )
        original = StandardDocumentParser().parse

        def revoke_then_parse(raw):
            self.service.access.revoke(self.owner, self.source, self.peer.user_id)
            return original(raw)

        with (
            patch.object(self.service._parser, "parse", side_effect=revoke_then_parse),
            self.assertRaises(PermissionError),
        ):
            self.service.process_document(self.peer, self.version.id, self.job)
        self.assertEqual(self.publisher.published, {})
        self.assertEqual(
            self.service.get_job(self.owner, self.job).status, JobStatus.FAILED
        )

    def test_permission_and_audit_changes_rollback_together(self):
        with (
            patch.object(
                self.store,
                "save_access_event",
                side_effect=RuntimeError("audit unavailable"),
            ),
            self.assertRaises(RuntimeError),
        ):
            self.service.access.grant(
                self.owner, self.source, self.peer.user_id, AccessRole.MANAGER
            )
        self.assertIsNone(self.service.access.role(self.peer, self.source))
        self.assertEqual(
            len(self.service.access.inspect(self.owner, self.source)["audit"]), 1
        )

    def test_owner_cannot_be_removed_and_cross_source_key_cannot_be_reused(self):
        with self.assertRaises(PermissionError):
            self.service.access.revoke(self.owner, self.source, self.owner.user_id)
        second = self.service.register_source(
            self.owner, name="Second", kind=SourceKind.FILE
        )
        with self.assertRaises(ValueError):
            self.ingest(self.owner, source=second)
        self.assertEqual(len(self.store.list_versions("tenant", "fixture")), 1)

    def test_legacy_resources_deny_access_without_automatic_claim(self):
        legacy = DataSource("legacy", "tenant", "Legacy", SourceKind.FILE)
        self.store.save_source(legacy)
        with self.assertRaises(PermissionError):
            self.service.get_source(self.owner, legacy.id)
        self.assertNotIn(legacy, self.service.list_sources(self.owner))
        self.assertIsNone(
            self.store.get_resource_policy("tenant", ResourceKind.SOURCE, legacy.id)
        )

    def test_worker_name_does_not_bypass_acl_and_system_cannot_cross_tenants(self):
        forged = Principal("tenant", "worker:consumer")
        with self.assertRaises(PermissionError):
            self.service.process_document(forged, self.version.id, self.job)
        system = replace(forged, is_system=True)
        self.service.process_document(system, self.version.id, self.job)
        with self.assertRaises(PermissionError):
            self.service.access.role(replace(system, tenant_id="other"), self.version)

    def test_auth_never_mints_or_accepts_system_privilege(self):
        auth = HmacBearerAuthenticator("synthetic-secret", clock=lambda: 100)
        with self.assertRaises(ValueError):
            auth.create_token(replace(self.owner, is_system=True))
        payload = _encode(
            {
                "tenant_id": "tenant",
                "user_id": "worker:consumer",
                "exp": 200,
                "is_system": True,
            }
        )
        principal = auth.authenticate(f"Bearer {payload}.{auth._sign(payload)}")
        self.assertFalse(principal.is_system)
        with self.assertRaises(PermissionError):
            self.service.get_version(principal, self.version.id)
