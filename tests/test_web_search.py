"""Engine credentials, real adapter contracts and mutable permission checks."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.web_search import WebSearch


class WebSearchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = SQLiteDatabase(Path(directory.name) / "search.db")
        self.addCleanup(self.db.close)
        self.admin, self.employee = (
            Principal("one", "admin"),
            Principal("one", "member"),
        )
        self.executor = CapabilityExecutor([])
        self.service = WebSearch(
            self.db,
            "synthetic-search-key",
            lambda principal: principal.user_id == "admin",
            lambda principal, user: user in {"member", "other"},
            self.executor,
        )
        self.engine = {
            "id": "search_" + "1" * 32,
            "name": "Fixture engine",
            "provider": "brave",
            "endpoint": "https://api.search.brave.com/res/v1/web/search",
            "enabled": True,
            "recipients": ["member"],
            "api_key": "fixture-secret-not-public",
        }

    def transport(self, handler):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return patch(
            "agentic_rag.runtime.web_search.httpx.AsyncClient", return_value=client
        )

    async def test_key_is_encrypted_and_member_search_returns_only_actual_valid_results(
        self,
    ):
        saved = self.service.save(self.admin, 0, [self.engine], self.engine["id"])
        self.assertNotIn("fixture-secret-not-public", str(saved))
        self.assertNotIn(
            "fixture-secret-not-public",
            str(self.db.fetch_one("SELECT configuration FROM workspace_web_search")[0]),
        )
        seen = []

        def provider(request):
            seen.append(request)
            return httpx.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {
                                "url": "https://example.test/source",
                                "title": "Actual fixture",
                                "description": "Provider supplied snippet",
                            },
                            {
                                "url": "javascript:invalid",
                                "title": "Skip",
                                "description": "Skip",
                            },
                        ]
                    }
                },
            )

        with self.transport(provider):
            result = await self.executor.execute(
                "web_search", {"query": "fixture question"}, self.employee
            )
        self.assertEqual("Provider supplied snippet", result.output.evidence[0].content)
        self.assertEqual(1, len(result.output.evidence))
        self.assertEqual(
            "fixture-secret-not-public", seen[0].headers["X-Subscription-Token"]
        )
        self.assertEqual("fixture question", seen[0].url.params["q"])
        for caller in (Principal("two", "member"), Principal("one", "other")):
            with self.assertRaises(CapabilityError):
                await self.service.search(caller, "fixture")
        with self.assertRaises(PermissionError):
            self.service.configuration(self.employee)
        public_engine = {
            key: value
            for key, value in saved["engines"][0].items()
            if key != "has_api_key"
        }
        updated = self.service.save(self.admin, 1, [public_engine], self.engine["id"])
        self.assertTrue(updated["engines"][0]["has_api_key"])
        with self.assertRaises(ValueError):
            self.service.save(self.admin, 1, [self.engine], self.engine["id"])

    async def test_revocation_during_provider_call_blocks_output_and_disabling_removes_tool(
        self,
    ):
        self.service.save(self.admin, 0, [self.engine], self.engine["id"])

        def provider(_):
            self.service.save(
                self.admin, 1, [{**self.engine, "recipients": []}], self.engine["id"]
            )
            return httpx.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {
                                "url": "https://example.test/source",
                                "title": "Fixture",
                                "description": "Protected output",
                            }
                        ]
                    }
                },
            )

        with self.transport(provider), self.assertRaises(CapabilityError) as failure:
            await self.service.search(self.employee, "fixture")
        self.assertEqual("access_denied", failure.exception.code)
        self.service.save(self.admin, 2, [{**self.engine, "enabled": False}], None)
        self.assertEqual((), self.executor.registrations())

    async def test_unexpected_response_and_http_failure_never_fabricate_success(self):
        searx = {
            **self.engine,
            "provider": "searxng",
            "endpoint": "http://127.0.0.1:55440/search",
            "api_key": None,
        }
        self.service.save(self.admin, 0, [searx], searx["id"])
        for response in (
            httpx.Response(403, text="private-provider-body"),
            httpx.Response(200, json={"unexpected": []}),
            httpx.Response(200, text="not json"),
        ):
            with (
                self.transport(lambda _, response=response: response),
                self.assertRaises(CapabilityError) as failure,
            ):
                await self.service.search(self.admin, "fixture")
            self.assertNotIn("private-provider-body", str(failure.exception))
        with self.assertRaises(ValueError):
            self.service.save(
                self.admin,
                1,
                [{**self.engine, "endpoint": "https://other.test/search"}],
                self.engine["id"],
            )
