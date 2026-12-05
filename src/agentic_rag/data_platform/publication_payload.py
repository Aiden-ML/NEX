"""Build immutable cited native text blocks from already-cleaned local chunks."""

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from itertools import islice

from agentic_rag.data_platform.contracts import Chunk, DocumentVersion
from agentic_rag.providers.pipeshub_blocks import CitationMetadata, TextBlock


@dataclass(frozen=True, slots=True)
class PublicationPayload:
    """Deterministic request identity and exact ordered local/native block map."""

    kb_name: str
    external_record_id: str
    record_name: str
    version: int
    blocks: tuple[TextBlock, ...]
    chunk_ids: tuple[str, ...]
    sha256: str


def build_payload(
    store_id: str, version: DocumentVersion, chunks: Iterable[Chunk]
) -> PublicationPayload:
    """Validate one version and project trusted parser positions into citations.

    No HTTP or storage occurs. Refuse empty/mixed/duplicate/out-of-order chunks,
    invalid positions and requests above 16 MiB before reserving a publication.
    Names are deterministic ASCII so arbitrary original names remain local
    metadata and cannot violate the native name contract. One native record
    belongs to one local immutable revision; native block index equals ordinal.
    Full source locators/offsets remain in the local chunk, never invented here.
    """
    values = tuple(islice(chunks, 20_001))
    if type(version.version) is not int or not 1 <= version.version <= 2**53 - 1:
        raise ValueError("Invalid local revision number")
    if not 1 <= len(values) <= 20_000:
        raise ValueError("Publication requires bounded chunks")
    blocks, ids = [], []
    encoded_size = 0
    for ordinal, chunk in enumerate(values):
        if (
            (chunk.tenant_id, chunk.document_version_id, chunk.ordinal)
            != (version.tenant_id, version.id, ordinal)
            or type(chunk.ordinal) is not int
            or not isinstance(chunk.text, str)
            or not chunk.text.strip()
            or len(chunk.text) > 1 << 20
        ):
            raise ValueError("Publication chunks must belong to one ordered revision")
        if not isinstance(chunk.id, str) or not 1 <= len(chunk.id) <= 256:
            raise ValueError("Invalid local chunk identity")
        block = TextBlock(chunk.text, _citation(chunk.metadata))
        encoded_size += len(_json(asdict(block))) + len(_json(chunk.id)) + 2
        if encoded_size > 16 << 20:
            raise ValueError("Publication payload exceeds 16 MiB")
        ids.append(chunk.id)
        blocks.append(block)
    if len(set(ids)) != len(ids):
        raise ValueError("Publication chunk identities must be unique")
    identity = _json([store_id, version.tenant_id, version.id])
    suffix = hashlib.sha256(identity).hexdigest()
    name = "NEX managed " + suffix
    external = "nex-" + suffix
    canonical = _json(
        {
            "name": name,
            "external_id": external,
            "version": version.version,
            "chunk_ids": ids,
            "blocks": [asdict(block) for block in blocks],
        }
    )
    if len(canonical) > 16 << 20:
        raise ValueError("Publication payload exceeds 16 MiB")
    return PublicationPayload(
        name,
        external,
        name,
        version.version,
        tuple(blocks),
        tuple(ids),
        hashlib.sha256(canonical).hexdigest(),
    )


def _json(value):
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise ValueError("Publication payload must be bounded UTF-8 JSON") from None


def _citation(metadata):
    if not isinstance(metadata, Mapping):
        raise TypeError("Invalid chunk metadata")
    locator = metadata.get("source_locator", {})
    if not isinstance(locator, Mapping):
        raise TypeError("Invalid source locator")
    positions = {
        "page_number": metadata.get("page_number"),
        "line_number": locator.get("line"),
        "paragraph_number": locator.get("paragraph"),
        "row_number": locator.get("row"),
    }
    for position in positions.values():
        if position is not None and (
            type(position) is not int or not 0 <= position <= 2**53 - 1
        ):
            raise ValueError("Invalid source position")
    sheet = locator.get("sheet")
    if sheet is not None and (
        not isinstance(sheet, str) or not 1 <= len(sheet) <= 1024
    ):
        raise ValueError("Invalid source sheet")
    entry = locator.get("archive_entry")
    if entry is not None and (
        not isinstance(entry, str) or not 1 <= len(entry) <= 1024
    ):
        raise ValueError("Invalid source archive entry")
    return CitationMetadata(**positions, sheet_name=sheet, section_title=entry)
