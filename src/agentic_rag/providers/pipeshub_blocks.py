"""Text-only client for the native connector application/blocks push contract.

Configure the connector HTTP origin explicitly (not the Node gateway origin).
The caller persists externalRecordId, version and exact content before sending.
There is no retry or publication orchestration here: an uncertain result can be
replayed by the caller with the same immutable version/content intent. Neither
created/updated nor unchanged means indexing has completed.
"""

import hashlib
import json
import re
from dataclasses import dataclass, fields

import httpx

from agentic_rag.providers.pipeshub_knowledge import (
    KnowledgeApiError,
    PipesHubKnowledgeClient,
    _identifier,
)

_MAX_VERSION = 2**53 - 1
_MAX_BLOCKS = 100_000
_MAX_TEXT = 1 << 20
_MAX_BODY = 16 << 20
_HTML_TAG = re.compile(r"<[^>]{0,1000}>")
_FORMAT_SPECIFIER = re.compile(
    r"(?<!\w)%(?:\d{1,10}\$)?[#0\-+ ]{0,10}(?:\d{1,10})?"
    r"(?:\.\d{1,10})?(?:h{1,2}|l{1,2}|L|z|j|t)?[nsxXp]"
)


@dataclass(frozen=True, slots=True)
class CitationMetadata:
    """Native citation fields; no arbitrary metadata or source text is accepted.

    String fields are at most 1024 characters. Position fields are nonnegative
    JSON-safe integers (zero is valid); booleans and numeric strings are refused.
    Empty strings are retained, matching upstream; only None fields are omitted.
    Upstream owns the interpretation of the caller's source/page numbering.
    """

    section_title: str | None = None
    page_number: int | None = None
    line_number: int | None = None
    paragraph_number: int | None = None
    sheet_name: str | None = None
    row_number: int | None = None
    column_number: int | None = None
    slide_number: int | None = None


@dataclass(frozen=True, slots=True)
class TextBlock:
    """One flat text block; push assigns a consecutive zero-based index.

    Text is sent verbatim as format=txt, at most 1 Mi characters per block.
    Upstream's format default is None; explicit txt is part of our content hash.
    CitationMetadata is optional; an all-null citation is omitted canonically.
    Validation occurs on push before any HTTP request. Groups, images, HTML,
    arbitrary properties and metadata schemas are outside this text-only port.
    """

    text: str
    citation_metadata: CitationMetadata | None = None


@dataclass(frozen=True, slots=True)
class BlocksPushResult:
    """Validated acceptance bound to the requested KB, external id and version.

    content_rev also matches this client's canonical text-only stored bytes.
    updated with content_changed=False is valid (a higher version, same bytes).
    record_id remains upstream-owned; the caller checks any previous ledger id.
    """

    record_id: str
    knowledge_base_id: str
    external_record_id: str
    version: int
    content_rev: str
    status: str
    content_changed: bool
    event: str | None
    indexing_status: str | None


class PipesHubBlocksClient:
    """Push flat cited text to an explicitly configured connector origin.

    Reuses the bounded knowledge transport at /api/v1/kb/{kb_id}/records,
    never /knowledgeBase. TLS verifies certificates; redirects and retries are
    disabled. The connector may start its validation process on the first push.
    Reads allow 75 seconds of inactivity, other phases 30, with a 4 MiB response cap.
    An injected httpx pool is caller-owned and must use a nonretrying transport.
    Credentials are supplied per call, never retained or added to URL queries.
    """

    def __init__(
        self, connector_origin: str, *, client: httpx.Client | None = None
    ) -> None:
        self._transport = PipesHubKnowledgeClient(connector_origin, client=client)

    def close(self) -> None:
        """Close the owned HTTP pool; leave an injected pool open."""
        self._transport.close()

    def push_text_blocks(
        self,
        token: str,
        kb_id: str,
        *,
        external_record_id: str,
        version: int,
        record_name: str,
        blocks: list[TextBlock] | tuple[TextBlock, ...],
        source_last_modified_timestamp: int | None = None,
    ) -> BlocksPushResult:
        """Create/update one stable external record, without automatic replay.

        Persist a deterministic external_record_id (1..256 characters, leading
        alphanumeric, then A-Z/a-z/0-9/._~:-) per document. version is an exact
        integer in [0, 2**53-1]. The immutable intent must preserve this version,
        blocks and citations on replay; higher versions update the same record.
        record_name follows upstream trimming/HTML/format-specifier validation.
        Send 1..100000 flat blocks, with encoded request at most 16 MiB.

        Invalid inputs raise ValueError before network I/O. KnowledgeApiError
        contains only safe local codes. Transport/protocol failures, 5xx and
        invalid success receipts have uncertain=True: the write may have landed.
        4xx remain explicit refusals. Return value is acceptance, not readiness.
        """
        kb_id = _identifier(kb_id)
        if not isinstance(external_record_id, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._~:-]{0,255}", external_record_id
        ):
            raise ValueError("Invalid stable external record identifier")
        _number(version)
        if not isinstance(record_name, str) or len(record_name) > 255:
            raise ValueError("Invalid record name")
        record_name = record_name.strip()
        if (
            not record_name
            or _HTML_TAG.search(record_name)
            or _FORMAT_SPECIFIER.search(record_name)
        ):
            raise ValueError("Invalid record name")
        if source_last_modified_timestamp is not None:
            _number(source_last_modified_timestamp, minimum=1)
        body_blocks = _blocks(blocks)
        envelope = {
            "recordName": record_name,
            "mimeType": "application/blocks",
            "externalRecordId": external_record_id,
            "version": version,
            "blocksFormat": 1,
            "blocks": {"blocks": body_blocks},
        }
        if source_last_modified_timestamp is not None:
            envelope["sourceLastModifiedTimestamp"] = source_last_modified_timestamp
        try:
            if len(_json_bytes(envelope)) > _MAX_BODY:
                raise ValueError("Push request exceeds 16 MiB")
            # Mirrors push/contract.py Stored field order for this closed subset.
            stored = _json_bytes({"blocks": body_blocks, "push_format": 1})
        except UnicodeError:
            raise ValueError("Push text must be valid UTF-8") from None
        content_rev = hashlib.sha256(stored).hexdigest()[:16]
        payload = self._transport._request(
            "POST", f"/kb/{kb_id}/records", token, read_timeout=75, json=envelope
        )
        return _receipt(payload, kb_id, external_record_id, version, content_rev)


def _number(value, *, minimum=0):
    if type(value) is not int or not minimum <= value <= _MAX_VERSION:
        raise ValueError("Expected a bounded exact integer")


def _json_bytes(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def _citation(value):
    if type(value) is not CitationMetadata:
        raise ValueError("Expected CitationMetadata")
    projected = {}
    for item in fields(value):
        entry = getattr(value, item.name)
        if entry is None:
            continue
        if item.name in {"section_title", "sheet_name"}:
            if not isinstance(entry, str) or len(entry) > 1024:
                raise ValueError("Invalid citation text")
        else:
            _number(entry)
        projected[item.name] = entry
    return projected


def _blocks(values):
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= _MAX_BLOCKS:
        raise ValueError("Expected a bounded nonempty text block sequence")
    result, size = [], 0
    for index, block in enumerate(values):
        if (
            type(block) is not TextBlock
            or not isinstance(block.text, str)
            or len(block.text) > _MAX_TEXT
        ):
            raise ValueError("Invalid text block")
        row = {"index": index, "type": "text", "format": "txt", "data": block.text}
        if block.citation_metadata is not None:
            citation = _citation(block.citation_metadata)
            if citation:
                row["citation_metadata"] = citation
        try:
            size += len(_json_bytes(row))
        except UnicodeError:
            raise ValueError("Push text must be valid UTF-8") from None
        if size > _MAX_BODY:
            raise ValueError("Push blocks exceed 16 MiB")
        result.append(row)
    return result


def _receipt(payload, kb_id, external_id, version, content_rev):
    try:
        if not isinstance(payload, dict) or payload.get("error") is not None:
            raise ValueError
        record_id = _identifier(payload["recordId"])
        _number(payload["version"])
        if (
            payload["kbId"] != kb_id
            or payload["externalRecordId"] != external_id
            or payload["version"] != version
            or payload["contentRev"] != content_rev
            or payload["status"] not in {"created", "updated", "unchanged"}
            or type(payload["contentChanged"]) is not bool
            or (payload["status"] == "created" and not payload["contentChanged"])
            or (payload["status"] == "unchanged" and payload["contentChanged"])
            or payload["schemaId"] is not None
        ):
            raise ValueError
        event, indexing = payload["event"], payload["indexingStatus"]
        if event not in {None, "newRecord", "updateRecord"}:
            raise ValueError
        if not payload["contentChanged"] and event is not None:
            raise ValueError
        if event == "newRecord" and payload["status"] != "created":
            raise ValueError
        if event == "updateRecord" and payload["status"] != "updated":
            raise ValueError
        if indexing is not None and (
            not isinstance(indexing, str) or not re.fullmatch(r"[A-Z_]{1,64}", indexing)
        ):
            raise ValueError
        return BlocksPushResult(
            record_id,
            kb_id,
            external_id,
            version,
            content_rev,
            payload["status"],
            payload["contentChanged"],
            event,
            indexing,
        )
    except (KeyError, TypeError, ValueError):
        raise KnowledgeApiError("invalid_blocks_response", uncertain=True) from None
