"""Bounded original-storage configuration, ownership and HTTP composition checks."""

import os
import unittest
from unittest.mock import Mock, patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.object_storage import (
    InMemoryObjectStore,
    ObjectStoreError,
    ObjectStoreUnsupportedError,
    S3ObjectStoreConfig,
)
from agentic_rag.data_platform.originals import OriginalUploadError
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings
from agentic_rag.runtime.originals import build_original_store


def s3_config():
    """Return synthetic configuration with recognizable nonproduction secrets."""
    return S3ObjectStoreConfig(
        "https://objects.invalid",
        "originals",
        "synthetic-access",
        "synthetic-secret",
        "test-region",
    )


class OriginalConfigurationTests(unittest.TestCase):
    def test_disabled_defaults_and_partial_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = AppSettings.from_env()
            self.assertIsNone(settings.original_s3)
            self.assertEqual(settings.original_grace_seconds, 3600)
            self.assertEqual(settings.original_recheck_seconds, 86400)
        for key in (
            "ENDPOINT",
            "BUCKET",
            "REGION",
            "ACCESS_KEY_ID",
            "SECRET_ACCESS_KEY",
        ):
            with (
                self.subTest(key=key),
                patch.dict(
                    os.environ,
                    {f"AGENTIC_RAG_ORIGINAL_S3_{key}": "private-value"},
                    clear=True,
                ),
            ):
                with self.assertRaises(ValueError) as raised:
                    AppSettings.from_env()
                self.assertNotIn("private-value", str(raised.exception))

    def test_complete_environment_and_secret_repr(self):
        values = {
            "ENDPOINT": "https://objects.invalid",
            "BUCKET": "originals",
            "REGION": "test-region",
            "ACCESS_KEY_ID": "synthetic-access",
            "SECRET_ACCESS_KEY": "synthetic-secret",
        }
        env = {f"AGENTIC_RAG_ORIGINAL_S3_{key}": value for key, value in values.items()}
        env["AGENTIC_RAG_ORIGINAL_GRACE_SECONDS"] = "12.5"
        env["AGENTIC_RAG_ORIGINAL_RECHECK_SECONDS"] = "27"
        with patch.dict(os.environ, env, clear=True):
            settings = AppSettings.from_env()
        self.assertEqual(settings.original_s3, s3_config())
        self.assertEqual(settings.original_grace_seconds, 12.5)
        self.assertEqual(settings.original_recheck_seconds, 27)
        for representation in (repr(settings), repr(settings.original_s3)):
            self.assertNotIn("synthetic-access", representation)
            self.assertNotIn("synthetic-secret", representation)

    def test_intervals_are_finite_positive(self):
        for field in ("original_grace_seconds", "original_recheck_seconds"):
            for value in (0, -1, float("nan"), float("inf"), -float("inf")):
                with (
                    self.subTest(field=field, value=value),
                    self.assertRaises(ValueError),
                ):
                    AppSettings(**{field: value}).validate()
            for value in ("nan", "inf", "0", "-1", "invalid"):
                with (
                    self.subTest(field=field, env=value),
                    patch.dict(
                        os.environ, {f"AGENTIC_RAG_{field.upper()}": value}, clear=True
                    ),
                    self.assertRaises(ValueError),
                ):
                    AppSettings.from_env()

    def test_builder_gate_failure_closes_owned_backend_before_database(self):
        backend = Mock()
        backend.verify_conditional_writes.side_effect = ObjectStoreUnsupportedError(
            "Conditional writes are unsupported"
        )
        with (
            patch("agentic_rag.runtime.originals.S3ObjectStore", return_value=backend),
            patch("agentic_rag.api.app.SQLiteDatabase") as database,
            patch("agentic_rag.api.app.RedisJobQueue") as queue,
            self.assertRaises(ObjectStoreUnsupportedError),
        ):
            create_app(AppSettings(original_s3=s3_config(), queue_url="redis://unused"))
        backend.verify_conditional_writes.assert_called_once_with()
        backend.close.assert_called_once_with()
        database.assert_not_called()
        queue.assert_not_called()

    def test_builder_transfers_ownership_on_success(self):
        backend = Mock()
        with patch("agentic_rag.runtime.originals.S3ObjectStore", return_value=backend):
            self.assertIs(build_original_store(s3_config()), backend)
        backend.verify_conditional_writes.assert_called_once_with()
        backend.close.assert_not_called()

    def test_injected_remote_gate_rejects_without_closing_external_backend(self):
        backend = Mock()
        backend.verify_conditional_writes.side_effect = ObjectStoreUnsupportedError(
            "Unsupported"
        )
        with (
            patch("agentic_rag.api.app.SQLiteDatabase") as database,
            self.assertRaises(ObjectStoreUnsupportedError),
        ):
            create_app(AppSettings(database_path=":memory:"), original_store=backend)
        backend.close.assert_not_called()
        database.assert_not_called()

    def test_later_startup_failure_closes_owned_original_store(self):
        backend = Mock()
        with (
            patch("agentic_rag.api.app.build_original_store", return_value=backend),
            patch("agentic_rag.api.app.SQLiteDatabase", side_effect=RuntimeError("DB")),
            self.assertRaises(RuntimeError),
        ):
            create_app(AppSettings(original_s3=s3_config()))
        backend.close.assert_called_once_with()


class OriginalCompositionTests(unittest.IsolatedAsyncioTestCase):
    async def test_owned_store_closes_at_lifespan_shutdown(self):
        backend = Mock()
        with patch("agentic_rag.api.app.build_original_store", return_value=backend):
            app = create_app(
                AppSettings(database_path=":memory:", original_s3=s3_config()),
                business_runtime=BusinessRuntime(CapabilityExecutor([])),
            )
        async with app.router.lifespan_context(app):
            backend.close.assert_not_called()
        backend.close.assert_called_once_with()

    async def test_safe_storage_errors_include_upload_identity_only_when_available(
        self,
    ):
        app = create_app(
            AppSettings(database_path=":memory:"),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )

        @app.get("/test/storage-error")
        def storage_error():
            raise ObjectStoreError("private-provider-details")

        @app.get("/test/upload-error")
        def upload_error():
            raise OriginalUploadError("raw-opaque-id")

        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            for route in ("storage", "upload"):
                response = await client.get(
                    f"/test/{route}-error", headers={"X-Request-ID": "safe-id"}
                )
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["request_id"], "safe-id")
                self.assertNotIn("private-provider-details", response.text)
                if route == "upload":
                    self.assertEqual(response.json()["upload_id"], "raw-opaque-id")
                else:
                    self.assertNotIn("upload_id", response.json())

    async def test_injected_memory_store_file_intake_and_processing(self):
        backend = InMemoryObjectStore()
        backend.close = Mock()
        secret = "synthetic-original-runtime-secret"
        principal = Principal("tenant-a", "owner")
        headers = {
            "Authorization": "Bearer "
            + HmacBearerAuthenticator(secret).create_token(principal),
        }
        app = create_app(
            AppSettings(
                database_path=":memory:",
                auth_mode="bearer",
                auth_secret=secret,
                original_grace_seconds=15,
                original_recheck_seconds=25,
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
            original_store=backend,
        )
        service = app.state.platform.data_service
        self.assertIs(service.originals.backend, backend)
        self.assertEqual(service.originals.grace_seconds, 15)
        self.assertEqual(service.originals.recheck_seconds, 25)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            source = await client.post(
                "/v1/data/sources",
                headers={**headers, "Content-Type": "application/json"},
                json={"name": "Files", "kind": "file"},
            )
            self.assertEqual(source.status_code, 201)
            response = await client.post(
                "/v1/data/documents/file",
                headers={**headers, "Content-Type": "text/plain"},
                params={
                    "source_id": source.json()["id"],
                    "document_key": "fixture",
                    "name": "fixture.txt",
                },
                content=b"Remote original bytes used for processing.",
            )
            self.assertEqual(response.status_code, 202, response.text)
            version = response.json()["version"]
            raw_id = version["raw_object_id"]
            self.assertEqual(
                service._store.get_raw_object(principal.tenant_id, raw_id).content, b""
            )
            self.assertEqual(
                service.originals.resolve(principal.tenant_id, raw_id).content,
                b"Remote original bytes used for processing.",
            )
            processed = await client.post(
                f"/v1/data/documents/{version['id']}/process",
                headers=headers,
                json={"job_id": response.json()["job_id"]},
            )
            self.assertEqual(processed.status_code, 200, processed.text)
            self.assertEqual(processed.json()["status"], "published")
            database = app.state.platform.database
            counts = {
                table: database.connection.execute(
                    f"SELECT COUNT(*) FROM {table}"
                ).fetchone()[0]
                for table in ("document_versions", "processing_jobs", "raw_objects")
            }
            with patch.object(
                backend, "put", side_effect=ObjectStoreError("private-put-details")
            ):
                failed = await client.post(
                    "/v1/data/documents/file",
                    headers={**headers, "Content-Type": "text/plain"},
                    params={
                        "source_id": source.json()["id"],
                        "document_key": "failed",
                        "name": "failed.txt",
                    },
                    content=b"Failed original PUT.",
                )
            self.assertEqual(failed.status_code, 503, failed.text)
            self.assertTrue(failed.json()["upload_id"])
            self.assertTrue(failed.json()["request_id"])
            self.assertNotIn("private-put-details", failed.text)
            upload = await client.get(
                f"/v1/data/uploads/{failed.json()['upload_id']}", headers=headers
            )
            self.assertEqual(upload.status_code, 200, upload.text)
            for table, count in counts.items():
                self.assertEqual(
                    database.connection.execute(
                        f"SELECT COUNT(*) FROM {table}"
                    ).fetchone()[0],
                    count,
                )
        backend.close.assert_not_called()
