"""Real parser/SQLite/API checks for original bytes, page citations and safe errors."""

import hashlib
import io
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    JobStatus,
    RawObject,
    SourceKind,
)
from agentic_rag.data_platform.parsing import (
    ParseLimits,
    ParsingError,
    StandardDocumentParser,
)
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteIndexPublisher,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


def pdf_bytes(texts: list[str], *, password: str | None = None) -> bytes:
    """Produce actual PDF text streams without adding a document-generation dependency."""
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {NameObject("/F1"): writer._add_object(font)}
                )
            }
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    if password:
        writer.encrypt(password)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


def raw_pdf(content: bytes) -> RawObject:
    return RawObject(
        "r",
        "t",
        "s",
        "report.pdf",
        "application/pdf",
        content,
        hashlib.sha256(content).hexdigest(),
    )


class FileParserTests(unittest.TestCase):
    def test_real_pdf_pages_and_utf8_text(self):
        parser = StandardDocumentParser()
        parsed = parser.parse(raw_pdf(pdf_bytes(["page one", "page two"])))
        self.assertEqual([page.page_number for page in parsed.sections], [1, 2])
        self.assertIn("page two", parsed.sections[1].text)
        raw = replace(
            raw_pdf(b"\xef\xbb\xbfhello"), content_type="text/plain; charset=utf-8"
        )
        self.assertEqual(parser.parse(raw).sections[0].text, "hello")
        with self.assertRaisesRegex(ParsingError, "UTF-8"):
            parser.parse(replace(raw, content=b"\xff\xff"))

    def test_real_encrypted_textless_and_corrupt_inputs_fail_safely(self):
        for content, expected in (
            (pdf_bytes(["secret"], password="private-password"), "Encrypted"),
            (pdf_bytes([""]), "OCR"),
            (b"%PDF-1.7\nprivate-document-contents", "invalid"),
        ):
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(ParsingError, expected) as caught:
                    StandardDocumentParser().parse(raw_pdf(content))
                self.assertNotIn("private", str(caught.exception))

    def test_limits_and_timeout_are_separate_and_bounded(self):
        content = pdf_bytes(["first", "second"])
        for limits, expected in (
            (ParseLimits(max_pages=1), "page limit"),
            (ParseLimits(max_chars=2), "character limit"),
            (ParseLimits(max_stream_bytes=2), "stream limit"),
            (ParseLimits(max_bytes=10), "byte limit"),
        ):
            with self.assertRaisesRegex(ParsingError, expected):
                StandardDocumentParser(limits).parse(raw_pdf(content))
        with (
            patch(
                "agentic_rag.data_platform.parsing.subprocess.run",
                side_effect=subprocess.TimeoutExpired("pdf", 0.1),
            ),
            self.assertRaisesRegex(ParsingError, "timed out"),
        ):
            StandardDocumentParser().parse(raw_pdf(content))
        for limits in (
            {"max_pages": 0},
            {"timeout_seconds": float("nan")},
            {"max_chars": True},
        ):
            with self.assertRaises(ValueError):
                ParseLimits(**limits)

    def test_type_and_signature_rejections_happen_before_parsing(self):
        for content, mime in (
            (b"text", "application/pdf"),
            (b"text", "application/msword"),
            (b"", "text/plain"),
        ):
            with patch("agentic_rag.data_platform.parsing.subprocess.run") as process:
                with self.assertRaises(ParsingError):
                    StandardDocumentParser().parse(
                        replace(raw_pdf(content), content_type=mime)
                    )
                process.assert_not_called()


class FileStorageTests(unittest.TestCase):
    def test_real_pdf_raw_preservation_cleaning_pages_restart_and_rebuild(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "platform.db")
            db = SQLiteDatabase(path)
            store = SQLiteDataPlatformStore(db)
            service = DataPlatformService(store, SQLiteIndexPublisher(db))
            owner = Principal("tenant-a", "owner")
            source = service.register_source(
                owner, name="Reports", kind=SourceKind.FILE
            )
            content = pdf_bytes(
                [
                    "Original page one with contact alice@example.com and a documented policy for the team.",
                    "Original page two: the annual revenue increased with measured evidence from the source report.",
                ]
            )
            version, job = service.ingest_file(
                owner,
                source_id=source.id,
                document_key="report",
                name="report.pdf",
                content=content,
                content_type="application/pdf",
                metadata={"parsing": {"parser": "forged"}},
            )
            published = service.process_document(owner, version.id, job)
            raw = store.get_raw_object(owner.tenant_id, published.raw_object_id)
            self.assertEqual(raw.content, content)
            self.assertEqual(raw.sha256, hashlib.sha256(content).hexdigest())
            self.assertNotIn("alice@example.com", published.cleaned_text)
            self.assertEqual(published.status, DocumentStatus.PUBLISHED)
            self.assertEqual(published.metadata["parsing"]["parser"], "pypdf-v1")
            chunks = store.list_chunks(owner.tenant_id, version.id)
            self.assertEqual({item.metadata["page_number"] for item in chunks}, {1, 2})
            self.assertEqual(
                [item.ordinal for item in chunks], list(range(len(chunks)))
            )
            for item in chunks:
                self.assertEqual(item.metadata["offset_basis"], "cleaned_page")
                self.assertNotIn("alice@example.com", item.text)
            event = service.get_lineage(owner, version.id)[-1]
            self.assertEqual(event.metadata["parsing"]["source_sha256"], raw.sha256)
            db.close()
            db = SQLiteDatabase(path)
            store = SQLiteDataPlatformStore(db)
            service = DataPlatformService(store, SQLiteIndexPublisher(db))
            try:
                self.assertEqual(
                    service.get_job(owner, job).status, JobStatus.SUCCEEDED
                )
                rebuilt, rebuilt_job = service.rebuild_document(owner, version.id)
                self.assertEqual(rebuilt.raw_object_id, raw.id)
                service.process_document(owner, rebuilt.id, rebuilt_job)
                self.assertEqual(
                    {
                        c.metadata["page_number"]
                        for c in store.list_chunks(owner.tenant_id, rebuilt.id)
                    },
                    {1, 2},
                )
                with self.assertRaises(PermissionError):
                    service.get_version(Principal("tenant-b", "outsider"), version.id)
            finally:
                db.close()

    def test_failed_parser_keeps_original_and_failed_job_without_chunks(self):
        db = SQLiteDatabase(":memory:")
        store = SQLiteDataPlatformStore(db)
        service = DataPlatformService(store, SQLiteIndexPublisher(db))
        owner = Principal("t", "u")
        source = service.register_source(owner, name="input", kind=SourceKind.FILE)
        try:
            content = b"%PDF-1.7\nprivate-corrupt-data"
            version, job = service.ingest_file(
                owner,
                source_id=source.id,
                document_key="invalid",
                name="bad.pdf",
                content=content,
                content_type="application/pdf",
            )
            with self.assertRaises(ParsingError):
                service.process_document(owner, version.id, job)
            self.assertEqual(service.get_job(owner, job).status, JobStatus.FAILED)
            self.assertNotIn("private", service.get_job(owner, job).error)
            self.assertEqual(
                service.get_version(owner, version.id).status, DocumentStatus.DRAFT
            )
            self.assertEqual(store.list_chunks(owner.tenant_id, version.id), [])
            self.assertEqual(
                store.get_raw_object(owner.tenant_id, version.raw_object_id).content,
                content,
            )
        finally:
            db.close()


class FileApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticated_upload_processing_status_and_cross_tenant_rejection(
        self,
    ):
        secret = "data-file-test-secret"
        app = create_app(
            AppSettings(
                database_path=":memory:", auth_mode="bearer", auth_secret=secret
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        owner = Principal("tenant-a", "owner")
        headers = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(owner)
        }
        other = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(
                Principal("tenant-b", "other")
            )
        }
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            source = (
                await client.post(
                    "/v1/data/sources",
                    headers=headers,
                    json={"name": "Files", "kind": "file"},
                )
            ).json()
            params = {
                "source_id": source["id"],
                "document_key": "file",
                "name": "file.txt",
            }
            self.assertEqual(
                (
                    await client.post(
                        "/v1/data/documents/file",
                        params=params,
                        content=b"data",
                        headers={"Content-Type": "text/plain"},
                    )
                ).status_code,
                401,
            )
            file_endpoint = "/v1/data/documents/file"
            file_headers = {**headers, "Content-Type": "text/plain"}
            content = b"actual raw document"
            result = await client.post(
                file_endpoint,
                params=params,
                content=content,
                headers=file_headers,
            )
            self.assertEqual(result.status_code, 202)
            version_id, job_id = result.json()["version"]["id"], result.json()["job_id"]
            self.assertEqual(
                (await client.get(f"/v1/data/jobs/{job_id}", headers=headers)).json()[
                    "status"
                ],
                "queued",
            )
            result = await client.post(
                f"/v1/data/documents/{version_id}/process",
                headers=headers,
                json={"job_id": job_id},
            )
            self.assertEqual(result.status_code, 200)
            version = (
                await client.get(f"/v1/data/documents/{version_id}", headers=headers)
            ).json()
            self.assertNotIn("cleaned_text", version)
            self.assertEqual(version["metadata"]["parsing"]["parser"], "utf8-v1")
            self.assertEqual(
                (await client.get(f"/v1/data/jobs/{job_id}", headers=headers)).json()[
                    "status"
                ],
                "succeeded",
            )
            opted_in = {**params, "deduplicate": "true"}
            result = await client.post(
                file_endpoint, params=opted_in, content=content, headers=file_headers
            )
            self.assertEqual(result.status_code, 202)
            matched = result.json()
            self.assertEqual(matched["version"]["id"], version_id)
            self.assertEqual(matched["version"]["status"], "published")
            self.assertEqual(matched["version"]["cleaned_text"], "")
            self.assertEqual(matched["job_id"], job_id)

            response = await client.post(
                file_endpoint,
                params=opted_in,
                content=content,
                headers={**other, "Content-Type": "text/plain"},
            )
            self.assertEqual(response.status_code, 403)

            for revision, options in enumerate(
                (params, {**params, "deduplicate": "false"}), start=2
            ):
                with self.subTest(options=options):
                    response = await client.post(
                        file_endpoint,
                        params=options,
                        content=content,
                        headers=file_headers,
                    )
                    self.assertEqual(response.status_code, 202)
                    self.assertEqual(response.json()["version"]["version"], revision)
                    self.assertNotEqual(response.json()["job_id"], job_id)

            response = await client.post(
                file_endpoint,
                params={**params, "deduplicate": "invalid"},
                content=content,
                headers=file_headers,
            )
            self.assertEqual(response.status_code, 422)
            for endpoint in (
                f"documents/{version_id}",
                f"jobs/{job_id}",
                f"documents/{version_id}/lineage",
            ):
                self.assertEqual(
                    (
                        await client.get("/v1/data/" + endpoint, headers=other)
                    ).status_code,
                    403,
                )
            response = await client.post(
                "/v1/data/documents/file",
                params=params,
                content=b"bad",
                headers={
                    **headers,
                    "Content-Type": "text/plain",
                    "Content-Length": str(ParseLimits().max_bytes + 1),
                },
            )
            self.assertEqual(response.status_code, 413)
            response = await client.post(
                "/v1/data/documents/file",
                params=params,
                content=b"bad",
                headers={**headers, "Content-Type": "application/pdf"},
            )
            self.assertEqual(response.status_code, 400)
