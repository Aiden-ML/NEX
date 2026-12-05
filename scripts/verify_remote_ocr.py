"""Run live OCR acceptance through authenticated file intake and processing.

The supplied HTTPS OCR service receives only synthetic documents. This verifier
requires Pillow for fixture generation. OCR credentials are read from the
environment or an interactive masked prompt. The platform uses a disposable SQL
catalog and publishes no documents to an external index.
"""

import argparse
import getpass
import io
import json
import os
import secrets
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook
from openpyxl.drawing.image import Image as SpreadsheetImage
from PIL import Image, ImageDraw, ImageFont

from agentic_rag.api.app import create_app
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.parsing import DOCX_TYPE, XLSX_TYPE, ParseLimits
from agentic_rag.data_platform.remote_ocr import RemoteOCRConfig
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.config import AppSettings

EMAIL = "depot@example.invalid"


class AcceptanceError(Exception):
    """Carry a fixed error code with no provider response or OCR output."""


def _raster(lines):
    image = Image.new("RGB", (1000, 440), "white")
    font = ImageFont.load_default(size=47)
    ImageDraw.Draw(image).multiline_text((48, 70), lines, fill="black", font=font)
    return image


def _bytes(image, format_name, **kwargs):
    with io.BytesIO() as output:
        image.save(output, format_name, **kwargs)
        return output.getvalue()


def _fixtures():
    cover = _raster("Quarterly audit\nRecycled glass containers")
    material = _raster(
        "Quarterly reserve audit\n"
        "Copper reserves: 9146 tonnes\n"
        "Inventory was independently counted.\n"
        f"Email: {EMAIL}"
    )
    pdf = _bytes(cover, "PDF", save_all=True, append_images=[material])
    png = _bytes(material, "PNG")
    jpeg = _bytes(material, "JPEG", quality=95)
    word = Document()
    word.add_paragraph("Synthetic office report")
    word.add_picture(io.BytesIO(png))
    workbook = Workbook()
    workbook.active["A1"] = "Synthetic data worksheet"
    workbook.active.add_image(SpreadsheetImage(io.BytesIO(jpeg)), "C4")
    with io.BytesIO() as word_bytes, io.BytesIO() as workbook_bytes:
        word.save(word_bytes)
        workbook.save(workbook_bytes)
        return {
            "scanned_pdf": ("application/pdf", "reserve.pdf", pdf),
            "standalone_png": ("image/png", "reserve.png", png),
            "word_picture": (DOCX_TYPE, "reserve.docx", word_bytes.getvalue()),
            "excel_picture": (XLSX_TYPE, "reserve.xlsx", workbook_bytes.getvalue()),
        }


def _authorized_processing(client, source, headers, kind, fixture):
    mime, name, raw = fixture
    response = client.post(
        "/v1/data/documents/file",
        params={"source_id": source, "name": name, "document_key": kind},
        headers={**headers, "Content-Type": mime},
        content=raw,
    )
    if response.status_code != 202:
        raise AcceptanceError(f"{kind}_intake_http_{response.status_code}")
    created = response.json()
    version_id = created["version"]["id"]
    processed = client.post(
        f"/v1/data/documents/{version_id}/process",
        headers=headers,
        json={"job_id": created["job_id"]},
    )
    if processed.status_code != 200:
        raise AcceptanceError(f"{kind}_processing_http_{processed.status_code}")
    return created["version"], processed.json()


def _recognized(chunks, kind):
    for chunk in chunks:
        if "9146" not in chunk.text or "[REDACTED_EMAIL]" not in chunk.text:
            continue
        metadata = chunk.metadata
        locator = metadata.get("source_locator", {})
        if kind == "scanned_pdf":
            return metadata.get("page_number") == 2
        if kind == "standalone_png":
            return locator.get("image_number") == 1
        if kind == "word_picture":
            return (
                locator.get("part") == "word/document.xml"
                and locator.get("paragraph") == 2
            )
        if kind == "excel_picture":
            return locator.get("anchor_cell") == "C4"
    return False


def verify(config, report):
    """Verify OCR text and location after ordinary parsing, cleaning and publish."""
    secret = secrets.token_hex(32)
    principal = Principal("ocr-acceptance", "owner")
    auth = HmacBearerAuthenticator(secret)
    headers = {"Authorization": "Bearer " + auth.create_token(principal)}
    with TemporaryDirectory(prefix="ocr-acceptance-") as temp:
        settings = AppSettings(
            database_path=str(Path(temp) / "orders.sqlite3"),
            auth_mode="bearer",
            auth_secret=secret,
            remote_ocr=config,
        )
        app = create_app(settings)
        with TestClient(app) as client:
            response = client.post(
                "/v1/data/sources",
                headers=headers,
                json={"name": "Synthetic OCR fixture", "kind": "file"},
            )
            if response.status_code != 201:
                raise AcceptanceError("register_source_failed")
            source = response.json()["id"]
            service = app.state.platform.data_service
            for kind, fixture in _fixtures().items():
                created, published = _authorized_processing(
                    client, source, headers, kind, fixture
                )
                original = service.originals.resolve(
                    principal.tenant_id, created["raw_object_id"]
                )
                chunks = service._store.list_chunks(principal.tenant_id, created["id"])
                checks = report["formats"][kind] = {
                    "original_bytes_preserved": original.content == fixture[2],
                    "published": published["status"] == "published",
                    "recognized_and_cited_at_expected_location": _recognized(
                        chunks, kind
                    ),
                    "original_email_absent_from_chunks": all(
                        EMAIL not in chunk.text for chunk in chunks
                    ),
                    "ocr_recorded_in_parser_provenance": "-ocr-v1"
                    in published["metadata"]["parsing"]["parser"],
                }
                if kind == "scanned_pdf":
                    checks["both_physical_pages_preserved"] = {
                        chunk.metadata.get("page_number") for chunk in chunks
                    } == {1, 2}


def main():
    """Read an approved endpoint and emit only assertion results."""
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--url", required=True)
    cli.add_argument("--model", default="mistral-ocr-latest")
    args = cli.parse_args()
    report = {"formats": {}}
    try:
        key = os.getenv("AGENTIC_RAG_OCR_API_KEY") or getpass.getpass(
            "Remote OCR API key (hidden): "
        )
        verify(
            RemoteOCRConfig(key, args.url, args.model, ParseLimits(timeout_seconds=90)),
            report,
        )
    except Exception as error:  # noqa: BLE001 - provider text and credentials stay private
        report["error"] = (
            str(error) if isinstance(error, AcceptanceError) else type(error).__name__
        )
    report["passed"] = (
        "error" not in report
        and len(report["formats"]) == 4
        and all(all(checks.values()) for checks in report["formats"].values())
    )
    print(json.dumps(report), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
