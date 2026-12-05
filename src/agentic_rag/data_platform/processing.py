"""Cleaning, standardization, chunking and index publication boundaries."""

from collections.abc import Iterable
from typing import Protocol

from agentic_rag.data_platform.cleaning import (
    CleaningResult,
    StandardTextCleaner,
)
from agentic_rag.data_platform.contracts import Chunk, DocumentVersion, new_id

__all__ = [
    "Chunk",
    "CleaningResult",
    "DocumentVersion",
    "InMemoryIndexPublisher",
    "IndexPublisher",
    "Iterable",
    "Protocol",
    "StandardTextCleaner",
    "TextChunker",
    "TextCleaner",
    "new_id",
]


class TextCleaner(Protocol):
    """Normalize input without overwriting originals; reject content through CleaningError."""

    def clean(self, text: str) -> CleaningResult:
        """Return cleaned text and a safe report, or raise CleaningError on rejection."""
        ...


class TextChunker:
    """Split normalized text into bounded overlapping index chunks."""

    def __init__(self, *, max_chars: int = 1200, overlap_chars: int = 120) -> None:
        if max_chars <= 0 or overlap_chars < 0 or overlap_chars >= max_chars:
            raise ValueError("overlap must be non-negative and smaller than max_chars")
        self._max_chars = max_chars
        self._overlap_chars = overlap_chars

    def chunk(self, version: DocumentVersion) -> list[Chunk]:
        text = version.cleaned_text
        if not text:
            return []
        chunks: list[Chunk] = []
        start = 0
        ordinal = 0
        while start < len(text):
            end = min(start + self._max_chars, len(text))
            chunk_text = text[start:end].strip()
            if chunk_text:
                chunks.append(
                    Chunk(
                        id=new_id("chunk"),
                        tenant_id=version.tenant_id,
                        document_version_id=version.id,
                        ordinal=ordinal,
                        text=chunk_text,
                        metadata={
                            "document_key": version.document_key,
                            "version": version.version,
                            "start": start,
                            "end": end,
                        },
                    )
                )
                ordinal += 1
            if end == len(text):
                break
            start = end - self._overlap_chars
        return chunks


class IndexPublisher(Protocol):
    """Index lifecycle boundary used by the processing service."""

    def publish(
        self, tenant_id: str, version: DocumentVersion, chunks: Iterable[Chunk]
    ) -> None: ...

    def delete(self, tenant_id: str, version: DocumentVersion) -> None: ...


class InMemoryIndexPublisher:
    """Inspectable publisher used until the production index API is selected."""

    def __init__(self) -> None:
        self.published: dict[str, list[Chunk]] = {}
        self.deleted: list[str] = []

    def publish(
        self, tenant_id: str, version: DocumentVersion, chunks: Iterable[Chunk]
    ) -> None:
        if tenant_id != version.tenant_id:
            raise PermissionError("cannot publish another tenant's version")
        self.published[version.id] = list(chunks)

    def delete(self, tenant_id: str, version: DocumentVersion) -> None:
        if tenant_id != version.tenant_id:
            raise PermissionError("cannot delete another tenant's version")
        self.published.pop(version.id, None)
        self.deleted.append(version.id)
