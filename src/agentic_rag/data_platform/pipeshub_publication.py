"""Publish a local revision through PipesHub's native KB and blocks APIs."""

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from time import monotonic, sleep
from uuid import UUID, uuid5

from agentic_rag.data_platform.access_contracts import ResourceKind
from agentic_rag.data_platform.contracts import (
    Chunk,
    DocumentStatus,
    DocumentVersion,
    utc_now,
)
from agentic_rag.data_platform.publication_contracts import (
    IndexPublication,
    PublicationStatus,
)
from agentic_rag.data_platform.publication_payload import (
    PublicationPayload,
    build_payload,
)
from agentic_rag.data_platform.store import DataPlatformStore
from agentic_rag.providers.pipeshub_blocks import PipesHubBlocksClient
from agentic_rag.providers.pipeshub_knowledge import (
    KnowledgeApiError,
    PipesHubKnowledgeClient,
)

_NATIVE_RECORD_NAMESPACE = UUID("5f3c1a52-8e0e-5b64-9d0a-1c5b7f2f6a10")
_PENDING = {"NOT_STARTED", "QUEUED", "IN_PROGRESS"}


@dataclass(frozen=True, slots=True)
class PublicationAccount:
    """One deployment-bound PipesHub user id and corresponding credential."""

    upstream_user_id: str
    token: str = field(repr=False)


class PublicationError(RuntimeError):
    """Safe publication failure code suitable for status and retry diagnostics."""


class PipesHubIndexPublisher:
    """Durable index publisher called under the lifecycle's document guard.

    Callers must hold the guard across each operation and must not wrap it in
    a database transaction. Intents and receipts commit before the next remote
    operation. Only an identity-matched COMPLETED record permits local publish.
    The owner lookup is trusted composition code and receives platform IDs only.
    """

    def __init__(
        self,
        store: DataPlatformStore,
        knowledge: PipesHubKnowledgeClient,
        blocks: PipesHubBlocksClient,
        owner_account: Callable[[str, str], PublicationAccount | None],
        *,
        store_id: str,
        readiness_wait_seconds: float = 15,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", store_id):
            raise ValueError("Invalid PipesHub publication store id")
        if (
            not math.isfinite(readiness_wait_seconds)
            or not 0 <= readiness_wait_seconds <= 45
        ):
            raise ValueError("Invalid PipesHub readiness wait")
        self.store_id = store_id
        self._store, self._knowledge, self._blocks = store, knowledge, blocks
        self._owner_account = owner_account
        self._readiness_wait = readiness_wait_seconds

    def publish(
        self, tenant_id: str, version: DocumentVersion, chunks: Iterable[Chunk]
    ) -> None:
        """Push stable cited blocks or resume an existing intent; raise if unready."""
        if tenant_id != version.tenant_id:
            raise PermissionError("Cannot publish another tenant's revision")
        current = self._store.get_version(tenant_id, version.id)
        if (version.document_key, version.source_id, version.version) != (
            current.document_key,
            current.source_id,
            current.version,
        ):
            raise PublicationError("local_revision_identity_mismatch")
        if current.status == DocumentStatus.DELETED:
            raise PublicationError("publication_deleted")
        owner_id, account = self._account(current)
        payload = build_payload(self.store_id, version, chunks)
        intent = self._store.get_publication(tenant_id, version.id, self.store_id)
        if intent is None:
            intent = IndexPublication(
                version_id=version.id,
                tenant_id=tenant_id,
                source_id=current.source_id,
                document_key=current.document_key,
                owner_id=owner_id,
                upstream_user_id=account.upstream_user_id,
                store_id=self.store_id,
                kb_name=payload.kb_name,
                external_record_id=payload.external_record_id,
                payload_sha256=payload.sha256,
                chunk_ids=payload.chunk_ids,
            )
            self._store.save_publication(intent)
        self._verify_account(intent, owner_id, account)
        if (intent.payload_sha256, intent.chunk_ids) != (
            payload.sha256,
            payload.chunk_ids,
        ):
            raise PublicationError("publication_payload_changed")
        if intent.status in {PublicationStatus.DELETING, PublicationStatus.DELETED}:
            raise PublicationError("publication_deleted")
        try:
            self._publish(intent, account.token, payload)
        except KnowledgeApiError as exc:
            self._record_error(intent, exc.code)
            raise PublicationError(exc.code) from None
        except PublicationError as exc:
            self._record_error(intent, str(exc))
            raise

    def _publish(self, intent, token, payload: PublicationPayload) -> None:
        if intent.status in {
            PublicationStatus.PLANNED,
            PublicationStatus.CREATE_REJECTED,
        }:
            intent = self._advance(intent, PublicationStatus.CREATING)
            try:
                kb_id = self._knowledge.create_knowledge_base(token, intent.kb_name)
            except KnowledgeApiError as exc:
                if not exc.uncertain and exc.code in {"http_401", "http_403"}:
                    self._advance(intent, PublicationStatus.CREATE_REJECTED)
                raise
            intent = self._advance(intent, PublicationStatus.KB_READY, kb_id=kb_id)
        elif intent.status == PublicationStatus.CREATING:
            intent = self._recover_workspace(intent, token)

        if intent.status in {PublicationStatus.KB_READY, PublicationStatus.PUSHING}:
            self._assert_private_owner(intent, token)
            if intent.status == PublicationStatus.KB_READY:
                intent = self._advance(intent, PublicationStatus.PUSHING)
            receipt = self._blocks.push_text_blocks(
                token,
                intent.kb_id,
                external_record_id=intent.external_record_id,
                version=payload.version,
                record_name=payload.record_name,
                blocks=payload.blocks,
            )
            if receipt.status == "updated":
                raise PublicationError("unexpected_native_update")
            intent = self._advance(
                intent,
                PublicationStatus.SUBMITTED,
                record_id=receipt.record_id,
                content_rev=receipt.content_rev,
            )
        self._wait_until_ready(intent, token, payload.version)
        if intent.status != PublicationStatus.INDEXED or intent.last_error is not None:
            self._advance(intent, PublicationStatus.INDEXED)

    def delete(self, tenant_id: str, version: DocumentVersion) -> None:
        """Remove the dedicated KB after the lifecycle commits the local tombstone.

        A lost create is reconciled before cleanup. Finding no candidate does
        not prove absence, so a pending cleanup remains retryable. A known KB
        deletion is replayed by immutable id. No name-based deletion is issued.
        """
        if tenant_id != version.tenant_id:
            raise PermissionError("Cannot delete another tenant's revision")
        if (
            self._store.get_version(tenant_id, version.id).status
            != DocumentStatus.DELETED
        ):
            raise PublicationError("local_tombstone_required")
        intent = self._store.get_publication(tenant_id, version.id, self.store_id)
        if intent is None or intent.status == PublicationStatus.DELETED:
            return
        try:
            token = None
            if intent.kb_id or intent.status == PublicationStatus.CREATING:
                owner_id, account = self._account(version)
                self._verify_account(intent, owner_id, account)
                token = account.token
            if intent.status == PublicationStatus.CREATING:
                intent = self._recover_workspace(intent, token)
            if intent.status != PublicationStatus.DELETING:
                intent = self._advance(intent, PublicationStatus.DELETING)
            if intent.kb_id is not None:
                try:
                    self._assert_workspace_owner(intent, token)
                except KnowledgeApiError as exc:
                    if exc.code != "http_404":
                        raise
                self._knowledge.delete_knowledge_base(token, intent.kb_id)
            self._advance(intent, PublicationStatus.DELETED)
        except KnowledgeApiError as exc:
            self._record_error(intent, exc.code)
            raise PublicationError(exc.code) from None
        except PublicationError as exc:
            self._record_error(intent, str(exc))
            raise

    def _account(self, version):
        policy = self._store.get_resource_policy(
            version.tenant_id, ResourceKind.DOCUMENT, version.document_key
        )
        if policy is None or policy.parent_source_id != version.source_id:
            raise PermissionError("Document owner is not provisioned")
        account = self._owner_account(version.tenant_id, policy.owner_id)
        if (
            account is None
            or not account.token
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", account.upstream_user_id)
        ):
            raise PublicationError("publication_owner_unbound")
        return policy.owner_id, account

    @staticmethod
    def _verify_account(intent, owner_id, account):
        if (intent.owner_id, intent.upstream_user_id) != (
            owner_id,
            account.upstream_user_id,
        ):
            raise PublicationError("publication_account_changed")

    def _advance(self, intent, status, **fields):
        intent = replace(
            intent,
            status=status,
            updated_at=max(utc_now(), intent.updated_at),
            last_error=None,
            **fields,
        )
        self._store.save_publication(intent)
        return intent

    def _record_error(self, intent, code):
        current = self._store.get_publication(
            intent.tenant_id, intent.version_id, self.store_id
        )
        if current is not None:
            self._store.save_publication(
                replace(
                    current,
                    last_error=code,
                    updated_at=max(utc_now(), current.updated_at),
                )
            )

    def _recover_workspace(self, intent, token):
        # Search is not an exact match or a single-page uniqueness proof.
        candidate = None
        for page_number in range(1, 6):
            page = self._knowledge.list_knowledge_bases_page(
                token,
                page=page_number,
                limit=100,
                search=intent.kb_name,
                owner_only=True,
            )
            for item in page.items:
                if item.name != intent.kb_name:
                    continue
                if (
                    candidate is not None
                    or item.created_by != intent.upstream_user_id
                    or item.user_role != "OWNER"
                ):
                    raise PublicationError("workspace_reconciliation_ambiguous")
                candidate = item.knowledge_base_id
            if not page.has_next:
                break
        else:
            raise PublicationError("workspace_reconciliation_limit")
        if candidate is None:
            raise PublicationError("workspace_creation_unresolved")
        self._assert_private_owner(replace(intent, kb_id=candidate), token)
        return self._advance(intent, PublicationStatus.KB_READY, kb_id=candidate)

    def _assert_workspace_owner(self, intent, token):
        detail = self._knowledge.get_knowledge_base(token, intent.kb_id)
        if (
            detail.get("id"),
            detail.get("name"),
            detail.get("createdBy"),
            detail.get("userRole"),
        ) != (
            intent.kb_id,
            intent.kb_name,
            intent.upstream_user_id,
            "OWNER",
        ):
            raise PublicationError("workspace_identity_mismatch")

    def _assert_private_owner(self, intent, token):
        self._assert_workspace_owner(intent, token)
        if not self._knowledge.has_owner_only_permissions(
            token, intent.kb_id, intent.upstream_user_id
        ):
            raise PublicationError("workspace_not_private")

    def _wait_until_ready(self, intent, token, version):
        deadline = monotonic() + self._readiness_wait
        while True:
            record = self._knowledge.get_record(token, intent.record_id)["record"]
            if not _matches_receipt(record, intent, version):
                raise PublicationError("native_record_identity_mismatch")
            status = record.get("indexingStatus")
            if status == "COMPLETED":
                return
            if not isinstance(status, str) or status not in _PENDING:
                raise PublicationError("native_index_unavailable")
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise PublicationError("native_index_pending")
            sleep(min(1, remaining))


def _matches_receipt(record, intent, version):
    organization = record.get("orgId")
    revision = record.get("externalRevisionId")
    if not isinstance(organization, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,256}", organization
    ):
        return False
    native_id = uuid5(
        _NATIVE_RECORD_NAMESPACE,
        f"{organization}\x1f{intent.kb_id}\x1f{intent.external_record_id}",
    )
    return (
        str(native_id) == record.get("id") == intent.record_id
        and record.get("connectorId") == intent.kb_id
        and type(record.get("version")) is int
        and record.get("version") == version
        and record.get("mimeType") == "application/blocks"
        and record.get("isDeleted", False) is False
        and isinstance(revision, str)
        and re.fullmatch(r"pb1:[0-9a-f]{64}:" + intent.content_rev, revision)
        is not None
    )
