"""Retrieve only current, locally authorized evidence from managed PipesHub KBs."""

import asyncio
import logging
import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from hashlib import sha256

from agentic_rag.contracts import Evidence, Principal, RetrievalRequest, RetrievalResult
from agentic_rag.data_platform.catalog import DataCatalog
from agentic_rag.data_platform.catalog_contracts import CatalogEntry, CatalogQuery
from agentic_rag.data_platform.contracts import Chunk, DocumentStatus
from agentic_rag.data_platform.pipeshub_publication import PublicationAccount
from agentic_rag.data_platform.publication_contracts import (
    IndexPublication,
    PublicationStatus,
)
from agentic_rag.data_platform.store import DataPlatformStore
from agentic_rag.retrieval.protocol import Retriever

_NATIVE_LIMIT = 50
_MAX_DOCUMENTS = 100
_MAX_CALLS = 8
_LOGGER = logging.getLogger(__name__)
_NATIVE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_PARTIAL_MESSAGE = "Managed knowledge search was incomplete."
_PROVENANCE_KEYS = (
    "section_number",
    "source_locator",
    "page_number",
    "page_reference_source",
    "offset_basis",
    "start",
    "end",
)


@dataclass(frozen=True, slots=True)
class _Match:
    publication: IndexPublication
    selector: int | bytes
    score: float | None


class ManagedPipesHubRetriever:
    """Use owner credentials for ranking and local authority for returned evidence.

    The caller owns the injected retriever and its HTTP client. It must honor the
    supplied principal token (for PipesHubRetriever, omit the instance token) and
    implement the native /retrieve record and citation contract. The synchronous
    account resolver accepts trusted local tenant and owner IDs. Documents and
    owner calls are capped per request. Request filters have no effect on scope.
    """

    def __init__(
        self,
        store: DataPlatformStore,
        retriever: Retriever,
        owner_account: Callable[[str, str], PublicationAccount | None],
        *,
        store_id: str,
        max_documents: int = _MAX_DOCUMENTS,
        max_calls: int = _MAX_CALLS,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", store_id):
            raise ValueError("Invalid PipesHub publication store id")
        if type(max_documents) is not int or not 1 <= max_documents <= _MAX_DOCUMENTS:
            raise ValueError("Invalid managed retrieval document limit")
        if type(max_calls) is not int or not 1 <= max_calls <= _MAX_CALLS:
            raise ValueError("Invalid managed retrieval call limit")
        self._store = store
        self._catalog = DataCatalog(store)
        self._catalog_query = CatalogQuery(
            status=DocumentStatus.PUBLISHED, limit=max_documents
        )
        self._retriever = retriever
        self._owner_account = owner_account
        self._store_id = store_id
        self._max_calls = max_calls

    async def search(
        self, request: RetrievalRequest, principal: Principal
    ) -> RetrievalResult:
        """Rank authorized KBs and return locally persisted chunks still visible.

        Infrastructure failures and truncated or rejected hits yield a partial
        response with a fixed message. System workers cannot use this user path.
        """
        if principal.is_system or not principal.tenant_id or not principal.user_id:
            return self._result(request, (), True)
        try:
            groups, partial = await asyncio.to_thread(self._scope, principal)
        except Exception as exc:  # noqa: BLE001 - storage failures must deny scope
            _log_failure("catalog", exc)
            return self._result(request, (), True)

        matches: list[_Match] = []
        accounts: dict[str, PublicationAccount] = {}
        for owner_id, records in groups.items():
            try:
                account, scoped = await asyncio.to_thread(
                    self._dispatch_scope, principal, owner_id, records
                )
            except Exception as exc:  # noqa: BLE001 - isolate failed scope reads
                _log_failure("scope_refresh", exc)
                partial = True
                continue
            partial |= len(scoped) != len(records)
            if account is None or not scoped:
                continue
            hit_matches, incomplete = await self._rank(
                request, Principal(principal.tenant_id, owner_id, account.token), scoped
            )
            accounts[owner_id] = account
            matches.extend(hit_matches)
            partial |= incomplete

        if not matches:
            return self._result(request, (), partial)
        try:
            evidence, incomplete = await asyncio.to_thread(
                self._local_evidence, principal, matches, accounts
            )
        except Exception as exc:  # noqa: BLE001 - storage failures must deny evidence
            _log_failure("evidence", exc)
            return self._result(request, (), True)
        return self._result(request, evidence, partial or incomplete)

    def _scope(
        self, principal: Principal
    ) -> tuple[dict[str, dict[str, IndexPublication]], bool]:
        page = self._catalog.documents(principal, self._catalog_query)
        groups: dict[str, dict[str, IndexPublication]] = {}
        partial = page.next_after_key is not None
        for entry in page.items:
            intent = self._store.get_publication(
                principal.tenant_id, entry.id, self._store_id
            )
            if intent is None or intent.status != PublicationStatus.INDEXED:
                continue
            if not self._matches_entry(intent, entry, principal.tenant_id):
                partial = True
                continue
            if not (_valid_id(intent.kb_id) and _valid_id(intent.record_id)):
                partial = True
                continue
            if intent.owner_id not in groups and len(groups) >= self._max_calls:
                partial = True
                continue
            groups.setdefault(intent.owner_id, {})[intent.record_id] = intent
        return groups, partial

    def _dispatch_scope(
        self,
        principal: Principal,
        owner_id: str,
        records: dict[str, IndexPublication],
    ) -> tuple[PublicationAccount | None, dict[str, IndexPublication]]:
        tenant_id = principal.tenant_id
        account = self._account(tenant_id, owner_id)
        if account is None:
            return None, {}
        # A preceding owner's HTTP call may have overlapped a revoke or delete.
        entries, _ = self._current_entries(principal)
        scoped = {}
        for record_id, intent in records.items():
            entry = entries.get(intent.version_id)
            if (
                intent.upstream_user_id == account.upstream_user_id
                and entry is not None
                and self._matches_entry(intent, entry, tenant_id)
                and self._store.get_publication(
                    tenant_id, intent.version_id, self._store_id
                )
                == intent
            ):
                scoped[record_id] = intent
        return account, scoped

    def _account(self, tenant_id: str, owner_id: str) -> PublicationAccount | None:
        try:
            account = self._owner_account(tenant_id, owner_id)
        except Exception as exc:  # noqa: BLE001 - the credential broker is injected
            _log_failure("account_resolution", exc)
            return None
        if (
            isinstance(account, PublicationAccount)
            and _valid_id(account.upstream_user_id)
            and isinstance(account.token, str)
            and account.token.strip()
        ):
            return account
        return None

    async def _rank(
        self,
        request: RetrievalRequest,
        owner: Principal,
        records: dict[str, IndexPublication],
    ) -> tuple[list[_Match], bool]:
        limit = min(request.limit, _NATIVE_LIMIT)
        scoped_request = RetrievalRequest(
            request.query,
            limit=limit,
            filters={"kb": sorted({intent.kb_id for intent in records.values()})},
            rewrite_query=request.rewrite_query,
        )
        try:
            result = await self._retriever.search(scoped_request, owner)
        except Exception as exc:  # noqa: BLE001 - isolate failures of injected retrievers
            _log_failure("native_search", exc)
            return [], True
        if (
            not isinstance(result, RetrievalResult)
            or result.status not in ("success", "partial")
            or not isinstance(result.evidence, tuple)
        ):
            return [], True
        matches = []
        partial = (
            result.status != "success"
            or len(result.evidence) > limit
            or (request.limit > limit and len(result.evidence) >= limit)
        )
        for hit in result.evidence[:limit]:
            match = _match(hit, records)
            if match is None:
                partial = True
            else:
                matches.append(match)
        return matches, partial

    def _local_evidence(
        self,
        principal: Principal,
        matches: list[_Match],
        accounts: dict[str, PublicationAccount],
    ) -> tuple[tuple[Evidence, ...], bool]:
        # Re-read live state after every remote call has finished, including hits
        # from an earlier owner that may have been revoked during a later call.
        tenant_id = principal.tenant_id
        groups: dict[str, list[_Match]] = {}
        for match in matches:
            groups.setdefault(match.publication.version_id, []).append(match)

        eligible, _ = self._current_entries(principal)
        validated: dict[tuple[str, int | bytes], Chunk] = {}
        partial = False
        for version_id, ranked in groups.items():
            intent = ranked[0].publication
            entry = eligible.get(version_id)
            if entry is None or not self._matches_entry(intent, entry, tenant_id):
                partial = True
                continue
            chunks = self._matching_chunks(tenant_id, intent, ranked)
            partial |= len(chunks) != len({match.selector for match in ranked})
            validated.update(
                {(version_id, selector): chunk for selector, chunk in chunks.items()}
            )

        valid_owners = {
            owner_id
            for owner_id, account in accounts.items()
            if self._account(tenant_id, owner_id) == account
        }
        valid_versions = set()
        for version_id, ranked in groups.items():
            intent = ranked[0].publication
            if (
                version_id in eligible
                and intent.owner_id in valid_owners
                and self._store.get_publication(tenant_id, version_id, self._store_id)
                == intent
            ):
                valid_versions.add(version_id)
        # Re-run the same bounded latest-only catalog query. It applies current
        # ACLs and selects the latest revision even if that revision is a draft
        # or tombstone. History queries cannot provide this guarantee.
        current, truncated = self._current_entries(principal)
        partial |= truncated or len(valid_owners) != len(accounts)
        found: dict[str, Evidence] = {}
        for match in sorted(matches, key=_rank_key):
            intent = match.publication
            entry = current.get(intent.version_id)
            chunk = validated.get((intent.version_id, match.selector))
            if (
                entry is None
                or chunk is None
                or intent.version_id not in valid_versions
                or not self._matches_entry(intent, entry, tenant_id)
            ):
                partial = True
                continue
            found.setdefault(chunk.id, _local_passage(entry, match, chunk))
        return tuple(found.values()), partial

    def _current_entries(
        self, principal: Principal
    ) -> tuple[dict[str, CatalogEntry], bool]:
        page = self._catalog.documents(principal, self._catalog_query)
        return {
            entry.id: entry for entry in page.items
        }, page.next_after_key is not None

    def _matching_chunks(
        self, tenant_id: str, intent: IndexPublication, matches: list[_Match]
    ) -> dict[int | bytes, Chunk]:
        ordinals = {
            match.selector for match in matches if isinstance(match.selector, int)
        }
        fingerprints = {
            match.selector for match in matches if isinstance(match.selector, bytes)
        }
        selected = {}
        ambiguous = set()
        for chunk in self._store.list_chunks(tenant_id, intent.version_id):
            if (
                chunk.tenant_id != tenant_id
                or chunk.document_version_id != intent.version_id
                or type(chunk.ordinal) is not int
                or not 0 <= chunk.ordinal < len(intent.chunk_ids)
                or chunk.id != intent.chunk_ids[chunk.ordinal]
                or not chunk.text.strip()
            ):
                continue
            if chunk.ordinal in ordinals:
                selected[chunk.ordinal] = chunk
            if (
                fingerprints
                and (fingerprint := _text_fingerprint(chunk.text)) in fingerprints
            ):
                if fingerprint in selected:
                    ambiguous.add(fingerprint)
                else:
                    selected[fingerprint] = chunk
        for fingerprint in ambiguous:
            selected.pop(fingerprint)
        return selected

    def _matches_entry(
        self, intent: IndexPublication, entry: CatalogEntry, tenant_id: str
    ) -> bool:
        return (
            intent.tenant_id == tenant_id
            and intent.store_id == self._store_id
            and intent.version_id == entry.id
            and intent.source_id == entry.source_id
            and intent.document_key == entry.document_key
            and entry.status == DocumentStatus.PUBLISHED
        )

    @staticmethod
    def _result(
        request: RetrievalRequest, evidence: tuple[Evidence, ...], partial: bool
    ) -> RetrievalResult:
        return RetrievalResult(
            request.query,
            evidence[: request.limit],
            status="partial" if partial else "success",
            message=_PARTIAL_MESSAGE if partial else None,
        )


def _valid_id(value: str | None) -> bool:
    return isinstance(value, str) and _NATIVE_ID.fullmatch(value) is not None


def _log_failure(stage: str, error: Exception) -> None:
    # Upstream errors and resolver exceptions can contain credentials or content.
    _LOGGER.warning(
        "Managed PipesHub retrieval failed",
        extra={"stage": stage, "error_type": type(error).__name__},
    )


def _match(hit: Evidence, records: dict[str, IndexPublication]) -> _Match | None:
    if not isinstance(hit, Evidence) or not isinstance(hit.metadata, Mapping):
        return None
    record = hit.metadata.get("record")
    citation = hit.metadata.get("citation")
    if not isinstance(record, Mapping) or not isinstance(citation, Mapping):
        return None
    record_id = record.get("recordId")
    ordinal = citation.get("blockIndex")
    intent = records.get(record_id) if isinstance(record_id, str) else None
    if intent is None:
        return None
    if ordinal is None:
        # Some native indexed hits omit blockIndex. Only a whole, exact text
        # match within the authorized receipt can recover a citation.
        fingerprint = _text_fingerprint(hit.content)
        if fingerprint is None:
            return None
        selector = fingerprint
    elif type(ordinal) is not int or not 0 <= ordinal < len(intent.chunk_ids):
        return None
    else:
        selector = ordinal
    score = hit.score
    if (
        not isinstance(score, (int, float))
        or isinstance(score, bool)
        or not -math.inf < score < math.inf
    ):
        score = None
    return _Match(intent, selector, score)


def _text_fingerprint(value: str) -> bytes | None:
    if not isinstance(value, str) or not 0 < len(value) <= 16_384:
        return None
    normalized = " ".join(value.split())
    if not normalized:
        return None
    try:
        return sha256(normalized.encode("utf-8")).digest()
    except UnicodeError:
        return None


def _rank_key(match: _Match) -> float:
    return -match.score if match.score is not None else math.inf


def _local_passage(entry: CatalogEntry, match: _Match, chunk: Chunk) -> Evidence:
    metadata = {
        key: chunk.metadata[key] for key in _PROVENANCE_KEYS if key in chunk.metadata
    }
    metadata.update(
        source_id=entry.source_id,
        document_key=entry.document_key,
        document_version_id=entry.id,
        version=entry.version,
        chunk_ordinal=chunk.ordinal,
        raw_object_id=entry.raw_object_id,
    )
    return Evidence(
        chunk.id, entry.name, chunk.text, score=match.score, metadata=metadata
    )
