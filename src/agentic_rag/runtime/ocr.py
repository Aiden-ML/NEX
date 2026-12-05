"""Configure remote OCR for scanned PDF, standalone images and Office pictures."""

import os

from agentic_rag.data_platform.contracts import RawObject
from agentic_rag.data_platform.parsing import (
    OcrRequired,
    ParsedDocument,
    ParseLimits,
    StandardDocumentParser,
)
from agentic_rag.data_platform.remote_ocr import (
    OCR_TYPES,
    RemoteOCRConfig,
    RemoteOCRParser,
)


class OcrFallbackParser(StandardDocumentParser):
    """Extract native text locally and send only OCR inputs to the remote service."""

    def __init__(self, config: RemoteOCRConfig) -> None:
        self._ocr = RemoteOCRParser(config)
        super().__init__(image_ocr=self._ocr)

    def validate_input(self, content: bytes, content_type: str) -> str:
        """Check image signatures before publication, and retain standard PDF checks."""
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime != "application/pdf" and mime in OCR_TYPES:
            return self._ocr.validate_input(content, mime)
        return super().validate_input(content, content_type)

    def parse(self, raw: RawObject) -> ParsedDocument:
        """OCR standalone or embedded images, and PDFs with a textless page."""
        mime = self.validate_input(raw.content, raw.content_type)
        if mime != "application/pdf" and mime in OCR_TYPES:
            return self._ocr.parse(raw)
        try:
            return super().parse(raw)
        except OcrRequired:
            return self._ocr.parse(raw)


def ocr_from_env() -> RemoteOCRConfig | None:
    """Load an optional explicit HTTPS OCR endpoint and token as a pair."""
    endpoint = os.getenv("AGENTIC_RAG_OCR_URL", "")
    token = os.getenv("AGENTIC_RAG_OCR_API_KEY", "")
    if not endpoint and not token:
        return None
    if not endpoint or not token:
        raise ValueError("Remote OCR URL and API key must be configured together")
    try:
        timeout = float(os.getenv("AGENTIC_RAG_OCR_TIMEOUT_SECONDS", "60"))
    except ValueError:
        raise ValueError(
            "Remote OCR timeout must be a finite positive number"
        ) from None
    return RemoteOCRConfig(
        token,
        endpoint,
        os.getenv("AGENTIC_RAG_OCR_MODEL", "mistral-ocr-latest"),
        ParseLimits(timeout_seconds=timeout),
    )
