"""Deployment parsing, API composition ownership and safe upstream failures."""

import os
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.data_platform.remote_cleaning import (
    RemoteCleaningConfig,
    RemoteCleaningError,
)
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class CleaningRuntimeTests(unittest.TestCase):
    def test_default_disabled_and_complete_environment_keeps_secret_private(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(AppSettings.from_env().remote_cleaning)
        values = {
            "AGENTIC_RAG_CLEANING_URL": "http://internal:8001/v1/clean",
            "AGENTIC_RAG_CLEANING_TOKEN": "synthetic-deployment-token",
            "AGENTIC_RAG_CLEANING_TIMEOUT_SECONDS": "12.5",
        }
        with patch.dict(os.environ, values, clear=True):
            settings = AppSettings.from_env()
        self.assertEqual(settings.remote_cleaning.timeout_seconds, 12.5)
        self.assertNotIn(values["AGENTIC_RAG_CLEANING_TOKEN"], repr(settings))
        self.assertNotIn(values["AGENTIC_RAG_CLEANING_URL"], repr(settings))

    def test_partial_settings_and_invalid_timeout_fail_without_values(self):
        for values in (
            {"AGENTIC_RAG_CLEANING_URL": "http://private/v1/clean"},
            {"AGENTIC_RAG_CLEANING_TOKEN": "private-token"},
            {
                "AGENTIC_RAG_CLEANING_URL": "http://private/v1/clean",
                "AGENTIC_RAG_CLEANING_TOKEN": "private-token",
                "AGENTIC_RAG_CLEANING_TIMEOUT_SECONDS": "private-value",
            },
        ):
            with (
                self.subTest(keys=list(values)),
                patch.dict(os.environ, values, clear=True),
                self.assertRaises(ValueError) as error,
            ):
                AppSettings.from_env()
            self.assertNotIn("private", str(error.exception))

    def test_owned_http_client_closed_on_lifespan_or_later_startup_error(self):
        config = RemoteCleaningConfig("http://internal/v1/clean", "synthetic-token")
        cleaner = Mock()
        with patch("agentic_rag.api.app.DataJuicerTextCleaner", return_value=cleaner):
            app = create_app(
                AppSettings(database_path=":memory:", remote_cleaning=config),
                business_runtime=BusinessRuntime(CapabilityExecutor([])),
            )
            # Governance wraps the same owned transport; shutdown must still close it once.
            self.assertIs(app.state.platform.data_service._cleaner.base, cleaner)
            with TestClient(app):
                cleaner.close.assert_not_called()
            cleaner.close.assert_called_once()
        cleaner.reset_mock()
        with (
            patch("agentic_rag.api.app.DataJuicerTextCleaner", return_value=cleaner),
            patch(
                "agentic_rag.api.app.SQLiteDatabase",
                side_effect=RuntimeError("startup"),
            ),
            self.assertRaises(RuntimeError),
        ):
            create_app(AppSettings(remote_cleaning=config))
        cleaner.close.assert_called_once()

    def test_remote_failure_is_503_with_safe_request_id(self):
        app = create_app(
            AppSettings(database_path=":memory:"),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )

        @app.get("/test/remote-cleaning")
        def failure():
            raise RemoteCleaningError("request", "transport_failure")

        with TestClient(app) as client:
            response = client.get(
                "/test/remote-cleaning",
                headers={"X-Request-ID": "safe-verification-id"},
            )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(
                response.json(),
                {
                    "error": "Remote cleaning is unavailable",
                    "request_id": "safe-verification-id",
                },
            )

    def test_processing_outage_is_503_failed_job_not_rejected_quality(self):
        app = create_app(
            AppSettings(database_path=":memory:"),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        service = app.state.platform.data_service
        owner = Principal("tenant", "owner")
        source = service.register_source(owner, name="Outage", kind=SourceKind.FILE)
        version, job = service.ingest_text(
            owner,
            source_id=source.id,
            document_key="outage",
            name="outage",
            text="Financial context before remote preprocessing.",
        )
        cleaner = Mock()
        cleaner.clean.side_effect = RemoteCleaningError("request", "transport_failure")
        service._lifecycle.cleaner = cleaner
        with TestClient(app) as client:
            response = client.post(
                f"/v1/data/documents/{version.id}/process",
                headers={"X-Tenant-ID": "tenant", "X-User-ID": "owner"},
                json={"job_id": job},
            )
            self.assertEqual(response.status_code, 503)
            self.assertEqual(service.get_job(owner, job).status, "failed")
            self.assertEqual(service.get_version(owner, version.id).cleaning_report, {})
            self.assertEqual(
                [item.event_type for item in service.get_lineage(owner, version.id)],
                ["ingested"],
            )
