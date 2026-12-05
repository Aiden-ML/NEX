"""Custom answer rules affect real runner gates and retain exact historical definitions."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from pydantic import ValidationError

from agentic_rag.agent.service import AgentExecution
from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import AgentResponse
from agentic_rag.evaluation.contracts import TraceRun
from agentic_rag.evaluation.rules import AnswerRule, score_answer_rules
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class AnswerRuleTests(unittest.TestCase):
    def score(self, kind, answer, terms=(), case_sensitive=True, status="success"):
        rule = {
            "id": "evalpreset_" + "a" * 32,
            "name": "fixture",
            "version": 1,
            "payload": {
                "kind": kind,
                "terms": list(terms),
                "case_sensitive": case_sensitive,
            },
        }
        trace = TraceRun(
            "trace", "org", "case", "target", "question", answer, status=status
        )
        results = score_answer_rules(trace, (rule,))
        return results[0].value if results else None

    def test_literal_casefold_exact_and_json_rules_have_explicit_boundaries(self):
        self.assertEqual(
            1, self.score("contains_all", "a.* Straße", ["a.*", "STRASSE"], False)
        )
        self.assertEqual(0, self.score("contains_all", "anything", ["a.*"]))
        self.assertEqual(0, self.score("excludes_all", "42 MARK", ["MARK"]))
        self.assertEqual(1, self.score("exact_text", "  42\n", ["42"]))
        self.assertEqual(0, self.score("exact_text", "42 detail", ["42"]))
        self.assertEqual(1, self.score("json_object", '{"nested":{"ok":true}}'))
        for answer in (
            "[]",
            '{"a":1,"a":2}',
            '{"a":{"b":1,"b":2}}',
            '{"a":NaN}',
            '{"a":1e999}',
            "```json\n{}\n```",
            "[" * 1500,
            "x" * 200001,
        ):
            with self.subTest(answer=answer[:40]):
                self.assertEqual(0, self.score("json_object", answer))
        self.assertIsNone(self.score("contains_all", "MARK", ["MARK"], status="error"))

    def test_invalid_or_executable_rule_definitions_are_rejected(self):
        for payload in (
            {"kind": "python", "terms": ["x"]},
            {"kind": "exact_text", "terms": ["a", "b"]},
            {"kind": "contains_all", "terms": [" "]},
            {"kind": "excludes_all", "terms": ["a", "a"]},
            {"kind": "json_object", "terms": ["a"]},
            {"kind": "contains_all", "terms": ["a"], "case_sensitive": "false"},
            {"kind": "contains_all", "terms": ["a"], "url": "https://invalid"},
            {"kind": "contains_all", "terms": ["a"] * 21},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                AnswerRule.model_validate(payload)


class EvaluationRuleApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ask = AsyncMock(
            return_value=AgentExecution("fixture", AgentResponse("42 MARK"), "success")
        )
        self.app = create_app(
            AppSettings(
                database_path=str(Path(folder.name) / "rules.db"),
                auth_mode="header",
                workspace_admins=frozenset({("org", "admin"), ("foreign", "admin")}),
            ),
            business_runtime=BusinessRuntime(
                CapabilityExecutor([]),
                agent=SimpleNamespace(ask=self.ask, model_id="fixture"),
            ),
        )
        self.addCleanup(self.app.state.platform.database.close)
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://test"
        )
        self.addAsyncCleanup(self.api.aclose)
        self.headers = {"X-Tenant-ID": "org", "X-User-ID": "admin"}
        self.base = "/v1/evaluations/presets"

    async def rule(self, version, term):
        response = await self.api.post(
            self.base + "/evaluator",
            headers=self.headers,
            json={
                "name": "Literal fixture",
                "version": version,
                "rule": {"kind": "excludes_all", "terms": [term]},
            },
        )
        self.assertEqual(201, response.status_code, response.text)
        return response.json()

    async def gate(self, rule, version):
        response = await self.api.post(
            self.base + "/gate",
            headers=self.headers,
            json={
                "name": "Rule gate",
                "version": version,
                "minimums": {f"custom:{rule['id']}": 1},
            },
        )
        self.assertEqual(201, response.status_code, response.text)
        return response.json()

    async def test_saved_rule_versions_score_the_runner_and_survive_disable_and_new_versions(
        self,
    ):
        old = await self.rule(1, "MARK")
        old_gate = await self.gate(old, 1)
        dataset = (
            await self.api.post(
                "/v1/evaluations/datasets",
                headers=self.headers,
                json={"name": "Rules fixture", "version": 1},
            )
        ).json()
        await self.api.post(
            f"/v1/evaluations/datasets/{dataset['id']}/cases",
            headers=self.headers,
            json={"prompt": "Output 42", "expected_answer": "42"},
        )
        path = f"/v1/evaluations/datasets/{dataset['id']}/execute"

        async def execute(gate):
            return await self.api.post(
                path,
                headers=self.headers,
                json={"target_version": "rules-proof", "gate_preset_id": gate["id"]},
            )

        failed = await execute(old_gate)
        self.assertEqual(201, failed.status_code, failed.text)
        self.assertFalse(failed.json()["passed"])
        fresh = await self.rule(2, "OTHER")
        fresh_gate = await self.gate(fresh, 2)
        passed = await execute(fresh_gate)
        self.assertEqual(201, passed.status_code, passed.text)
        self.assertTrue(passed.json()["passed"])
        await self.api.put(
            self.base + "/evaluator/" + old["id"],
            headers=self.headers,
            json={"enabled": False},
        )
        denied = await execute(old_gate)
        self.assertEqual(403, denied.status_code, denied.text)
        self.assertEqual(2, self.ask.await_count)
        results = await self.api.get(
            f"/v1/evaluations/runs/{failed.json()['id']}/results", headers=self.headers
        )
        result = results.json()[0]
        self.assertEqual("stored_snapshot", result["score_source"])
        metric = next(m for m in result["metrics"] if m["name"].startswith("custom:"))
        self.assertEqual(0, metric["value"])
        self.assertEqual(old["id"], metric["metadata"]["evaluator"]["id"])
        self.assertEqual(["MARK"], metric["metadata"]["evaluator"]["payload"]["terms"])
        # An imported old run remains readable after disabling the source rule.
        self.assertFalse(
            (
                await self.api.get(
                    f"/v1/evaluations/runs/{failed.json()['id']}", headers=self.headers
                )
            ).json()["passed"]
        )

    async def test_admin_tenant_and_definition_validation_prevent_invalid_gate_rules(
        self,
    ):
        rule = await self.rule(1, "MARK")
        foreign = {**self.headers, "X-Tenant-ID": "foreign"}
        response = await self.api.post(
            self.base + "/gate",
            headers=foreign,
            json={
                "name": "foreign",
                "version": 1,
                "minimums": {f"custom:{rule['id']}": 1},
            },
        )
        self.assertEqual(404, response.status_code, response.text)
        response = await self.api.post(
            self.base + "/evaluator",
            headers={**self.headers, "X-User-ID": "employee"},
            json={"name": "forbidden", "version": 1, "rule": {"kind": "json_object"}},
        )
        self.assertEqual(403, response.status_code, response.text)
        duplicate = await self.api.post(
            self.base + "/evaluator",
            headers=self.headers,
            json={
                "name": "Literal fixture",
                "version": 1,
                "rule": {"kind": "json_object"},
            },
        )
        self.assertEqual(400, duplicate.status_code, duplicate.text)
        invalid = await self.api.post(
            self.base + "/evaluator",
            headers=self.headers,
            json={
                "name": "invalid",
                "version": 1,
                "rule": {"kind": "contains_all", "terms": []},
            },
        )
        self.assertEqual(422, invalid.status_code, invalid.text)
