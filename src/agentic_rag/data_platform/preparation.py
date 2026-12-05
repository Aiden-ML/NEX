"""Prepare parsed sections for indexing while retaining source page provenance."""

from dataclasses import replace

from agentic_rag.data_platform.cleaning import (
    CleaningDependencyError,
    CleaningError,
    CleaningResult,
)
from agentic_rag.data_platform.contracts import Chunk, DocumentVersion, RawObject
from agentic_rag.data_platform.parsing import DocumentParser
from agentic_rag.data_platform.processing import TextChunker, TextCleaner


def _table_header_end(text: str, header_rows: object) -> int:
    """Find the end of repeated header lines once per cleaned section."""
    if type(header_rows) is not int or header_rows < 1:
        return 0
    lines = text.splitlines(keepends=True)
    return (
        sum(len(line) for line in lines[:header_rows])
        if len(lines) > header_rows
        else 0
    )


def _table_header_prefix(text: str, chunk: Chunk, header_end: int) -> int:
    """Measure only repeated header characters in this cleaned, possibly overlapping chunk.

    The prefix remains citable source context, but must not count again as body
    terms in BM25. Unknown/custom chunk offsets retain their original ranking.
    """
    if not header_end:
        return 0
    start, end = chunk.metadata.get("start"), chunk.metadata.get("end")
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end <= len(text)
        or start >= header_end
    ):
        return 0
    span = text[start:end]
    if span.strip() != chunk.text:
        return 0
    leading = len(span) - len(span.lstrip())
    return min(len(chunk.text), max(0, header_end - start - leading))


def prepare_document(
    version: DocumentVersion,
    raw: RawObject,
    parser: DocumentParser,
    cleaner: TextCleaner,
    chunker: TextChunker,
) -> tuple[DocumentVersion, list[Chunk]]:
    """Parse before cleaning, then chunk each cleaned page independently.

    Page and character offsets refer to their cleaned section, never a guessed
    position in the source PDF. Any parse/quality failure aborts before publish.
    Custom legacy string cleaners remain supported with unknown quality status.
    Quality rejection carries completed section counts and the failed section's
    one-based number/page, without retaining parsed or partially cleaned text.
    """

    parsed = parser.parse(raw)
    texts = []
    reports = []
    chunks = []
    for section_number, section in enumerate(parsed.sections, start=1):
        provenance = {
            "section_number": section_number,
            "page_number": section.page_number,
            "source_locator": dict(section.source_locator),
        }
        try:
            cleaned = cleaner.clean(section.text)
        except CleaningDependencyError:
            # Transport/protocol failure is retryable infrastructure failure,
            # not evidence that the source content failed the quality policy.
            raise
        except CleaningError as exc:
            failed = (
                exc.report.as_dict()
                if exc.report is not None
                else {"policy_version": "custom", "status": "rejected"}
            )
            reports.append({**failed, **provenance})
            raise CleaningError(
                "Cleaning quality gate rejected a parsed section",
                report=exc.report,
                document_report={
                    "policy_version": "per-section-v1",
                    "status": "rejected",
                    "section_count": len(parsed.sections),
                    "failed_section_number": section_number,
                    "failed_page_number": section.page_number,
                    "failed_source_locator": dict(section.source_locator),
                    "sections": reports,
                },
            ) from None
        if isinstance(cleaned, CleaningResult):
            text, report = cleaned.text, cleaned.report.as_dict()
        else:
            text, report = (
                str(cleaned),
                {"policy_version": "custom", "status": "unknown"},
            )
        texts.append(text)
        reports.append({**report, **provenance})
        header_end = _table_header_end(
            text, section.source_locator.get("table_header_rows")
        )
        for chunk in chunker.chunk(replace(version, cleaned_text=text)):
            metadata = dict(chunk.metadata)
            header_prefix = _table_header_prefix(text, chunk, header_end)
            if header_prefix:
                metadata["table_header_prefix_chars"] = header_prefix
            if section.source_locator:
                metadata.update(
                    source_locator=dict(section.source_locator),
                    offset_basis="cleaned_section",
                )
            if section.page_number is not None:
                metadata.update(
                    page_number=section.page_number,
                    page_reference_source="pdf_parser"
                    if parsed.parser == "pypdf-v1"
                    else parsed.parser,
                    offset_basis="cleaned_page",
                )
            chunks.append(replace(chunk, ordinal=len(chunks), metadata=metadata))
    report = (
        reports[0]
        if len(reports) == 1
        else {
            "policy_version": "per-section-v1",
            "status": "passed"
            if all(item.get("status") == "passed" for item in reports)
            else "unknown",
            "sections": reports,
        }
    )
    prepared = replace(
        version,
        cleaned_text="\n\n".join(texts),
        cleaning_report=report,
        metadata={
            **version.metadata,
            "parsing": {
                "parser": parsed.parser,
                "section_count": len(parsed.sections),
                "source_sha256": raw.sha256,
            },
        },
    )
    return prepared, chunks
