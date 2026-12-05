"""Verify real blocks pushes and KB listing contracts on an owned test instance.

stdin JSON: base_url, connector_url, owner_token, admin_token. Credentials stay
in memory; stdout contains checks and safe error codes/types only. Creates one
random private KB, deletes only that KB, and restores the effective platform
settings in finally. Only ENABLE_KB_PUSH and ENABLE_SOFT_DELETE are temporarily
enabled. Run this on an isolated acceptance instance.
No indexing/query workers, Docker actions, implicit write retries or user
creation occur here. Run with the repository's src directory on PYTHONPATH.
"""

import asyncio
import copy
import hashlib
import json
import re
import sys
import time
from uuid import UUID, uuid4, uuid5

import httpx

from agentic_rag.providers.pipeshub_knowledge import PipesHubKnowledgeClient

SETTINGS = "/api/v1/configurationManager/platform/settings"
MAX_RESPONSE = 4 * 1024**2


class VerificationError(Exception):
    """Carry only a fixed local code or a validated upstream error enum."""

    def __init__(self, code):
        super().__init__("Blocks acceptance failed")
        self.code = code


def require(condition, code="assertion_failed"):
    """Reject without including private identifiers, text or response bodies."""
    if not condition:
        raise VerificationError(code)


class BoundedHTTP:
    """Bound complete responses with a separate budget for cold push startup.

    The batch deadline also bounds each request. Cleanup receives a separate
    60-second budget. Redirects, proxy environment and compressed bodies are
    disabled. No transport retries are made, including uncertain mutations.
    """

    def __init__(self):
        self.deadline = time.monotonic() + 240

    def request(self, method, origin, path, token=None, **kwargs):
        return asyncio.run(self._request(method, origin, path, token, **kwargs))

    async def _request(self, method, origin, path, token, **kwargs):
        is_push = (
            method == "POST"
            and path.startswith("/api/v1/kb/")
            and path.endswith("/records")
        )
        budget = min(75 if is_push else 25, self.deadline - time.monotonic())
        require(budget > 0, "batch_deadline")
        headers = {"Accept-Encoding": "identity", **kwargs.pop("headers", {})}
        if token:
            headers["Authorization"] = "Bearer " + token
        async with asyncio.timeout(budget):
            async with (
                httpx.AsyncClient(
                    timeout=httpx.Timeout(
                        min(10, budget), read=budget if is_push else min(10, budget)
                    ),
                    trust_env=False,
                    follow_redirects=False,
                ) as client,
                client.stream(
                    method, origin.rstrip("/") + path, headers=headers, **kwargs
                ) as response,
            ):
                require(
                    response.headers.get("content-encoding", "identity") == "identity",
                    "response_encoding",
                )
                raw = bytearray()
                async for chunk in response.aiter_bytes(8192):
                    require(len(raw) + len(chunk) <= MAX_RESPONSE, "response_limit")
                    raw.extend(chunk)
                payload = json.loads(raw) if raw else None
                return response.status_code, payload, dict(response.headers)

    def accepted(self, method, origin, path, token=None, **kwargs):
        status, payload, _ = self.request(method, origin, path, token, **kwargs)
        require(200 <= status < 300, f"http_{status}")
        return payload


class AcceptanceKnowledgeClient(PipesHubKnowledgeClient):
    """Use the public knowledge parsers with the verifier's total-deadline HTTP.

    This adapter changes transport only, preserving the actual list/create/read
    validation from the production knowledge client. It never reads file bodies.
    """

    def __init__(self, origin, http):
        super().__init__(origin)
        self.http = http

    def _request(self, method, path, token, *, absent_ok=False, **kwargs):
        status, payload, _ = self.http.request(
            method, self._origin, "/api/v1" + path, token, **kwargs
        )
        if absent_ok and status == 404:
            return None
        require(200 <= status < 300, f"http_{status}")
        return payload


def verify_listings(client, owner, kb_id, name, created_by, checks):
    """Follow native numbered KB pages and root cursors; never infer from size."""
    found_kb = []
    page_number = 1
    for _ in range(100):
        page = client.list_knowledge_bases_page(
            owner, page=page_number, limit=2, search=name, owner_only=True
        )
        found_kb.extend(item for item in page.items if item.knowledge_base_id == kb_id)
        if not page.has_next:
            break
        page_number += 1
    else:
        raise VerificationError("kb_page_limit")
    require(
        len(found_kb) == 1
        and found_kb[0].name == name
        and found_kb[0].user_role == "OWNER",
        "kb_listing_contract",
    )
    checks["list_knowledge_bases_page_contract"] = True
    require(
        isinstance(created_by, str)
        and bool(created_by)
        and found_kb[0].created_by == created_by,
        "created_by_detail_listing_mismatch",
    )
    checks["created_by_detail_matches_listing"] = True

    found_root, seen, cursor, page_number = [], set(), None, 1
    for _ in range(100):
        page = client.list_root_nodes_page(
            owner, page=page_number, limit=1, cursor=cursor
        )
        found_root.extend(item for item in page.items if item.node_id == kb_id)
        if not page.has_next:
            break
        if page.next_cursor is not None:
            require(page.next_cursor not in seen, "repeated_root_cursor")
            seen.add(page.next_cursor)
            cursor, page_number = page.next_cursor, 1
        else:
            require(cursor is None, "missing_root_cursor")
            page_number += 1
    else:
        raise VerificationError("root_page_limit")
    require(len(found_root) == 1, "new_kb_missing_from_root")
    node = found_root[0]
    require(
        node.node_type == "app"
        and node.origin == "COLLECTION"
        and node.user_role == "OWNER"
        and node.sharing_status == "personal",
        "root_enum_contract",
    )
    checks["list_root_nodes_page_enum_contract"] = True
    checks["listing_continuations_exhausted"] = True


def assert_conflict(http, origin, path, token, payload, expected):
    """Require native 409 and its reason, ignoring all diagnostic message text."""
    status, result, _ = http.request("POST", origin, path, token, json=payload)
    require(status == 409, f"expected_409_got_{status}")
    reason = result.get("error", {}).get("reason") if isinstance(result, dict) else None
    require(reason == expected, "conflict_reason_mismatch")


def record_shape(detail):
    """Report only types for the fixed fields used by publication orchestration."""
    record = detail["record"]
    return {
        "record_detail_fields": {
            field: type(detail[field]).__name__ if field in detail else "missing"
            for field in (
                "record",
                "knowledgeBase",
                "folder",
                "metadata",
                "permissions",
                "stageStates",
            )
        },
        "record_fields": {
            field: type(record[field]).__name__ if field in record else "missing"
            for field in (
                "id",
                "orgId",
                "connectorId",
                "externalRecordGroupId",
                "externalRecordId",
                "externalRevisionId",
                "contentRev",
                "version",
                "mimeType",
                "isDeleted",
                "pushOrigin",
                "indexingStatus",
            )
        },
    }


def verify(config, checks, observations=None):
    """Perform one isolated live batch; all changes have scoped finally cleanup."""
    require(
        isinstance(config, dict)
        and set(config) == {"base_url", "connector_url", "owner_token", "admin_token"},
        "invalid_config",
    )
    require(
        all(isinstance(value, str) and value for value in config.values()),
        "invalid_config",
    )
    http = BoundedHTTP()
    api, connector = config["base_url"], config["connector_url"]
    owner, admin = config["owner_token"], config["admin_token"]
    client = AcceptanceKnowledgeClient(api, http)
    kb_id, original, settings_attempted = None, None, False
    try:
        original = http.accepted("GET", api, SETTINGS, admin)
        require(isinstance(original.get("featureFlags"), dict), "settings_contract")
        checks["real_admin_settings_read"] = True
        name = "NEX blocks acceptance " + uuid4().hex
        kb_id = client.create_knowledge_base(owner, name)
        kb_detail = client.get_knowledge_base(owner, kb_id)
        require(kb_detail["userRole"] == "OWNER", "owner_role")
        permissions = http.accepted(
            "GET", api, f"/api/v1/knowledgeBase/{kb_id}/permissions", owner
        )
        grants = permissions.get("permissions")
        require(
            permissions.get("kbId") == kb_id
            and permissions.get("totalCount") == 1
            and isinstance(grants, list)
            and len(grants) == 1
            and grants[0].get("type") == "USER"
            and grants[0].get("role") == "OWNER",
            "new_kb_owner_only_grants",
        )
        require(
            client.has_owner_only_permissions(owner, kb_id, kb_detail["createdBy"]),
            "private_grant_matches_native_creator",
        )
        checks["private_grant_matches_native_creator"] = True
        checks["private_random_kb_created"] = True
        verify_listings(client, owner, kb_id, name, kb_detail.get("createdBy"), checks)
        enabled = copy.deepcopy(original)
        enabled["featureFlags"]["ENABLE_KB_PUSH"] = True
        enabled["featureFlags"]["ENABLE_SOFT_DELETE"] = True
        settings_attempted = True
        http.accepted("POST", api, SETTINGS, admin, json=enabled)
        require(
            http.accepted("GET", api, SETTINGS, admin) == enabled,
            "settings_enable_mismatch",
        )
        checks["only_test_flags_enabled"] = True

        external_id = "nex-blocks-" + uuid4().hex
        blocks = [
            {
                "index": index,
                "type": "text",
                "format": "txt",
                "data": text,
                "citation_metadata": {"page_number": page},
            }
            for index, (text, page) in enumerate(
                [
                    ("Synthetic disclosure revenue 1234.50 CNY.", 5),
                    ("Synthetic second page operating cash flow 456.70 CNY.", 7),
                ]
            )
        ]
        payload = {
            "recordName": "NEX blocks synthetic record",
            "mimeType": "application/blocks",
            "externalRecordId": external_id,
            "version": 1,
            "blocksFormat": 1,
            "blocks": {"blocks": blocks},
        }
        path = f"/api/v1/kb/{kb_id}/records"
        status, _, _ = http.request("POST", connector, path, json=payload)
        require(status in {401, 403}, "unauthenticated_push_not_denied")
        checks["unauthenticated_push_denied"] = True
        status, first, _ = http.request("POST", connector, path, owner, json=payload)
        require(status == 201, f"first_push_http_{status}")
        expected_rev = hashlib.sha256(
            json.dumps(
                {"blocks": blocks, "push_format": 1},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()[:16]
        require(
            first["status"] == "created"
            and first["version"] == 1
            and first["externalRecordId"] == external_id
            and first["kbId"] == kb_id
            and first["contentRev"] == expected_rev
            and first["contentChanged"] is True,
            "first_receipt_contract",
        )
        record_id = first["recordId"]
        require(str(UUID(record_id)) == record_id, "native_record_id")
        checks["version1_textblocks_pages_accepted"] = True
        same = http.accepted("POST", connector, path, owner, json=payload)
        require(
            same["status"] == "unchanged"
            and same["recordId"] == record_id
            and same["contentRev"] == first["contentRev"]
            and same["version"] == 1
            and same["contentChanged"] is False
            and same["event"] is None,
            "repeat_receipt_contract",
        )
        checks["same_payload_identity_revision_unchanged"] = True
        changed = copy.deepcopy(payload)
        changed["blocks"]["blocks"][0]["data"] += " Changed."
        assert_conflict(http, connector, path, owner, changed, "VERSION_CONFLICT")
        checks["same_version_different_payload_409"] = True
        version2 = {**payload, "version": 2}
        updated = http.accepted("POST", connector, path, owner, json=version2)
        require(
            updated["recordId"] == record_id
            and updated["version"] == 2
            and updated["status"] == "updated"
            and updated["contentRev"] == expected_rev
            and updated["contentChanged"] is False,
            "version2_receipt_contract",
        )
        checks["version2_same_content_metadata_update"] = True
        assert_conflict(http, connector, path, owner, payload, "STALE_VERSION")
        checks["older_version_409"] = True
        detail = client.get_record(owner, record_id)
        if observations is not None:
            observations.update(record_shape(detail))
        record = detail["record"]
        child = client.list_child_nodes_page(owner, "app", kb_id)
        require(
            not child.has_next
            and len(child.items) == 1
            and child.items[0].node_id == record_id
            and child.items[0].connector_id == kb_id
            and child.items[0].mime_type == "application/blocks",
            "blocks_child_listing_contract",
        )
        checks["list_child_nodes_page_contract"] = True
        require(
            record["id"] == record_id
            and record["connectorId"] == kb_id
            and record["version"] == 2
            and record["mimeType"] == "application/blocks"
            and record.get("isDeleted", False) is False,
            "record_identity_state",
        )
        require(
            isinstance(record.get("externalRecordId"), str)
            and record["externalRecordId"] != external_id
            and re.fullmatch(
                r"pb1:[0-9a-f]{64}:[0-9a-f]{16}", record["externalRevisionId"]
            )
            and record["externalRevisionId"].endswith(":" + expected_rev),
            "record_storage_identity",
        )
        expected_id = str(
            uuid5(
                UUID("5f3c1a52-8e0e-5b64-9d0a-1c5b7f2f6a10"),
                f"{record['orgId']}\x1f{kb_id}\x1f{external_id}",
            )
        )
        require(expected_id == record_id, "stable_external_id_mapping")
        require(
            record["indexingStatus"]
            in {
                "NOT_STARTED",
                "QUEUED",
                "IN_PROGRESS",
                "PAUSED",
                "FAILED",
                "COMPLETED",
            },
            "indexing_status_enum",
        )
        checks["native_record_external_id_revision_state"] = True
        checks["pages_in_native_content_revision"] = True
        if observations is not None:
            observations["indexing_status"] = record["indexingStatus"]
        client.delete_record(owner, record_id)
        checks["native_tombstone_delete_accepted"] = True
        assert_conflict(
            http, connector, path, owner, {**payload, "version": 3}, "RECORD_IN_TRASH"
        )
        checks["tombstone_409_no_resurrection"] = True
    finally:
        http.deadline = time.monotonic() + 60
        try:
            if kb_id is not None:
                checks["only_new_kb_deleted"] = False
                client.delete_knowledge_base(owner, kb_id)
                status, _, _ = http.request(
                    "GET", api, f"/api/v1/knowledgeBase/{kb_id}", owner
                )
                require(status == 404, "deleted_kb_still_readable")
                checks["only_new_kb_deleted"] = True
        finally:
            try:
                if settings_attempted:
                    checks["original_flags_settings_restored"] = False
                    http.accepted("POST", api, SETTINGS, admin, json=original)
                    require(
                        http.accepted("GET", api, SETTINGS, admin) == original,
                        "settings_restore_mismatch",
                    )
                    checks["original_flags_settings_restored"] = True
            finally:
                client.close()


def main():
    """Read a bounded stdin credential object and emit one redacted report."""
    checks = {}
    report = {"checks": checks, "query_verified": False, "indexing_verified": False}
    try:
        require(len(sys.argv) == 1, "unexpected_arguments")
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536, "config_limit")
        verify(json.loads(raw), checks, report)
        checks["completed"] = True
    except Exception as error:  # noqa: BLE001 - credentials and response bodies remain private
        checks["completed"] = False
        report["error_type"] = type(error).__name__
        code = getattr(error, "code", None)
        if isinstance(code, str) and re.fullmatch(r"[A-Za-z0-9_]{1,100}", code):
            report["error_code"] = code
    report["passed"] = bool(checks) and all(checks.values())
    print(json.dumps(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
