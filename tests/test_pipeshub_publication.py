"""Exercise publication recovery through the real local document lifecycle."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid5

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import DocumentStatus, SourceKind
from agentic_rag.data_platform.pipeshub_publication import (
    PipesHubIndexPublisher,
    PublicationAccount,
    PublicationError,
)
from agentic_rag.data_platform.publication_contracts import PublicationStatus
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.providers.pipeshub_blocks import BlocksPushResult, PipesHubBlocksClient
from agentic_rag.providers.pipeshub_knowledge import (
    KnowledgeApiError,
    KnowledgeBasePage,
    KnowledgeBaseSummary,
    PipesHubKnowledgeClient,
)

_KB_ID = "31880cae-fa8a-4e38-9993-1e88ffbec9be"
_CONTENT_REV = "0" * 16
_NAMESPACE = UUID("5f3c1a52-8e0e-5b64-9d0a-1c5b7f2f6a10")


class PublisherTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "data.db"
        self.owner = Principal("tenant-a", "owner")
        self.worker = Principal("tenant-a", "worker", is_system=True)
        self.account = PublicationAccount("upstream-owner", "synthetic-auth")
        self.knowledge = Mock(spec=PipesHubKnowledgeClient)
        self.blocks = Mock(spec=PipesHubBlocksClient)
        self.knowledge.create_knowledge_base.return_value = _KB_ID
        self.knowledge.get_knowledge_base.side_effect = self._workspace
        self.knowledge.has_owner_only_permissions.return_value = True
        self.knowledge.list_knowledge_bases_page.side_effect = self._listing
        self.knowledge.get_record.side_effect = self._record
        self.blocks.push_text_blocks.side_effect = self._push
        self.indexing = "COMPLETED"
        self._open_database()
        source = self.service.register_source(
            self.owner, name="Fixture", kind=SourceKind.FILE
        )
        self.version, self.job = self.service.ingest_text(
            self.owner,
            source_id=source.id,
            document_key="report",
            name="report.txt",
            text="A valid synthetic monthly revenue report for the publication acceptance fixture.",
        )

    def _open_database(self):
        database = SQLiteDatabase(self.path)
        self.database = database
        self.addCleanup(database.connection.close)
        self.store = SQLiteDataPlatformStore(database)
        self.publisher = PipesHubIndexPublisher(
            self.store,
            self.knowledge,
            self.blocks,
            lambda tenant, user: (
                self.account if (tenant, user) == ("tenant-a", "owner") else None
            ),
            store_id="native-test",
            readiness_wait_seconds=0,
        )
        self.service = DataPlatformService(self.store, self.publisher)

    def _intent(self):
        return self.store.get_publication("tenant-a", self.version.id, "native-test")

    def _workspace(self, token, kb_id):
        return {
            "id": kb_id,
            "name": self._intent().kb_name,
            "createdBy": "upstream-owner",
            "userRole": "OWNER",
        }

    def _listing(self, token, *, page, limit, search, owner_only):
        summary = KnowledgeBaseSummary(
            _KB_ID, search, "upstream-owner", "OWNER", None, None
        )
        return KnowledgeBasePage((summary,), page, limit, 1, 1, False, False)

    def _push(self, token, kb_id, *, external_record_id, version, **kwargs):
        self.assertEqual(token, "synthetic-auth")
        self.assertEqual(self._intent().status, PublicationStatus.PUSHING)
        self.assertFalse(self.database.connection.in_transaction)
        record_id = str(
            uuid5(_NAMESPACE, f"native-org\x1f{kb_id}\x1f{external_record_id}")
        )
        return BlocksPushResult(
            record_id,
            kb_id,
            external_record_id,
            version,
            _CONTENT_REV,
            "created",
            True,
            "newRecord",
            "QUEUED",
        )

    def _record(self, token, record_id):
        return {
            "record": {
                "id": record_id,
                "orgId": "native-org",
                "connectorId": _KB_ID,
                "version": self.version.version,
                "mimeType": "application/blocks",
                "externalRevisionId": "pb1:" + "a" * 64 + ":" + _CONTENT_REV,
                "indexingStatus": self.indexing,
            }
        }

    def _process(self):
        return self.service.process_document(self.worker, self.version.id, self.job)

    def _retry(self):
        self.service.retry_job(self.owner, self.job)
        return self._process()

    def test_restart_from_accepted_receipt_without_push_or_premature_publish(self):
        self.indexing = "IN_PROGRESS"
        with self.assertRaisesRegex(PublicationError, "native_index_pending"):
            self._process()
        self.assertEqual(self._intent().status, PublicationStatus.SUBMITTED)
        self.assertEqual(
            self.service.get_version(self.owner, self.version.id).status,
            DocumentStatus.DRAFT,
        )
        self.assertEqual(self.store.list_chunks("tenant-a", self.version.id), [])
        self.database.connection.close()
        self._open_database()
        self.indexing = "COMPLETED"
        self.assertEqual(self._retry().status, DocumentStatus.PUBLISHED)
        self.assertEqual(self._intent().status, PublicationStatus.INDEXED)
        self.assertEqual(
            tuple(
                chunk.id
                for chunk in self.store.list_chunks("tenant-a", self.version.id)
            ),
            self._intent().chunk_ids,
        )
        self.knowledge.create_knowledge_base.assert_called_once()
        self.blocks.push_text_blocks.assert_called_once()

    def test_unknown_create_does_not_reissue_and_adopts_one_verified_private_kb(self):
        self.knowledge.create_knowledge_base.side_effect = KnowledgeApiError(
            "transport_or_protocol", uncertain=True
        )
        with self.assertRaisesRegex(PublicationError, "transport_or_protocol"):
            self._process()
        self.assertEqual(self._intent().status, PublicationStatus.CREATING)
        self.assertEqual(self._retry().status, DocumentStatus.PUBLISHED)
        self.knowledge.create_knowledge_base.assert_called_once()
        self.knowledge.list_knowledge_bases_page.assert_called_once()

    def test_unknown_push_replays_same_payload(self):
        self.blocks.push_text_blocks.side_effect = KnowledgeApiError(
            "transport_or_protocol", uncertain=True
        )
        with self.assertRaises(PublicationError):
            self._process()
        self.assertEqual(self._intent().status, PublicationStatus.PUSHING)
        self.blocks.push_text_blocks.side_effect = self._push
        self.assertEqual(self._retry().status, DocumentStatus.PUBLISHED)
        first, replay = self.blocks.push_text_blocks.call_args_list
        self.assertEqual(first, replay)
        self.knowledge.create_knowledge_base.assert_called_once()

    def test_shared_workspace_never_gets_blocks(self):
        self.knowledge.has_owner_only_permissions.return_value = False
        with self.assertRaisesRegex(PublicationError, "workspace_not_private"):
            self._process()
        self.blocks.push_text_blocks.assert_not_called()

    def test_inconsistent_ready_record_cannot_publish(self):
        record = self.knowledge.get_record.side_effect

        def wrong_record(token, record_id):
            return {"record": {**record(token, record_id)["record"], "version": True}}

        self.knowledge.get_record.side_effect = wrong_record
        with self.assertRaisesRegex(
            PublicationError, "native_record_identity_mismatch"
        ):
            self._process()
        self.assertEqual(self._intent().status, PublicationStatus.SUBMITTED)

    def test_tombstone_precedes_native_delete_and_survives_unknown_result(self):
        self._process()
        self.knowledge.delete_knowledge_base.side_effect = KnowledgeApiError(
            "transport_or_protocol", uncertain=True
        )
        with self.assertRaises(PublicationError):
            self.service.delete_version(self.owner, self.version.id)
        self.assertEqual(self._intent().status, PublicationStatus.DELETING)
        self.assertEqual(
            self.service.get_version(self.owner, self.version.id).status,
            DocumentStatus.DELETED,
        )
        self.knowledge.delete_knowledge_base.side_effect = None
        self.service.delete_version(self.owner, self.version.id)
        self.assertEqual(self._intent().status, PublicationStatus.DELETED)
        self.assertEqual(self._process().status, DocumentStatus.DELETED)
        self.blocks.push_text_blocks.assert_called_once()

    def test_changed_native_account_cannot_reuse_intent(self):
        self.indexing = "QUEUED"
        with self.assertRaises(PublicationError):
            self._process()
        self.account = replace(self.account, upstream_user_id="different-native-user")
        with self.assertRaisesRegex(PublicationError, "publication_account_changed"):
            self._retry()
        self.knowledge.get_record.assert_called_once()
