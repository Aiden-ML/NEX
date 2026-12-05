"""Collect an approved source snapshot through the existing file intake path."""

import hashlib
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field

from starlette.concurrency import run_in_threadpool

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.access_contracts import AccessRole
from agentic_rag.data_platform.collection_checkpoint import (
    CollectionCheckpoint,
    collection_document_key,
)
from agentic_rag.data_platform.contracts import DocumentVersion, SourceKind
from agentic_rag.data_platform.http_collection import (
    HttpCollectionError,
    HttpCollectionSnapshot,
)
from agentic_rag.data_platform.service import DataPlatformService

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ConditionalSourceReader:
    """Opt a trusted HTTP binding into private validator persistence."""

    binding_fingerprint: str = field(repr=False)
    fetch: Callable[[str | None], Awaitable[HttpCollectionSnapshot]] = field(repr=False)


@dataclass(frozen=True, slots=True)
class SourceCollectionBinding:
    """One deployment-owned original file source and its bounded reader."""

    kind: SourceKind
    name: str
    content_type: str
    fetch: Callable[[], Awaitable[bytes]] = field(repr=False)
    provenance: Mapping[str, str] = field(default_factory=dict)
    conditional_reader: ConditionalSourceReader | None = None


class SourceCollectionService:
    """Accept a platform source ID and collect only its deployment-bound input."""

    def __init__(
        self,
        service: DataPlatformService,
        bindings: Mapping[tuple[str, str], SourceCollectionBinding],
        binding_provider: Callable[[Principal, str], SourceCollectionBinding | None]
        | None = None,
    ) -> None:
        self._service, self._bindings = service, dict(bindings)
        self._binding_provider = binding_provider

    async def collect(
        self, principal: Principal, source_id: str
    ) -> tuple[DocumentVersion, str]:
        """Fetch one original and return its version and existing or new job ID.

        Access is checked before the fetch and again by intake. Identical
        snapshots reuse the latest revision. Provider failures create no job.
        """
        source = await run_in_threadpool(self._service.get_source, principal, source_id)
        await run_in_threadpool(
            self._service.access.require, principal, source, AccessRole.EDITOR
        )
        binding = self._bindings.get((principal.tenant_id, source_id))
        if (
            binding is None
            and source.kind == SourceKind.DATABASE
            and self._binding_provider
        ):
            binding = await run_in_threadpool(
                self._binding_provider, principal, source_id
            )
        if binding is None or source.kind != binding.kind:
            raise KeyError("Source collection is not configured")
        metadata = {"collection": {"kind": binding.kind.value, **binding.provenance}}
        reader = binding.conditional_reader
        if reader is None:
            return await self._ingest(
                principal, source_id, binding, metadata, await binding.fetch()
            )
        parameters = {
            "binding_fingerprint": reader.binding_fingerprint,
            "name": binding.name,
            "content_type": binding.content_type,
            "metadata": metadata,
        }
        previous = await run_in_threadpool(
            self._service.find_collection_checkpoint, principal, source_id, **parameters
        )
        checkpoint = previous[0] if previous is not None else None
        try:
            snapshot = await reader.fetch(
                checkpoint.etag if checkpoint is not None else None
            )
        except HttpCollectionError as error:
            if error.code != "source_conditional_unconfirmed":
                raise
            snapshot = await reader.fetch(None)
        if snapshot.content is None and checkpoint is not None:
            verified = await run_in_threadpool(
                self._service.find_collection_checkpoint,
                principal,
                source_id,
                expected=checkpoint,
                **parameters,
            )
            if verified is not None:
                return verified[1]
            snapshot = await reader.fetch(None)
        if snapshot.content is None:
            raise HttpCollectionError("source_conditional_unconfirmed")
        result = await self._ingest(
            principal, source_id, binding, metadata, snapshot.content
        )
        try:
            await run_in_threadpool(
                self._service.save_collection_checkpoint,
                CollectionCheckpoint(
                    principal.tenant_id,
                    source_id,
                    reader.binding_fingerprint,
                    result[0].id,
                    snapshot.etag,
                    hashlib.sha256(snapshot.content).hexdigest(),
                    len(snapshot.content),
                ),
            )
        except Exception as error:  # noqa: BLE001 - intake committed before this optimization
            LOGGER.warning(
                "collection checkpoint not saved",
                extra={"error_type": type(error).__name__},
            )
        return result

    async def _ingest(self, principal, source_id, binding, metadata, content):
        return await run_in_threadpool(
            self._service.ingest_file,
            principal,
            source_id=source_id,
            document_key=collection_document_key(source_id),
            name=binding.name,
            content=content,
            content_type=binding.content_type,
            metadata=metadata,
            deduplicate=True,
        )
