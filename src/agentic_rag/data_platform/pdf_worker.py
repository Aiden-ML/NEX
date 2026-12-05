"""One-shot PDF text extractor; invoked only by StandardDocumentParser.

Reads PDF bytes on stdin and writes bounded JSON text sections or a safe error
code. The parent owns the timeout and process termination. No files, models,
OCR, attachments, external URLs or document scripts are executed.
"""

import io
import json
import logging
import sys


def extract(content: bytes, max_pages: int, max_chars: int, max_stream: int) -> dict:
    """Read physical pages; reject any textless page rather than silently omit it."""

    from pypdf import Configuration, PdfReader

    # Independent one-shot process: no shared parser settings are mutated.
    Configuration.zlib_maximum_output_length = max_stream
    Configuration.maximum_declared_stream_length = max_stream
    Configuration.array_based_stream_maximum_output_length = max_stream
    Configuration.lzw_maximum_output_length = max_stream
    Configuration.run_length_maximum_output_length = max_stream
    Configuration.brotli_maximum_output_length = max_stream
    reader = PdfReader(io.BytesIO(content), strict=True)
    if reader.is_encrypted:
        return {"error": "encrypted"}
    if not 0 < len(reader.pages) <= max_pages:
        return {"error": "pages"}
    sections = []
    total_chars = 0
    for ordinal, page in enumerate(reader.pages, 1):
        streams = page.get_contents()
        if streams is not None and len(streams.get_data()) > max_stream:
            return {"error": "stream"}
        text = page.extract_text() or ""
        if not text.strip():
            return {"error": "ocr_required"}
        total_chars += len(text)
        if total_chars > max_chars:
            return {"error": "characters"}
        sections.append({"text": text, "page_number": ordinal})
    return {"sections": sections}


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        payload = extract(
            sys.stdin.buffer.read(), *(int(value) for value in sys.argv[1:4])
        )
    except Exception:  # noqa: BLE001 - document contents and parser errors are private
        payload = {"error": "invalid"}
    sys.stdout.buffer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
