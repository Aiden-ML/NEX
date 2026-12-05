"""Exercise managed retrieval against the native HTTP shape and local authority."""

import json
import unittest
from dataclasses import replace

import httpx

from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.pipeshub_publication import PublicationAccount
from agentic_rag.data_platform.processing import InMemoryIndexPublisher
from agentic_rag.data_platform.publication_contracts import IndexPublication
from agentic_rag.data_platform.publication_contracts import PublicationStatus as State
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.data_platform.store import InMemoryDataPlatformStore
from agentic_rag.persistence.enterprise_access import EnterpriseAccessStore
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.retrieval.managed_pipeshub import ManagedPipesHubRetriever
from agentic_rag.retrieval.pipeshub import PipesHubRetriever
from agentic_rag.runtime.enterprise_access import EnterpriseAccessService

STORE_ID = "native"


def native_hit(record_id, ordinal=0, score=0.8):
    """Build the developer /retrieve response shape from upstream test_retrieve."""
    return {
        "id": f"virtual-{record_id}:{ordinal}",
        "text": "untrusted upstream text",
        "score": score,
        "record": {"recordId": record_id, "name": "untrusted title"},
        "citation": {
            "url": "https://untrusted.test/citation",
            "recordUrl": "https://untrusted.test/record",
            "pageNum": [99],
            "blockIndex": ordinal,
        },
    }


class ManagedPipesHubTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.configure_store(InMemoryDataPlatformStore())

    def configure_store(self, store):
        self.store = store
        self.service = DataPlatformService(store, InMemoryIndexPublisher())
        self.reader = Principal("tenant", "reader", "local-user-token")
        self.owner = Principal("tenant", "owner")
        self.other_owner = Principal("tenant", "other-owner")
        self.accounts = {}
        self.calls = []

    def publish(self, key, owner=None, *, grant=True, state=State.INDEXED):
        owner = owner or self.owner
        native_user_id = f"native-{owner.user_id}"
        self.accounts.setdefault(
            (owner.tenant_id, owner.user_id),
            PublicationAccount(native_user_id, f"credential-{owner.user_id}"),
        )
        source = self.service.register_source(owner, name=key, kind=SourceKind.FILE)
        version, job_id = self.service.ingest_file(
            owner,
            source_id=source.id,
            document_key=key,
            name=f"Local {key}.csv",
            content=(
                b"Department,Recorded decision\n"
                b"Operations,Keep the historical source for reconciliation\n"
            ),
            content_type="text/csv",
        )
        version = self.service.process_document(owner, version.id, job_id)
        if grant:
            self.service.access.grant(
                owner, source, self.reader.user_id, AccessRole.READER
            )
        chunks = self.store.list_chunks(owner.tenant_id, version.id)
        self.assertEqual(len(chunks), 2)
        intent = IndexPublication(
            version_id=version.id,
            tenant_id=owner.tenant_id,
            source_id=source.id,
            document_key=key,
            owner_id=owner.user_id,
            upstream_user_id=native_user_id,
            store_id=STORE_ID,
            kb_name=f"KB {key}",
            external_record_id=f"external-{key}",
            payload_sha256="1" * 64,
            chunk_ids=tuple(chunk.id for chunk in chunks),
        )
        self.store.save_publication(intent)
        for status, fields in (
            (State.CREATING, {}),
            (State.KB_READY, {"kb_id": f"kb-{key}"}),
            (State.PUSHING, {}),
            (State.SUBMITTED, {"record_id": f"record-{key}", "content_rev": "a" * 16}),
            (State.INDEXED, {}),
        ):
            intent = replace(intent, status=status, **fields)
            self.store.save_publication(intent)
            if status == state:
                break
        return version, intent, chunks, source

    async def search(self, respond, *, principal=None, limit=5, **bounds):
        async def native_http(request):
            payload = json.loads(request.content)
            self.calls.append((payload, request.headers["authorization"]))
            self.assertEqual(request.url.path, "/api/v1/retrieve")
            response = respond(payload)
            if isinstance(response, httpx.Response):
                return response
            return httpx.Response(200, json={"chunks": response})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(native_http)
        ) as client:
            retriever = ManagedPipesHubRetriever(
                self.store,
                PipesHubRetriever("https://native.test", client=client),
                lambda tenant, user: self.accounts.get((tenant, user)),
                store_id=STORE_ID,
                **bounds,
            )
            return await retriever.search(
                RetrievalRequest(
                    "historical decisions",
                    limit=limit,
                    filters={"kb": ["attacker-kb"], "recordsExact": ["foreign-record"]},
                ),
                principal or self.reader,
            )

    async def test_allowed_scope_and_parser_citation_use_local_values(self):
        version, intent, chunks, _ = self.publish("public")
        self.publish("aaa-hidden", grant=False)
        result = await self.search(
            lambda _: [native_hit(intent.record_id, 1)], max_documents=1
        )

        self.assertEqual(result.status, "success")
        self.assertEqual(len(self.calls), 1)
        request, authorization = self.calls[0]
        self.assertEqual(request["filters"], {"kb": [intent.kb_id]})
        self.assertEqual(authorization, "Bearer credential-owner")
        (passage,) = result.evidence
        self.assertEqual(
            (passage.id, passage.title, passage.content),
            (
                chunks[1].id,
                version.name,
                chunks[1].text,
            ),
        )
        self.assertEqual(passage.metadata["source_locator"]["row"], 2)
        self.assertEqual(passage.metadata["document_version_id"], version.id)
        self.assertEqual(passage.metadata["raw_object_id"], version.raw_object_id)
        self.assertNotIn("pageNum", passage.metadata)
        self.assertIsNone(passage.source_url)

    async def test_sqlite_catalog_and_ledger_close_the_citation(self):
        database = SQLiteDatabase(":memory:")
        self.addCleanup(database.close)
        self.configure_store(SQLiteDataPlatformStore(database))
        _, intent, chunks, _ = self.publish("sqlite")
        result = await self.search(lambda _: [native_hit(intent.record_id)])
        self.assertEqual(result.status, "success")
        self.assertEqual([passage.id for passage in result.evidence], [chunks[0].id])

    async def test_enterprise_entitlements_scope_retrieval_and_recheck_in_flight(self):
        database = SQLiteDatabase(":memory:")
        self.addCleanup(database.close)
        self.configure_store(SQLiteDataPlatformStore(database))
        _, intent, chunks, source = self.publish("enterprise", grant=False)
        self.publish("personal", grant=False)
        admin = Principal("tenant", "approver")
        service = EnterpriseAccessService(
            EnterpriseAccessStore(database),
            self.store,
            frozenset({(admin.tenant_id, admin.user_id)}),
        )
        with self.assertRaises(PermissionError):
            service.set_source(admin, source.id, listed=True)
        service.set_source(self.owner, source.id, listed=True)
        application = service.submit(self.reader, (source.id,), "Use approved figures")
        denied = await self.search(lambda _: [native_hit(intent.record_id)])
        self.assertEqual((denied.evidence, self.calls), ((), []))
        rejected = service.decide(
            admin, application.id, "rejected", (), "Missing scope"
        )
        self.assertEqual(rejected.granted_source_ids, ())
        self.assertFalse(
            (await self.search(lambda _: [native_hit(intent.record_id)])).evidence
        )
        self.assertFalse(self.calls)

        application = service.submit(
            self.reader, (source.id,), "Quarterly figures only"
        )
        service.decide(admin, application.id, "approved", (), "")
        allowed = await self.search(lambda _: [native_hit(intent.record_id)])
        self.assertEqual([passage.id for passage in allowed.evidence], [chunks[0].id])

        def revoke(_):
            service.revoke_approval(admin, source.id, self.reader.user_id)
            return [native_hit(intent.record_id)]

        revoked = await self.search(revoke)
        self.assertEqual((revoked.status, revoked.evidence), ("partial", ()))
        role = service.save_role(admin, "Research", (source.id,))
        service.assign_role(admin, self.reader.user_id, role.id)
        restored = await self.search(lambda _: [native_hit(intent.record_id)])
        self.assertEqual([passage.id for passage in restored.evidence], [chunks[0].id])
        service.assign_role(admin, self.reader.user_id, None)
        self.assertEqual(
            (await self.search(lambda _: [native_hit(intent.record_id)])).evidence, ()
        )
        self.assertEqual(len(self.calls), 3)

    async def test_revoke_source_in_flight_discards_owner_ranked_evidence(self):
        _, intent, _, source = self.publish("revoked")

        def revoke_during_search(_):
            self.service.access.revoke(self.owner, source, self.reader.user_id)
            return [native_hit(intent.record_id)]

        result = await self.search(revoke_during_search)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual((result.status, result.evidence), ("partial", ()))

    async def test_newer_draft_in_flight_hides_indexed_revision(self):
        version, intent, _, _ = self.publish("rebuilt")

        def rebuild_during_search(_):
            self.service.rebuild_document(self.owner, version.id)
            return [native_hit(intent.record_id)]

        result = await self.search(rebuild_during_search)
        self.assertEqual((result.status, result.evidence), ("partial", ()))
        result = await self.search(lambda _: [native_hit(intent.record_id)])
        self.assertEqual(result.evidence, ())
        self.assertEqual(len(self.calls), 1)

    async def test_newest_tombstone_hides_all_earlier_versions(self):
        version, intent, _, _ = self.publish("deleted")

        def delete_newer_during_search(_):
            latest, _ = self.service.rebuild_document(self.owner, version.id)
            self.service.delete_version(self.owner, latest.id)
            return [native_hit(intent.record_id)]

        result = await self.search(delete_newer_during_search)
        self.assertEqual((result.status, result.evidence), ("partial", ()))
        self.assertEqual(
            self.store.get_publication("tenant", version.id, STORE_ID), intent
        )
        self.assertTrue(self.store.list_chunks("tenant", version.id))

    async def test_index_ledger_deletion_blocks_even_published_local_version(self):
        _, intent, _, _ = self.publish("unindexed")

        def delete_ledger_during_search(_):
            self.store.save_publication(replace(intent, status=State.DELETING))
            return [native_hit(intent.record_id)]

        result = await self.search(delete_ledger_during_search)
        self.assertEqual((result.status, result.evidence), ("partial", ()))

    async def test_account_identity_mismatch_prevents_native_search(self):
        self.publish("binding")
        self.accounts[("tenant", "owner")] = PublicationAccount("replacement", "token")
        result = await self.search(lambda _: [])
        self.assertEqual(self.calls, [])
        self.assertEqual((result.status, result.evidence), ("partial", ()))

    async def test_changed_binding_in_flight_drops_hits_even_if_user_id_unchanged(self):
        _, intent, _, _ = self.publish("rotate")

        def rotate(_):
            self.accounts[("tenant", "owner")] = PublicationAccount(
                intent.upstream_user_id, "rotated-token"
            )
            return [native_hit(intent.record_id)]

        result = await self.search(rotate)
        self.assertEqual((result.status, result.evidence), ("partial", ()))

    async def test_wrong_record_scope_and_malformed_citations_are_rejected(self):
        _, intent, chunks, _ = self.publish("target")
        _, hidden, _, _ = self.publish("hidden", grant=False)
        foreign_owner = Principal("other-tenant", "owner")
        _, foreign, _, _ = self.publish("foreign", owner=foreign_owner)
        bad_citation = native_hit(intent.record_id)
        del bad_citation["citation"]["blockIndex"]
        results = [
            native_hit(hidden.record_id),
            native_hit(foreign.record_id),
            native_hit(intent.record_id, True),
            native_hit(intent.record_id, -1),
            native_hit(intent.record_id, 2),
            bad_citation,
            native_hit(intent.record_id, 1),
        ]
        result = await self.search(lambda _: results, limit=7)
        self.assertEqual(result.status, "partial")
        self.assertEqual([passage.id for passage in result.evidence], [chunks[1].id])
        self.assertEqual(self.calls[0][0]["filters"], {"kb": [intent.kb_id]})

    async def test_citation_requires_exact_persisted_chunk_id_at_ordinal(self):
        version, intent, chunks, _ = self.publish("wrong-chunk")
        self.store.replace_chunks(
            "tenant", version.id, [replace(chunks[0], id="replacement"), chunks[1]]
        )
        result = await self.search(lambda _: [native_hit(intent.record_id)])
        self.assertEqual((result.status, result.evidence), ("partial", ()))

    async def test_null_native_ordinal_recovers_only_one_exact_local_chunk(self):
        version, intent, chunks, _ = self.publish("null-block-index")
        native = native_hit(intent.record_id, None)
        native["text"] = "\n  " + chunks[1].text.replace(" ", "  ") + "\n"
        result = await self.search(lambda _: [native])
        self.assertEqual(result.status, "success")
        self.assertEqual(result.evidence[0].id, chunks[1].id)
        self.assertEqual(result.evidence[0].metadata["source_locator"]["row"], 2)
        self.assertEqual(result.evidence[0].content, chunks[1].text)
        self.store.replace_chunks(
            "tenant", version.id, [replace(chunks[0], text=chunks[1].text), chunks[1]]
        )
        ambiguous = await self.search(lambda _: [native])
        self.assertEqual((ambiguous.status, ambiguous.evidence), ("partial", ()))

    async def test_pending_native_index_and_unauthorized_users_do_not_search(self):
        self.publish("pending", state=State.SUBMITTED)
        for principal in (
            self.reader,
            Principal("tenant", "outsider"),
            Principal("tenant", "worker", is_system=True),
        ):
            result = await self.search(lambda _: [], principal=principal)
            self.assertEqual(result.evidence, ())
        self.assertEqual(self.calls, [])

    async def test_owner_groups_merge_without_accepting_hits_scoped_to_another_call(
        self,
    ):
        _, first, first_chunks, _ = self.publish("aaa")
        _, same_owner, _, _ = self.publish("bbb")
        _, second, second_chunks, _ = self.publish("ccc", owner=self.other_owner)

        def respond(payload):
            if first.kb_id in payload["filters"]["kb"]:
                return [
                    native_hit(second.record_id, 1, 1.0),
                    native_hit(first.record_id),
                ]
            return [native_hit(second.record_id, 0, 0.9)]

        result = await self.search(respond)
        self.assertEqual(result.status, "partial")
        self.assertEqual(
            [item.id for item in result.evidence],
            [second_chunks[0].id, first_chunks[0].id],
        )
        self.assertEqual(
            [(body["filters"], token) for body, token in self.calls],
            [
                ({"kb": [first.kb_id, same_owner.kb_id]}, "Bearer credential-owner"),
                ({"kb": [second.kb_id]}, "Bearer credential-other-owner"),
            ],
        )

    async def test_publication_revoked_before_later_owner_call_is_not_sent(self):
        _, first, first_chunks, _ = self.publish("aaa")
        _, _, _, other_source = self.publish("bbb", owner=self.other_owner)

        def respond(_):
            self.service.access.revoke(
                self.other_owner, other_source, self.reader.user_id
            )
            return [native_hit(first.record_id)]

        result = await self.search(respond)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result.status, "partial")
        self.assertEqual([item.id for item in result.evidence], [first_chunks[0].id])

    async def test_failed_group_preserves_other_evidence_without_upstream_error_details(
        self,
    ):
        _, first, _, _ = self.publish("aaa")
        _, second, chunks, _ = self.publish("bbb", owner=self.other_owner)

        def respond(payload):
            if first.kb_id in payload["filters"]["kb"]:
                return httpx.Response(503, json={"message": "private upstream error"})
            return [native_hit(second.record_id)]

        result = await self.search(respond)
        self.assertEqual(result.status, "partial")
        self.assertEqual([item.id for item in result.evidence], [chunks[0].id])
        self.assertNotIn("private", result.message)

    async def test_catalog_group_and_native_limits_report_partial_truncation(self):
        _, first, chunks, _ = self.publish("aaa")
        self.publish("bbb", owner=self.other_owner)
        self.publish("ccc", owner=self.other_owner)

        result = await self.search(
            lambda _: (
                [native_hit(first.record_id)] * 50 + [native_hit(first.record_id, 1)]
            ),
            limit=100,
            max_documents=2,
            max_calls=1,
        )
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0]["limit"], 50)
        self.assertEqual(result.status, "partial")
        self.assertEqual([item.id for item in result.evidence], [chunks[0].id])

    async def test_revocation_during_later_call_invalidates_earlier_hits(self):
        _, first, _, source = self.publish("aaa")
        _, second, chunks, _ = self.publish("bbb", owner=self.other_owner)

        def respond(payload):
            if first.kb_id in payload["filters"]["kb"]:
                return [native_hit(first.record_id)]
            self.service.access.revoke(self.owner, source, self.reader.user_id)
            return [native_hit(second.record_id)]

        result = await self.search(respond)
        self.assertEqual(result.status, "partial")
        self.assertEqual([item.id for item in result.evidence], [chunks[0].id])
