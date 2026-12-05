"""Knowledge API wire/failure contracts; actual service verification is separate."""

import json
import unittest
from copy import deepcopy

import httpx

from agentic_rag.providers.pipeshub_knowledge import (
    KnowledgeApiError,
    PipesHubKnowledgeClient,
)

TOKEN = "synthetic-private-upstream-token"
KB_ID = "11111111-1111-4111-8111-111111111111"
RECORD_ID = "22222222-2222-4222-8222-222222222222"


def kb_page(*, page=1, limit=20, total=1):
    """Native connector list DTO, including fields omitted from our projection."""
    pages = (total + limit - 1) // limit
    return {
        "knowledgeBases": [
            {
                "id": KB_ID,
                "name": "NEX-intent-one",
                "connectorId": None,
                "createdBy": "graph-user",
                "userRole": "OWNER",
                "status": None,
                "createdAtTimestamp": 1,
                "updatedAtTimestamp": 2,
                "folders": [],
                "foldersTruncated": False,
            }
        ],
        "pagination": {
            "page": page,
            "limit": limit,
            "totalCount": total,
            "totalPages": pages,
            "hasNext": page < pages,
            "hasPrev": page > 1,
        },
        "filters": {"applied": {}, "available": {}},
    }


def node_page(*, root=False):
    """Native direct-browse response; records belong to the app via connectorId."""
    parent = None if root else KB_ID
    return {
        "success": True,
        "error": None,
        "id": parent,
        "currentNode": None
        if root
        else {
            "id": KB_ID,
            "name": "NEX-intent-one",
            "nodeType": "app",
            "subType": None,
        },
        "parentNode": None,
        "items": [
            {
                "id": KB_ID if root else RECORD_ID,
                "name": "NEX-intent-one" if root else "version-one.txt",
                "nodeType": "app" if root else "record",
                "parentId": parent,
                "origin": "COLLECTION",
                "connectorId": KB_ID,
                "recordType": None if root else "FILE",
                "indexingStatus": "NOT_STARTED",
                "mimeType": None if root else "text/plain",
                "hasChildren": root,
                "permission": {"role": "OWNER", "canEdit": True, "canDelete": True},
                "sharingStatus": "personal" if root else None,
                "isInternal": False,
                "isPlaceholder": False,
            }
        ],
        "pagination": {
            "page": 1,
            "limit": 50,
            "totalItems": 1,
            "totalPages": 1,
            "totalCapped": False,
            "hasNext": False,
            "hasPrev": False,
            "currentPageItems": 1,
            "nextCursor": None,
            "prevCursor": None,
        },
        "permissions": {"role": "MEMBER" if root else "OWNER"},
        "filters": {"applied": {"sortBy": "name", "sortOrder": "asc"}},
    }


class BodyStream(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks, self.reads, self.closed = chunks, 0, False

    def __iter__(self):
        for chunk in self.chunks:
            self.reads += 1
            yield chunk

    def close(self):
        self.closed = True


def event(name, value):
    return f"event: {name}\ndata: {json.dumps(value)}\n\n"


class KnowledgeClientTests(unittest.TestCase):
    def test_owner_only_uses_complete_grants_and_the_native_user_id(self):
        owner = {"type": "USER", "role": "OWNER", "userId": "native-user"}
        grants = [owner]
        total = 1

        def handler(request):
            self.assertEqual(
                request.url.path, f"/api/v1/knowledgeBase/{KB_ID}/permissions"
            )
            return httpx.Response(
                200,
                json={
                    "kbId": KB_ID,
                    "permissions": grants,
                    "totalCount": total,
                },
            )

        client = self.client(handler)
        self.assertTrue(client.has_owner_only_permissions(TOKEN, KB_ID, "native-user"))
        self.assertFalse(
            client.has_owner_only_permissions(TOKEN, KB_ID, "another-user")
        )
        grants = [owner, {"type": "TEAM", "role": None, "userId": None}]
        total = 2
        self.assertFalse(client.has_owner_only_permissions(TOKEN, KB_ID, "native-user"))
        total = 1
        with self.assertRaisesRegex(KnowledgeApiError, "invalid_workspace_permissions"):
            client.has_owner_only_permissions(TOKEN, KB_ID, "native-user")

    def client(self, handler, **defaults):
        transport = httpx.Client(transport=httpx.MockTransport(handler), **defaults)
        self.addCleanup(transport.close)
        return PipesHubKnowledgeClient("https://private.invalid", client=transport)

    def test_create_private_kb_and_reader_only_wire_contract(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(201, json={"id": "kb-one"})

        client = self.client(handler)
        self.assertEqual(
            client.create_knowledge_base(TOKEN, "NEX managed document"), "kb-one"
        )
        client.grant_reader(TOKEN, "kb-one", "mongo-user")
        client.revoke_reader(TOKEN, "kb-one", "mongo-user")
        self.assertEqual(
            json.loads(requests[0].content), {"kbName": "NEX managed document"}
        )
        self.assertEqual(
            json.loads(requests[1].content),
            {"userIds": ["mongo-user"], "role": "READER"},
        )
        self.assertEqual(requests[2].method, "DELETE")
        self.assertEqual(json.loads(requests[2].content), {"userIds": ["mongo-user"]})

    def test_injected_defaults_cannot_override_credential_or_add_queries(self):
        def handler(request):
            self.assertEqual(request.headers["authorization"], "Bearer " + TOKEN)
            self.assertEqual(
                str(request.url), "https://private.invalid/api/v1/knowledgeBase/kb-one"
            )
            self.assertNotIn("x-private", request.headers)
            return httpx.Response(200, json={"id": "kb-one"})

        self.client(
            handler,
            params={"credential": TOKEN},
            auth=("u", "p"),
            headers={"x-private": "default"},
        ).get_knowledge_base(TOKEN, "kb-one")

    def test_real_multipart_shape_and_json_legacy_acceptance_is_not_index_ready(self):
        def handler(request):
            self.assertIn("multipart/form-data", request.headers["content-type"])
            content = request.read()
            self.assertIn(b'filename="version-one.txt"', content)
            self.assertIn(b"already cleaned disclosure", content)
            return httpx.Response(
                200, json=[{"recordId": "record-one", "indexingStatus": "NOT_STARTED"}]
            )

        result = self.client(handler).upload_text(
            TOKEN, "kb-one", "version-one.txt", "already cleaned disclosure"
        )
        self.assertEqual(
            (result.record_id, result.knowledge_base_id), ("record-one", "kb-one")
        )

    def test_sse_requires_success_and_exact_done_summary_and_ignores_heartbeats(self):
        stream = (
            ": keepalive\n\n"
            + event("file:succeeded", {"recordId": "record-one"})
            + event("done", {"summary": {"total": 1, "succeeded": 1, "failed": 0}})
        )
        result = self.client(
            lambda _: httpx.Response(
                200,
                content=stream.replace("\n", "\r\n"),
                headers={"content-type": "text/event-stream"},
            )
        ).upload_text(TOKEN, "kb-one", "version-one.txt", "cleaned")
        self.assertEqual(result.record_id, "record-one")

    def test_sse_http_200_without_terminal_success_never_looks_published(self):
        good = event("file:succeeded", {"recordId": "record-one"})
        done = event("done", {"summary": {"total": 1, "succeeded": 1, "failed": 0}})
        for text in (
            "",
            ": keepalive\n\n",
            good,
            done,
            good + event("file:failed", {"message": TOKEN}) + done,
            good + event("error", {"message": TOKEN}),
            good + good + done,
            good + done + done,
            good
            + event("done", {"summary": {"total": 1, "succeeded": True, "failed": 0}}),
            good
            + event("done", {"summary": {"total": 2, "succeeded": 1, "failed": 1}}),
        ):
            with (
                self.subTest(length=len(text)),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.client(
                    lambda _, text=text: httpx.Response(
                        200, content=text, headers={"content-type": "text/event-stream"}
                    )
                ).upload_text(TOKEN, "kb-one", "file.txt", "cleaned")
            self.assertTrue(caught.exception.uncertain)
            self.assertNotIn(TOKEN, str(caught.exception))

    def test_malformed_and_failed_json_receipts_fail_closed(self):
        for payload in (
            [],
            {},
            [{"recordId": "record-one"}, {"recordId": "record-two"}],
            [{"recordId": "record-one", "status": "FAILED"}],
            [{"recordId": "../escape"}],
            [{"recordId": "record-one", "success": False}],
        ):
            with (
                self.subTest(kind=type(payload).__name__),
                self.assertRaises(KnowledgeApiError),
            ):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).upload_text(TOKEN, "kb-one", "file.txt", "cleaned")

    def test_writes_are_never_retried_and_uncertain_response_stays_explicit(self):
        requests = []

        def failed(request):
            requests.append(request)
            raise httpx.ReadTimeout("provider-secret-" + TOKEN)

        client = self.client(failed)
        with self.assertRaises(KnowledgeApiError) as caught:
            client.create_knowledge_base(TOKEN, "NEX managed")
        self.assertEqual(len(requests), 1)
        self.assertTrue(caught.exception.uncertain)
        self.assertNotIn(TOKEN, str(caught.exception))
        with self.assertRaises(KnowledgeApiError) as caught:
            client.get_record(TOKEN, "record-one")
        self.assertFalse(caught.exception.uncertain)

    def test_auth_denial_and_redirects_do_not_read_private_body_or_follow(self):
        for status in (301, 302, 307, 401, 403, 404, 429, 500):
            body = BodyStream([TOKEN.encode()])
            client = self.client(
                lambda _, status=status, body=body: httpx.Response(
                    status,
                    stream=body,
                    headers={"location": "https://elsewhere.invalid"},
                ),
                follow_redirects=True,
            )
            with (
                self.subTest(status=status),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                client.get_record(TOKEN, "record-one")
            self.assertEqual(caught.exception.code, f"http_{status}")
            self.assertEqual(body.reads, 0)
            self.assertTrue(body.closed)

    def test_body_limit_and_invalid_json_duplicate_fields_are_safe(self):
        for body in (b'{"id":"a","id":"b"}', b"not-json", b"x" * (4 * 1024**2 + 1)):
            with (
                self.subTest(size=len(body)),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.client(
                    lambda _, body=body: httpx.Response(
                        201, content=body, headers={"content-type": "application/json"}
                    )
                ).create_knowledge_base(TOKEN, "NEX managed")
            self.assertTrue(caught.exception.uncertain)

    def test_delete_absence_idempotence_and_permission_errors_are_distinct(self):
        client = self.client(lambda _: httpx.Response(404))
        self.assertIsNone(client.delete_record(TOKEN, "record-one"))
        self.assertIsNone(client.delete_knowledge_base(TOKEN, "kb-one"))
        with self.assertRaises(KnowledgeApiError):
            client.revoke_reader(TOKEN, "kb-one", "user-one")

    def test_untrusted_paths_files_and_tokens_reject_before_network(self):
        client = self.client(lambda _: self.fail("Invalid input must not reach HTTP"))
        for value in ("../escape", "a?token=x", "a/b", "", "a\n"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                client.get_record(TOKEN, value)
        for name in ("../../file.txt", "file.pdf", "a\r\n.txt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                client.upload_text(TOKEN, "kb-one", name, "cleaned")
        for token in ("", "with space", "\nheader", None):
            with self.subTest(kind=type(token).__name__), self.assertRaises(ValueError):
                client.get_record(token, "record-one")

    def test_injected_pool_remains_caller_owned(self):
        pool = httpx.Client(
            transport=httpx.MockTransport(lambda _: httpx.Response(200))
        )
        try:
            PipesHubKnowledgeClient("https://private.invalid", client=pool).close()
            self.assertFalse(pool.is_closed)
        finally:
            pool.close()

    def test_receipts_and_inspection_are_bound_to_requested_resource_identity(self):
        client = self.client(lambda _: httpx.Response(200, json={"id": "different-kb"}))
        with self.assertRaises(KnowledgeApiError):
            client.get_knowledge_base(TOKEN, "kb-one")
        client = self.client(
            lambda _: httpx.Response(200, json={"record": {"id": "different-record"}})
        )
        with self.assertRaises(KnowledgeApiError):
            client.get_record(TOKEN, "record-one")
        client = self.client(
            lambda _: httpx.Response(
                200, json=[{"recordId": "record-one", "kbId": "other-kb"}]
            )
        )
        with self.assertRaises(KnowledgeApiError) as caught:
            client.upload_text(TOKEN, "kb-one", "file.txt", "cleaned disclosure")
        self.assertTrue(caught.exception.uncertain)

    def test_url_credentials_fragments_ports_and_nonorigin_paths_are_rejected(self):
        for url in (
            None,
            "",
            "ftp://host",
            "https://user:secret@host",
            "https://host/path",
            "https://host?",
            "https://host#",
            "https://host:0",
            "https://host:999999",
            "https://host\n",
            "https://host\\escape",
        ):
            with (
                self.subTest(kind=type(url).__name__),
                self.assertRaises(ValueError) as error,
            ):
                PipesHubKnowledgeClient(url)
            self.assertNotIn("secret", str(error.exception))

    def test_kb_page_native_wire_and_typed_projection(self):
        requests = []

        def handler(request):
            requests.append(request)
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/api/v1/knowledgeBase")
            self.assertEqual(
                dict(request.url.params),
                {
                    "page": "2",
                    "limit": "1",
                    "search": "NEX-intent-one",
                    "permissions": "OWNER",
                    "sortBy": "name",
                    "sortOrder": "asc",
                },
            )
            self.assertEqual(request.headers["authorization"], "Bearer " + TOKEN)
            self.assertEqual(request.extensions["timeout"]["read"], 30)
            return httpx.Response(200, json=kb_page(page=2, limit=1, total=3))

        result = self.client(
            handler, params={"secret": TOKEN}
        ).list_knowledge_bases_page(
            TOKEN,
            page=2,
            limit=1,
            search="NEX-intent-one",
            owner_only=True,
        )
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            (result.page, result.total_count, result.total_pages), (2, 3, 3)
        )
        self.assertTrue(result.has_next)
        self.assertTrue(result.has_prev)
        self.assertEqual(result.items[0].knowledge_base_id, KB_ID)
        self.assertEqual(result.items[0].created_by, "graph-user")
        self.assertEqual(result.items[0].user_role, "OWNER")
        self.assertIsNone(result.items[0].connector_id)
        self.assertFalse(hasattr(result.items[0], "sharing_status"))

    def test_kb_short_and_empty_pages_keep_continuation(self):
        for count in (0, 1):
            payload = kb_page(limit=100, total=101)
            payload["knowledgeBases"] = payload["knowledgeBases"][:count]
            client = self.client(
                lambda _, payload=payload: httpx.Response(200, json=payload)
            )
            result = client.list_knowledge_bases_page(TOKEN, limit=100)
            self.assertTrue(result.has_next)
            self.assertEqual(result.total_count, 101)
            self.assertEqual(len(result.items), count)

    def test_kb_empty_and_past_last_pages_are_native_not_synthetic(self):
        for page, total in ((1, 0), (5, 1)):
            payload = kb_page(page=page, total=total)
            payload["knowledgeBases"] = []
            result = self.client(
                lambda _, payload=payload: httpx.Response(200, json=payload)
            ).list_knowledge_bases_page(
                TOKEN,
                page=page,
            )
            self.assertEqual(result.items, ())
            self.assertFalse(result.has_next)
            self.assertEqual(result.has_prev, page > 1)

    def test_kb_invalid_envelopes_and_pagination_fail_closed(self):
        bad = [None, [], {"records": []}]
        changes = [
            ("page", 2),
            ("page", True),
            ("limit", 100),
            ("totalCount", -1),
            ("totalPages", 2),
            ("hasNext", True),
            ("hasPrev", True),
            ("hasNext", 0),
            ("totalCount", "1"),
        ]
        for key, value in changes:
            payload = kb_page()
            payload["pagination"][key] = value
            bad.append(payload)
        for key in ("pagination", "knowledgeBases"):
            payload = kb_page()
            del payload[key]
            bad.append(payload)
        payload = kb_page()
        payload["success"] = False
        bad.append(payload)
        payload = kb_page()
        payload["knowledgeBases"] *= 2
        bad.append(payload)
        payload = kb_page(limit=1)
        other = deepcopy(payload["knowledgeBases"][0])
        other["id"] = RECORD_ID
        payload["knowledgeBases"].append(other)
        bad.append(payload)
        for payload in bad:
            with (
                self.subTest(payload=payload),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_knowledge_bases_page(TOKEN)
            self.assertFalse(caught.exception.uncertain)
            self.assertNotIn(TOKEN, str(caught.exception))

    def test_kb_invalid_item_and_owner_filter_mismatch_are_not_matches(self):
        for key, value in (
            ("id", "../unsafe"),
            ("name", ""),
            ("createdBy", None),
            ("userRole", "admin"),
            ("connectorId", {}),
            ("status", 1),
        ):
            payload = kb_page()
            payload["knowledgeBases"][0][key] = value
            with self.subTest(key=key), self.assertRaises(KnowledgeApiError):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_knowledge_bases_page(TOKEN)
        payload = kb_page()
        payload["knowledgeBases"][0]["userRole"] = "READER"
        client = self.client(
            lambda _, payload=payload: httpx.Response(200, json=payload)
        )
        self.assertEqual(
            client.list_knowledge_bases_page(TOKEN).items[0].user_role, "READER"
        )
        with self.assertRaises(KnowledgeApiError):
            client.list_knowledge_bases_page(TOKEN, owner_only=True)

    def test_kb_invalid_inputs_never_reach_network(self):
        client = self.client(lambda _: self.fail("Invalid page reached HTTP"))
        for kwargs in (
            {"page": True},
            {"page": 0},
            {"page": 90_071_992_547_410},
            {"limit": 0},
            {"limit": 101},
            {"limit": 2.5},
            {"owner_only": 1},
            {"search": ""},
            {"search": " "},
            {"search": "a&permissions=OWNER"},
            {"search": "<script>"},
            {"search": "name\n"},
            {"search": "x" * 201},
            {"search": ["name"]},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                client.list_knowledge_bases_page(TOKEN, **kwargs)

    def test_child_page_uses_hub_route_and_provenance_projection(self):
        requests = []

        def handler(request):
            requests.append(request)
            self.assertEqual(request.method, "GET")
            self.assertEqual(
                request.url.path,
                f"/api/v1/knowledgeBase/knowledge-hub/nodes/app/{KB_ID}",
            )
            self.assertEqual(
                dict(request.url.params),
                {
                    "page": "1",
                    "limit": "50",
                    "sortBy": "name",
                    "sortOrder": "asc",
                    "flattened": "false",
                    "include": "permissions",
                },
            )
            return httpx.Response(200, json=node_page())

        result = self.client(handler).list_child_nodes_page(TOKEN, "app", KB_ID)
        self.assertEqual(len(requests), 1)
        self.assertEqual((result.parent_id, result.parent_type), (KB_ID, "app"))
        self.assertEqual(result.user_role, "OWNER")
        record = result.items[0]
        self.assertEqual((record.node_id, record.name), (RECORD_ID, "version-one.txt"))
        self.assertEqual(record.connector_id, KB_ID)
        self.assertEqual(record.parent_id, KB_ID)
        self.assertEqual(record.origin, "COLLECTION")
        self.assertEqual(record.record_type, "FILE")
        self.assertEqual(record.indexing_status, "NOT_STARTED")
        self.assertFalse(record.is_placeholder)
        self.assertIsNone(record.sharing_status)

    def test_root_page_preserves_personal_owner_and_nullable_security(self):
        def handler(request):
            self.assertEqual(
                request.url.path, "/api/v1/knowledgeBase/knowledge-hub/nodes"
            )
            return httpx.Response(200, json=node_page(root=True))

        result = self.client(handler).list_root_nodes_page(TOKEN)
        self.assertIsNone(result.parent_id)
        self.assertEqual(result.user_role, "MEMBER")
        self.assertEqual(result.items[0].sharing_status, "personal")
        self.assertEqual(result.items[0].user_role, "OWNER")
        payload = node_page(root=True)
        payload["items"][0]["sharingStatus"] = None
        payload["items"][0]["permission"] = None
        payload["permissions"] = None
        result = self.client(
            lambda _, payload=payload: httpx.Response(200, json=payload)
        ).list_root_nodes_page(TOKEN)
        self.assertIsNone(result.items[0].sharing_status)
        self.assertIsNone(result.items[0].user_role)
        self.assertIsNone(result.user_role)

    def test_root_page_preserves_connector_team_and_legacy_private_labels(self):
        payload = node_page(root=True)
        item = payload["items"][0]
        item.update(origin="CONNECTOR", sharingStatus="team")
        client = self.client(lambda _: httpx.Response(200, json=payload))
        self.assertEqual(
            client.list_root_nodes_page(TOKEN).items[0].sharing_status, "team"
        )
        item.update(origin="COLLECTION", sharingStatus="private")
        self.assertEqual(
            client.list_root_nodes_page(TOKEN).items[0].sharing_status, "private"
        )

    def test_root_organization_role_cannot_replace_node_permission(self):
        payload = node_page(root=True)
        payload["permissions"]["role"] = "ADMIN"
        payload["items"][0]["permission"]["role"] = "READER"
        client = self.client(lambda _: httpx.Response(200, json=payload))
        result = client.list_root_nodes_page(TOKEN)
        self.assertEqual(result.user_role, "ADMIN")
        self.assertEqual(result.items[0].user_role, "READER")
        payload["permissions"]["role"] = "OWNER"
        with self.assertRaises(KnowledgeApiError):
            client.list_root_nodes_page(TOKEN)
        payload["permissions"]["role"] = "MEMBER"
        payload["items"][0]["permission"]["role"] = "ADMIN"
        with self.assertRaises(KnowledgeApiError):
            client.list_root_nodes_page(TOKEN)

    def test_cursor_page_preserves_opaque_continuations_and_capped_totals(self):
        payload = node_page()
        payload["pagination"].update(
            page=None,
            totalPages=None,
            totalItems=0,
            totalCapped=True,
            hasNext=True,
            hasPrev=True,
            nextCursor="next.signed",
            prevCursor="prev.signed",
        )

        def handler(request):
            self.assertEqual(
                dict(request.url.params),
                {
                    "limit": "50",
                    "include": "permissions",
                    "cursor": "current.signed=",
                },
            )
            return httpx.Response(200, json=payload)

        result = self.client(handler).list_child_nodes_page(
            TOKEN, "app", KB_ID, cursor="current.signed="
        )
        self.assertTrue(result.has_next)
        self.assertTrue(result.total_capped)
        self.assertEqual(result.total_items, 0)
        self.assertIsNone(result.page)
        self.assertEqual(result.next_cursor, "next.signed")
        self.assertEqual(result.prev_cursor, "prev.signed")

    def test_empty_scan_pages_and_unsigned_continuation_are_not_terminal(self):
        for count in (0, 1):
            payload = node_page()
            payload["items"] = payload["items"][:count]
            payload["pagination"].update(
                hasNext=True, nextCursor=None, totalCapped=True
            )
            result = self.client(
                lambda _, payload=payload: httpx.Response(200, json=payload)
            ).list_child_nodes_page(TOKEN, "app", KB_ID)
            self.assertTrue(result.has_next)
            self.assertIsNone(result.next_cursor)
            self.assertEqual(len(result.items), count)

    def test_hub_native_nullable_readiness_and_removed_rows_are_supported(self):
        payload = node_page()
        payload.update(preparing=None, notReady=None)
        payload["items"] = []
        payload["pagination"].update(hasNext=True, nextCursor="next.signed")
        result = self.client(
            lambda _: httpx.Response(200, json=payload)
        ).list_child_nodes_page(TOKEN, "app", KB_ID)
        self.assertTrue(result.has_next)
        self.assertEqual(result.items, ())

    def test_hub_collection_id_mismatch_is_rejected_not_relabelled(self):
        payload = node_page()
        payload["items"][0]["connectorId"] = RECORD_ID
        with self.assertRaises(KnowledgeApiError):
            self.client(
                lambda _: httpx.Response(200, json=payload)
            ).list_child_nodes_page(TOKEN, "app", KB_ID)
        payload["items"][0]["connectorId"] = None
        result = self.client(
            lambda _: httpx.Response(200, json=payload)
        ).list_child_nodes_page(TOKEN, "app", KB_ID)
        self.assertIsNone(result.items[0].connector_id)

    def test_folder_alias_and_nonfile_nodes_are_preserved_for_traversal(self):
        payload = node_page()
        payload["currentNode"]["nodeType"] = "record"
        payload["items"][0].update(
            nodeType="folder",
            recordType="FILE",
            hasChildren=True,
            mimeType="application/vnd.folder",
            isInternal=True,
            isPlaceholder=True,
        )
        result = self.client(
            lambda _: httpx.Response(200, json=payload)
        ).list_child_nodes_page(TOKEN, "folder", KB_ID)
        self.assertEqual(result.items[0].node_type, "folder")
        self.assertTrue(result.items[0].has_children)
        self.assertTrue(result.items[0].is_internal)
        self.assertTrue(result.items[0].is_placeholder)

    def test_hub_parent_resource_and_current_node_mismatches_fail_closed(self):
        cases = []
        for key, value in (("id", RECORD_ID), ("currentNode", None)):
            payload = node_page()
            payload[key] = value
            cases.append(payload)
        for key, value in (("id", RECORD_ID), ("nodeType", "recordGroup")):
            payload = node_page()
            payload["currentNode"][key] = value
            cases.append(payload)
        payload = node_page()
        payload["items"][0]["parentId"] = RECORD_ID
        cases.append(payload)
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(KnowledgeApiError):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_child_nodes_page(TOKEN, "app", KB_ID)
        with self.assertRaises(KnowledgeApiError):
            self.client(
                lambda _: httpx.Response(200, json=node_page())
            ).list_root_nodes_page(TOKEN)

    def test_hub_bad_envelopes_not_ready_and_missing_pagination_never_look_empty(self):
        cases = [None, [], {}, {"records": []}]
        for key, value in (
            ("success", False),
            ("success", 1),
            ("error", TOKEN),
            ("items", {}),
            ("pagination", None),
            ("notReady", "source"),
            ("preparing", "false"),
        ):
            payload = node_page()
            payload[key] = value
            cases.append(payload)
        for payload in cases:
            with (
                self.subTest(payload=payload),
                self.assertRaises(KnowledgeApiError) as caught,
            ):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_child_nodes_page(TOKEN, "app", KB_ID)
            self.assertFalse(caught.exception.uncertain)
            self.assertNotIn(TOKEN, str(caught.exception))
        for key, value in (("preparing", True), ("notReady", [KB_ID])):
            payload = node_page()
            payload[key] = value
            with self.subTest(key=key), self.assertRaises(KnowledgeApiError) as caught:
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_child_nodes_page(TOKEN, "app", KB_ID)
            self.assertEqual(caught.exception.code, "listing_not_ready")

    def test_hub_page_inconsistencies_and_repeated_cursors_are_rejected(self):
        for key, value in (
            ("limit", 200),
            ("page", 2),
            ("totalItems", -1),
            ("totalCapped", 1),
            ("hasNext", "true"),
            ("nextCursor", "orphan.cursor"),
            ("prevCursor", "orphan.cursor"),
            ("currentPageItems", 0),
            ("nextCursor", "bad&query=x"),
            ("totalPages", False),
        ):
            payload = node_page()
            payload["pagination"][key] = value
            with self.subTest(key=key), self.assertRaises(KnowledgeApiError):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_child_nodes_page(TOKEN, "app", KB_ID)
        for key in ("nextCursor", "prevCursor"):
            payload = node_page()
            payload["pagination"].update(
                page=None, totalPages=None, hasNext=True, hasPrev=True
            )
            payload["pagination"][key] = "same.cursor"
            with self.subTest(key=key), self.assertRaises(KnowledgeApiError):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_child_nodes_page(TOKEN, "app", KB_ID, cursor="same.cursor")
        with self.assertRaises(KnowledgeApiError):
            self.client(
                lambda _: httpx.Response(200, json=node_page())
            ).list_child_nodes_page(TOKEN, "app", KB_ID, cursor="current.cursor")

    def test_hub_bad_items_duplicates_and_oversize_rows_are_rejected(self):
        for key, value in (
            ("id", None),
            ("name", "name\n"),
            ("nodeType", "unknown"),
            ("origin", "UPLOAD"),
            ("connectorId", "a/b"),
            ("hasChildren", 1),
            ("isPlaceholder", "false"),
            ("sharingStatus", "PRIVATE"),
            ("permission", {"role": "OWNER"}),
        ):
            payload = node_page()
            payload["items"][0][key] = value
            with self.subTest(key=key), self.assertRaises(KnowledgeApiError):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_child_nodes_page(TOKEN, "app", KB_ID)
        for count in (2, 51):
            payload = node_page()
            payload["items"] *= count
            with self.subTest(count=count), self.assertRaises(KnowledgeApiError):
                self.client(
                    lambda _, payload=payload: httpx.Response(200, json=payload)
                ).list_child_nodes_page(TOKEN, "app", KB_ID)

    def test_hub_invalid_parameters_reject_before_network(self):
        client = self.client(lambda _: self.fail("Invalid input reached HTTP"))
        for kind, identity in (
            ("kb", KB_ID),
            ("app", "a/b"),
            ("app", "kb-one"),
            ("app", KB_ID.upper().replace("1", "A", 1)),
            ("app", None),
        ):
            with (
                self.subTest(kind=kind, identity=identity),
                self.assertRaises(ValueError),
            ):
                client.list_child_nodes_page(TOKEN, kind, identity)
        for kwargs in (
            {"page": 51},
            {"page": 0},
            {"page": True},
            {"limit": 201},
            {"limit": True},
            {"cursor": ""},
            {"cursor": "a&token=x"},
            {"cursor": "x\n"},
            {"cursor": "x" * 16385},
            {"cursor": 1},
            {"cursor": "valid.cursor", "page": 2},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                client.list_child_nodes_page(TOKEN, "app", KB_ID, **kwargs)
            with self.subTest(root_kwargs=kwargs), self.assertRaises(ValueError):
                client.list_root_nodes_page(TOKEN, **kwargs)

    def test_listing_transport_timeout_is_single_read_and_safe(self):
        calls = []

        def handler(request):
            calls.append(request)
            raise httpx.ReadTimeout(TOKEN, request=request)

        client = self.client(handler)
        for operation in (
            lambda: client.list_knowledge_bases_page(TOKEN),
            lambda: client.list_root_nodes_page(TOKEN),
            lambda: client.list_child_nodes_page(TOKEN, "app", KB_ID),
        ):
            with self.assertRaises(KnowledgeApiError) as caught:
                operation()
            self.assertNotIn(TOKEN, str(caught.exception))
            self.assertFalse(caught.exception.uncertain)
        self.assertEqual(len(calls), 3)

    def test_listing_retains_response_limit_and_closes_body(self):
        for root in (True, False):
            stream = BodyStream([b"x" * (4 * 1024**2 + 1)])
            client = self.client(
                lambda _, stream=stream: httpx.Response(
                    200, stream=stream, headers={"content-type": "application/json"}
                )
            )
            with self.assertRaises(KnowledgeApiError) as caught:
                if root:
                    client.list_root_nodes_page(TOKEN)
                else:
                    client.list_knowledge_bases_page(TOKEN)
            self.assertEqual(caught.exception.code, "response_limit")
            self.assertFalse(caught.exception.uncertain)
            self.assertTrue(stream.closed)
