"""Verify PDF intake through native PipesHub indexing and scoped rag_search.

Use a disposable PipesHub acceptance instance with blocks push enabled. Pass
api_url, connector_url, owner_token and upstream_user_id as JSON on stdin.
The platform runs in-process with SQLite and test principals. PipesHub HTTP
calls use the production clients and a real
bound owner. Cleanup deletes the one test version through the platform, which
removes its dedicated native KB. This script never modifies provider settings.
Pass --connector-outage to cut its loopback connector TCP connection before
the initial publication, then retry with the same saved publication intent.
Pass --accepted-write-lost-reply to drop a validated native creation receipt
before the platform receives it. Full verification requires working indexing,
retrieval and embeddings. Add --receipt-only to verify recovery to a durable
submitted receipt and a hidden draft while native indexing stays pending. The
receipt-loss relay supports a verified HTTPS connector or loopback HTTP.
"""

import argparse
import asyncio
import io
import json
import os
import re
import secrets
import sys
from collections.abc import Mapping
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

import httpx
from acceptance_network import LocalTcpLink
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from agentic_rag.api.app import create_app
from agentic_rag.contracts import Principal
from agentic_rag.providers.pipeshub_knowledge import (
    KnowledgeApiError,
    PipesHubKnowledgeClient,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.publication import PipesHubPublicationConfig

STORE_ID = "managed-acceptance"
QUERY = "glacier copper net reserve"
EMAIL = "fixture@example.invalid"
PENDING_INDEX_STATES = {"NOT_STARTED", "QUEUED", "IN_PROGRESS"}


class AcceptanceError(Exception):
    """Carry a fixed failure code without returning document text or credentials."""


def require(condition, code):
    """Fail one acceptance check with a safe diagnostic code."""
    if not condition:
        raise AcceptanceError(code)


def fixture_pdf() -> bytes:
    """Build two real pages with distinct content and a synthetic PII canary."""
    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    for text in (
        "Warehouse audit recorded imported glass containers and packing material.",
        f"The {QUERY} is 9146 tonnes. Internal contact: {EMAIL} for the synthetic audit.",
    ):
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


async def _call(client, method, path, headers, status, code, **kwargs):
    response = await client.request(method, path, headers=headers, **kwargs)
    require(response.status_code == status, f"{code}_http_{response.status_code}")
    return response.json() if response.content else None


async def _search(client, headers, *, require_complete=False):
    result = await _call(
        client,
        "POST",
        "/v1/capabilities/rag_search/execute",
        headers,
        200,
        "rag_search",
        json={"arguments": {"query": QUERY, "limit": 8}},
    )
    output = result["output"]
    if require_complete:
        require(not output["warnings"], "draft_search_incomplete")
    return output["evidence"]


def _matches_page(evidence, version_id):
    return any(
        item["metadata"].get("document_version_id") == version_id
        and item["metadata"].get("page_number") == 2
        and QUERY in item["content"].lower()
        and "9146" in item["content"]
        and "[REDACTED_EMAIL]" in item["content"]
        and EMAIL not in item["content"]
        for item in evidence
    )


async def _wait_index(knowledge, token, record_id, report, seconds=90):
    deadline = monotonic() + seconds
    while True:
        result = await asyncio.to_thread(knowledge.get_record, token, record_id)
        state = result["record"].get("indexingStatus")
        if isinstance(state, str) and re.fullmatch(r"[A-Z_]{1,40}", state):
            report["last_native_index_state"] = state
        if state == "COMPLETED":
            return
        require(state in PENDING_INDEX_STATES, "native_index_failed")
        require(monotonic() < deadline, "native_index_deadline")
        await asyncio.sleep(2)


async def _require_hidden_draft(client, document, owner):
    draft = await _call(client, "GET", document, owner, 200, "check_lost_reply_draft")
    require(draft["status"] == "draft", "premature_local_publish")
    require(
        not await _search(client, owner, require_complete=True),
        "premature_local_evidence",
    )


async def _read_lost_reply_record(knowledge, token, receipt):
    detail = await asyncio.to_thread(knowledge.get_record, token, receipt.record_id)
    record = detail["record"]
    revision = record.get("externalRevisionId")
    require(
        record.get("connectorId") == receipt.knowledge_base_id
        and type(record.get("version")) is int
        and record["version"] == receipt.version
        and record.get("mimeType") == "application/blocks"
        and record.get("isDeleted", False) is False
        and isinstance(revision, str)
        and revision.endswith(":" + receipt.content_rev),
        "lost_reply_native_record_mismatch",
    )
    return record.get("indexingStatus")


def _require_lost_reply_replay(reply_loss, interrupted, publication):
    first, replay = reply_loss.dropped, reply_loss.replayed
    require(
        reply_loss.push_count == 2
        and first is not None
        and replay is not None
        and first.request_sha256 == replay.request_sha256
        and replay.receipt.record_id == first.receipt.record_id
        and replay.receipt.content_rev == first.receipt.content_rev,
        "lost_reply_retry_did_not_replay_same_native_record",
    )
    require(
        publication is not None
        and publication.kb_id == interrupted.kb_id == replay.receipt.knowledge_base_id
        and publication.external_record_id
        == interrupted.external_record_id
        == replay.receipt.external_record_id
        and publication.payload_sha256 == interrupted.payload_sha256
        and publication.chunk_ids == interrupted.chunk_ids
        and publication.record_id == replay.receipt.record_id
        and publication.content_rev == replay.receipt.content_rev,
        "lost_reply_retry_did_not_save_same_native_receipt",
    )


async def _diagnose_native(origin, token, publication, local_chunks, report):
    """Project only indexes and fixture assertions when a positive control fails."""
    report["local_chunk_projection"] = [
        {
            "ordinal": chunk.ordinal,
            "page": chunk.metadata.get("page_number"),
            "query_text": QUERY in chunk.text.lower(),
            "redaction": "[REDACTED_EMAIL]" in chunk.text,
        }
        for chunk in local_chunks[:8]
    ]
    report["native_projections"] = {}
    headers = {"Authorization": "Bearer " + token}
    async with httpx.AsyncClient(
        timeout=30, trust_env=False, follow_redirects=False
    ) as client:
        for key, resource_id in (
            ("kb", publication.kb_id),
            ("recordsExact", publication.record_id),
        ):
            result = await client.post(
                origin.rstrip("/") + "/api/v1/retrieve",
                headers=headers,
                json={
                    "query": QUERY,
                    "filters": {key: [resource_id]},
                    "limit": 8,
                    "rewriteQuery": False,
                },
            )
            projection = {"http_status": result.status_code}
            report["native_projections"][key] = projection
            if result.status_code != 200:
                continue
            data = result.json()
            projection["incomplete"] = data.get("incomplete") is True
            projection["chunks"] = [
                {
                    "target_record": chunk.get("record", {}).get("recordId")
                    == publication.record_id,
                    "block_index": index
                    if type(index := chunk.get("citation", {}).get("blockIndex")) is int
                    else None,
                    "query_text": QUERY in chunk.get("text", "").lower(),
                }
                for chunk in data.get("chunks", [])[:8]
            ]


async def _execute(
    client,
    app,
    knowledge,
    config,
    tenant,
    auth,
    report,
    connector_link,
    reply_loss,
    receipt_only,
):
    checks = report["checks"]
    owner = {"Authorization": "Bearer " + auth.create_token(Principal(tenant, "owner"))}
    reader = {
        "Authorization": "Bearer " + auth.create_token(Principal(tenant, "reader"))
    }
    foreign = {
        "Authorization": "Bearer "
        + auth.create_token(Principal(tenant + "-foreign", "reader"))
    }
    service = app.state.platform.data_service
    owner_token = config["owner_token"]
    local_owner = Principal(tenant, "owner")
    source = await _call(
        client,
        "POST",
        "/v1/data/sources",
        owner,
        201,
        "register_source",
        json={"name": "Native acceptance fixture", "kind": "file"},
    )
    body = fixture_pdf()
    created = await _call(
        client,
        "POST",
        "/v1/data/documents/file",
        {**owner, "Content-Type": "application/pdf"},
        202,
        "file_ingestion",
        params={
            "source_id": source["id"],
            "document_key": "glacier-reserve",
            "name": "reserve.pdf",
        },
        content=body,
    )
    version_id, job_id = created["version"]["id"], created["job_id"]
    document = f"/v1/data/documents/{version_id}"
    permission = document + "/permissions/reader"
    checks["real_pdf_intake"] = True
    original = service.get_version(local_owner, version_id)
    checks["raw_original_preserved"] = (
        service.originals.resolve(tenant, original.raw_object_id).content == body
    )
    deleted = False
    upstream_kb_id = None
    interrupted = None
    try:
        if connector_link is not None or reply_loss is not None:
            if connector_link is not None:
                connector_link.disconnect()
            try:
                failed = await client.post(
                    document + "/process", headers=owner, json={"job_id": job_id}
                )
            finally:
                if connector_link is not None:
                    connector_link.reconnect()
            interrupted = service.get_publication_status(local_owner, version_id)
            upstream_kb_id = interrupted.kb_id if interrupted else None
            require(
                failed.status_code == 503
                and failed.json().get("publication_error") == "transport_or_protocol"
                and upstream_kb_id is not None
                and interrupted.status.value == "pushing"
                and interrupted.record_id is None,
                "lost_connector_did_not_leave_a_retriable_intent",
            )
            if reply_loss is not None:
                first = reply_loss.dropped
                require(
                    reply_loss.push_count == 1
                    and first is not None
                    and first.receipt.knowledge_base_id == interrupted.kb_id
                    and first.receipt.external_record_id
                    == interrupted.external_record_id
                    and interrupted.content_rev is None
                    and interrupted.last_error == "transport_or_protocol",
                    "native_creation_reply_not_lost_with_persisted_intent",
                )
                native_state = await _read_lost_reply_record(
                    knowledge, owner_token, first.receipt
                )
                checks["native_record_exists_after_dropped_creation_reply"] = True
                if receipt_only:
                    require(
                        native_state in PENDING_INDEX_STATES,
                        "receipt_only_expected_pending_index",
                    )
                else:
                    await _wait_index(
                        knowledge, owner_token, first.receipt.record_id, report
                    )
                await _require_hidden_draft(client, document, owner)
                checks["lost_reply_preserves_pushing_intent_and_hides_evidence"] = True
            else:
                draft = await _call(
                    client, "GET", document, owner, 200, "check_connector_draft"
                )
                checks["connector_outage_preserves_draft_and_hides_evidence"] = draft[
                    "status"
                ] == "draft" and not await _search(client, owner)
            await _call(
                client,
                "POST",
                f"/v1/data/jobs/{job_id}/retry",
                owner,
                200,
                "retry_lost_reply"
                if reply_loss is not None
                else "retry_connector_outage",
            )
        started = monotonic()
        process = await client.post(
            document + "/process", headers=owner, json={"job_id": job_id}
        )
        report["initial_process_seconds"] = round(monotonic() - started, 2)
        publication = service.get_publication_status(local_owner, version_id)
        upstream_kb_id = publication.kb_id if publication else None
        if reply_loss is not None:
            _require_lost_reply_replay(reply_loss, interrupted, publication)
            checks["lost_reply_replay_reuses_original_intent_and_native_record"] = True
            if receipt_only:
                require(
                    process.status_code == 503
                    and process.json().get("publication_error")
                    == "native_index_pending"
                    and publication.status.value == "submitted"
                    and publication.last_error == "native_index_pending",
                    "receipt_only_expected_submitted_and_pending_index",
                )
                state = await _read_lost_reply_record(
                    knowledge, owner_token, reply_loss.replayed.receipt
                )
                require(
                    state in PENDING_INDEX_STATES, "receipt_only_expected_pending_index"
                )
                report["last_native_index_state"] = state
                await _require_hidden_draft(client, document, owner)
                checks["submitted_receipt_stays_draft_and_hides_evidence"] = True
                return
        if process.status_code == 503:
            require(
                process.json().get("publication_error") == "native_index_pending"
                and publication is not None,
                "native_publish_failed",
            )
            require(
                publication.status.value == "submitted", "native_acceptance_receipt"
            )
            draft = await _call(client, "GET", document, owner, 200, "check_draft")
            require(draft["status"] == "draft", "premature_local_publish")
            checks["draft_hidden_while_native_index_pending"] = not await _search(
                client, owner
            )
            await _wait_index(knowledge, owner_token, publication.record_id, report)
            await _call(
                client,
                "POST",
                f"/v1/data/jobs/{job_id}/retry",
                owner,
                200,
                "retry_published_index",
            )
            process = await client.post(
                document + "/process", headers=owner, json={"job_id": job_id}
            )
        require(process.status_code == 200, f"process_http_{process.status_code}")
        require(process.json()["status"] == "published", "local_version_not_published")
        publication = service.get_publication_status(local_owner, version_id)
        require(
            publication is not None and publication.status.value == "indexed",
            "native_receipt_unindexed",
        )
        upstream_kb_id = publication.kb_id
        if connector_link is not None:
            checks["replay_after_connector_outage_reuses_original_intent"] = (
                publication.kb_id == interrupted.kb_id
                and publication.external_record_id == interrupted.external_record_id
                and publication.payload_sha256 == interrupted.payload_sha256
            )
        await _wait_index(
            knowledge, owner_token, publication.record_id, report, seconds=0
        )
        checks["production_adapter_native_index_completed"] = True
        checks["owner_query_returns_exact_cleaned_page"] = _matches_page(
            await _search(client, owner), version_id
        )
        if not checks["owner_query_returns_exact_cleaned_page"]:
            await _diagnose_native(
                config["api_url"],
                owner_token,
                publication,
                service._store.list_chunks(tenant, version_id),
                report,
            )
        checks["ungranted_reader_has_no_evidence"] = not await _search(client, reader)
        checks["foreign_tenant_has_no_evidence"] = not await _search(client, foreign)
        await _call(
            client,
            "PUT",
            permission,
            owner,
            204,
            "grant_reader",
            json={"role": "reader"},
        )
        checks["granted_reader_gets_same_citation"] = _matches_page(
            await _search(client, reader), version_id
        )
        await _call(client, "DELETE", permission, owner, 204, "revoke_reader")
        checks["revocation_removes_citation"] = not await _search(client, reader)
        lineage = await _call(
            client, "GET", document + "/lineage", owner, 200, "lineage"
        )
        checks["published_lineage_has_stable_chunks"] = any(
            edge["event_type"] == "processed_and_published"
            and tuple(edge["output_ids"]) == publication.chunk_ids
            for edge in lineage
        )
        await _call(client, "DELETE", document, owner, 204, "delete_document")
        deleted = True
        checks["tombstone_removes_owner_evidence"] = not await _search(client, owner)
        checks["tombstone_preserves_original"] = (
            service.originals.resolve(tenant, original.raw_object_id).content == body
        )
    finally:
        if not deleted:
            receipt = service.get_publication_status(local_owner, version_id)
            if receipt is not None and receipt.kb_id is not None:
                upstream_kb_id = receipt.kb_id
            deletion = await client.delete(document, headers=owner)
            checks["local_fixture_cleanup"] = deletion.status_code == 204
        else:
            checks["local_fixture_cleanup"] = True
        if upstream_kb_id is not None:
            try:
                await asyncio.to_thread(
                    knowledge.get_knowledge_base, owner_token, upstream_kb_id
                )
            except KnowledgeApiError as error:
                checks["native_fixture_kb_removed"] = error.code == "http_404"
            else:
                checks["native_fixture_kb_removed"] = False


async def verify(
    config: Mapping,
    report: dict,
    *,
    connector_outage=False,
    accepted_write_lost_reply=False,
    receipt_only=False,
) -> None:
    """Verify the production data and capability routes plus native side effects."""
    require(
        set(config) == {"api_url", "connector_url", "owner_token", "upstream_user_id"},
        "invalid_config",
    )
    require(
        all(isinstance(value, str) and value for value in config.values()),
        "invalid_config",
    )
    require(
        not os.getenv("AGENTIC_RAG_LLM_API_KEY"), "isolate_business_model_environment"
    )
    require(
        not (connector_outage and accepted_write_lost_reply), "conflicting_fault_modes"
    )
    require(
        not receipt_only or accepted_write_lost_reply,
        "receipt_only_requires_lost_reply",
    )
    tenant = "acceptance-" + uuid4().hex
    secret = secrets.token_urlsafe(32)
    async with AsyncExitStack() as resources:
        directory = resources.enter_context(TemporaryDirectory())
        connector_link = None
        reply_loss = None
        connector_url = config["connector_url"]
        if connector_outage:
            connector_link = await resources.enter_async_context(
                LocalTcpLink(connector_url)
            )
            require(
                connector_link.target.scheme == "http", "expected_loopback_connector"
            )
            connector_url = connector_link.url
        elif accepted_write_lost_reply:
            from acceptance_blocks_reply import BlocksReplyLoss

            reply_loss = await resources.enter_async_context(
                BlocksReplyLoss(connector_url, config["owner_token"])
            )
            connector_url = reply_loss.url
            report["mode"] = (
                "receipt_only" if receipt_only else "accepted_write_lost_reply"
            )
        path = Path(directory) / "owner-bindings.json"
        path.write_text(
            json.dumps(
                [
                    {
                        "tenant_id": tenant,
                        "user_id": "owner",
                        "upstream_user_id": config["upstream_user_id"],
                        "token": config["owner_token"],
                    }
                ]
            ),
            encoding="utf-8",
        )
        settings = AppSettings(
            database_path=str(Path(directory) / "acceptance.sqlite3"),
            auth_mode="bearer",
            auth_secret=secret,
            require_remote_index=True,
            pipeshub_publication=PipesHubPublicationConfig(
                config["api_url"], connector_url, str(path), STORE_ID
            ),
        )
        knowledge = PipesHubKnowledgeClient(config["api_url"])
        try:
            app = create_app(settings)
            async with (
                app.router.lifespan_context(app),
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://test",
                ) as client,
            ):
                await _execute(
                    client,
                    app,
                    knowledge,
                    config,
                    tenant,
                    HmacBearerAuthenticator(secret),
                    report,
                    connector_link,
                    reply_loss,
                    receipt_only,
                )
        finally:
            knowledge.close()


if __name__ == "__main__":
    arguments = argparse.ArgumentParser(description=__doc__)
    fault = arguments.add_mutually_exclusive_group()
    fault.add_argument("--connector-outage", action="store_true")
    fault.add_argument("--accepted-write-lost-reply", action="store_true")
    arguments.add_argument("--receipt-only", action="store_true")
    args = arguments.parse_args()
    if args.receipt_only and not args.accepted_write_lost_reply:
        arguments.error("--receipt-only requires --accepted-write-lost-reply")
    report = {"checks": {}}
    try:
        asyncio.run(
            verify(
                json.loads(sys.stdin.read(32_768)),
                report,
                connector_outage=args.connector_outage,
                accepted_write_lost_reply=args.accepted_write_lost_reply,
                receipt_only=args.receipt_only,
            )
        )
    except Exception as error:  # noqa: BLE001 - keep provider responses and tokens private
        report["error"] = (
            str(error) if isinstance(error, AcceptanceError) else type(error).__name__
        )
    report["passed"] = (
        "error" not in report
        and bool(report["checks"])
        and all(report["checks"].values())
    )
    print(json.dumps(report))
    sys.exit(0 if report["passed"] else 1)
