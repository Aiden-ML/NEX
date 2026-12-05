"""Exercise signed organization sessions and tenant-scoped account operations."""

import os
import re
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.organization_accounts import OrganizationAccountStore
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

REGISTER = "/v1/auth/organizations"
LOGIN = "/v1/auth/login"
LOGOUT = "/v1/auth/session"
ACCOUNTS = "/v1/workspace/accounts"
SESSION = "/v1/session"
_TEST_SECRET = "signed-organization-accounts-test-only"
_TEST_PASSWORD = "a test account password"
_TEST_DSN = os.getenv("NEX_DATABASE_TEST_DSN")


class OrganizationAccountTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database_path = str(Path(directory.name) / "accounts.db")

    @asynccontextmanager
    async def client(
        self,
        *,
        bearer=True,
        database_url=None,
        legacy_admins=frozenset({("legacy-team", "legacy-admin")}),
    ):
        app = create_app(
            AppSettings(
                database_path=self.database_path,
                database_url=database_url,
                auth_mode="bearer" if bearer else "header",
                auth_secret=_TEST_SECRET if bearer else None,
                workspace_admins=legacy_admins,
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            yield client

    async def register(self, client, organization):
        response = await client.post(
            REGISTER,
            json={
                "organization": organization,
                "organization_name": "Demo Organization",
                "username": "Owner",
                "password": _TEST_PASSWORD,
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        return {"Authorization": f"Bearer {response.json()['token']}"}

    async def test_organizations_and_members_are_isolated(self):
        async with self.client() as api:
            first = await self.register(api, "legacy-team")
            second = await self.register(api, "second-team")
            owner = (await api.get(SESSION, headers=first)).json()
            other_owner = (await api.get(SESSION, headers=second)).json()
            self.assertEqual(owner["role"], "admin")
            self.assertEqual(other_owner["role"], "admin")
            self.assertEqual(owner["organization_slug"], "legacy-team")
            self.assertEqual(owner["username"], "owner")
            self.assertNotEqual(owner["tenant_id"], "legacy-team")
            self.assertNotEqual(owner["tenant_id"], other_owner["tenant_id"])

            member_input = {"username": "Analyst", "password": _TEST_PASSWORD}
            self.assertEqual((await api.get(ACCOUNTS)).status_code, 401)
            self.assertEqual(
                (await api.post(ACCOUNTS, json=member_input)).status_code, 401
            )
            provisioned = await api.post(ACCOUNTS, json=member_input, headers=first)
            self.assertEqual(provisioned.status_code, 201, provisioned.text)
            member = provisioned.json()
            self.assertEqual(set(member), {"id", "username", "role"})
            self.assertEqual(member["role"], "member")
            accounts_page = await api.get(ACCOUNTS, params={"limit": 1}, headers=first)
            self.assertEqual(accounts_page.status_code, 200, accounts_page.text)
            self.assertEqual(accounts_page.json(), [member])
            accounts_page = await api.get(
                ACCOUNTS, params={"limit": 1, "offset": 1}, headers=first
            )
            self.assertEqual(accounts_page.status_code, 200, accounts_page.text)
            self.assertEqual(
                accounts_page.json(),
                [{"id": owner["user_id"], "username": "owner", "role": "admin"}],
            )
            self.assertEqual(
                (
                    await api.post(ACCOUNTS, json=member_input, headers=first)
                ).status_code,
                409,
            )
            self.assertEqual(
                (await api.get(ACCOUNTS, headers=second)).json(),
                [{"id": other_owner["user_id"], "username": "owner", "role": "admin"}],
            )
            self.assertEqual(
                (
                    await api.post(
                        LOGIN, json={**member_input, "organization": "second-team"}
                    )
                ).status_code,
                401,
            )
            payload = {**member_input, "organization": "LEGACY-TEAM"}
            verified = await api.post(LOGIN, json=payload)
            self.assertEqual(verified.status_code, 200, verified.text)
            credential = {"Authorization": f"Bearer {verified.json()['token']}"}
            member_session = (await api.get(SESSION, headers=credential)).json()
            self.assertEqual(member_session["user_id"], member["id"])
            self.assertEqual(member_session["tenant_id"], owner["tenant_id"])
            self.assertEqual(member_session["role"], "member")
            for path in (
                ACCOUNTS,
                "/v1/workspace/admin/data",
                "/v1/evaluations/runs",
                "/v1/workspace/access/roles",
            ):
                self.assertEqual(
                    (await api.get(path, headers=credential)).status_code, 403
                )
                self.assertEqual((await api.get(path, headers=first)).status_code, 200)
            self.assertEqual(
                (
                    await api.post(ACCOUNTS, json=member_input, headers=credential)
                ).status_code,
                403,
            )
            self.assertEqual(
                (
                    await api.post(
                        ACCOUNTS, json={**member_input, "role": "admin"}, headers=first
                    )
                ).status_code,
                422,
            )

    async def test_managed_evaluation_and_governance_routes_require_administrator(self):
        evaluations = "/v1/evaluations"
        governance = "/v1/workspace/admin/data/governance"
        async with self.client(legacy_admins=frozenset()) as api:
            admin = await self.register(api, "evaluation-team")
            other_admin = await self.register(api, "another-team")
            account = {"username": "analyst", "password": _TEST_PASSWORD}
            created = await api.post(ACCOUNTS, headers=admin, json=account)
            self.assertEqual(created.status_code, 201, created.text)
            login = await api.post(
                LOGIN, json={**account, "organization": "evaluation-team"}
            )
            self.assertEqual(login.status_code, 200, login.text)
            member = {"Authorization": f"Bearer {login.json()['token']}"}

            openapi = await api.get("/openapi.json")
            self.assertEqual(openapi.status_code, 200, openapi.text)
            paths = openapi.json()["paths"]
            self.assertIn(f"{evaluations}/tasks/{{task_id}}/ci-trigger", paths)
            self.assertIn(f"{governance}/access-events", paths)
            for template, operations in paths.items():
                if not (
                    template.startswith((evaluations + "/", governance + "/"))
                    or template in {governance, "/v1/workspace/admin/evaluations"}
                ):
                    continue
                path = re.sub(r"\{[^}]+\}", "managed-tenant-fixture", template)
                for method in operations:
                    payload = {}
                    if path == governance and method == "put":
                        payload = {
                            "revision": 0,
                            "mask_credentials": True,
                            "mask_bank": False,
                        }
                    for headers, expected in ((None, 401), (member, 403)):
                        with self.subTest(
                            method=method, path=template, status=expected
                        ):
                            result = await api.request(
                                method, path, headers=headers, json=payload
                            )
                            self.assertEqual(result.status_code, expected, result.text)

            dataset = await api.post(
                f"{evaluations}/datasets",
                headers=admin,
                json={"name": "Fixture", "version": 1},
            )
            self.assertEqual(dataset.status_code, 201, dataset.text)
            dataset_id = dataset.json()["id"]
            cases = f"{evaluations}/datasets/{dataset_id}/cases"
            for headers, expected in ((admin, 200), (other_admin, 403)):
                result = await api.get(cases, headers=headers)
                self.assertEqual(result.status_code, expected, result.text)
            self.assertEqual(
                (await api.get(governance, headers=admin)).status_code, 200
            )

    async def test_channel_upload_checks_membership_and_consent_before_reading_body(
        self,
    ):
        channels = "/v1/workspace/collaboration/channels"
        async with self.client() as api:
            sender = await self.register(api, "channel-team")
            outsider = await self.register(api, "different-team")
            account = {"username": "recipient", "password": _TEST_PASSWORD}
            member = await api.post(ACCOUNTS, headers=sender, json=account)
            self.assertEqual(201, member.status_code, member.text)
            login = await api.post(
                LOGIN, json={**account, "organization": "channel-team"}
            )
            self.assertEqual(200, login.status_code, login.text)
            recipient = {"Authorization": f"Bearer {login.json()['token']}"}
            created = await api.post(
                channels,
                headers=sender,
                json={"kind": "direct", "members": [member.json()["id"]]},
            )
            self.assertEqual(201, created.status_code, created.text)
            channel = f"{channels}/{created.json()['id']}"
            uploads = f"{channel}/files?name=sample.txt"
            body_reads = []

            async def body():
                body_reads.append(True)
                yield b"sample file"

            for headers, status in ((sender, 403), (outsider, 404)):
                denied = await api.post(uploads, headers=headers, content=body())
                self.assertEqual(status, denied.status_code, denied.text)
            self.assertEqual([], body_reads)

            decision = await api.post(
                f"{channel}/decision", headers=recipient, json={"accepted": True}
            )
            self.assertEqual(200, decision.status_code, decision.text)
            uploaded = await api.post(uploads, headers=sender, content=body())
            self.assertEqual(201, uploaded.status_code, uploaded.text)
            self.assertEqual([True], body_reads)

    async def test_registration_conflict_and_login_after_restart(self):
        async with self.client() as api:
            original = await self.register(api, "example-team")
            profile = (await api.get(SESSION, headers=original)).json()
            response = await api.post(
                REGISTER,
                json={
                    "organization": "EXAMPLE-TEAM",
                    "organization_name": "Other",
                    "username": "other",
                    "password": "a different password",
                },
            )
            self.assertEqual(response.status_code, 409)
            invalid = await api.post(
                LOGIN,
                json={
                    "organization": "!!",
                    "username": "owner",
                    "password": _TEST_PASSWORD,
                },
            )
            self.assertEqual(invalid.status_code, 422)
            self.assertNotIn(_TEST_PASSWORD, invalid.text)

        async with self.client() as api:
            valid = await api.post(
                LOGIN,
                json={
                    "organization": "example-team",
                    "username": "owner",
                    "password": _TEST_PASSWORD,
                },
            )
            self.assertEqual(valid.status_code, 200, valid.text)
            headers = {"Authorization": f"Bearer {valid.json()['token']}"}
            self.assertEqual((await api.get(SESSION, headers=headers)).json(), profile)
            legacy = HmacBearerAuthenticator(_TEST_SECRET).create_token(
                Principal("legacy-team", "legacy-admin")
            )
            response = await api.get(
                SESSION, headers={"Authorization": f"Bearer {legacy}"}
            )
            self.assertEqual(response.json()["role"], "admin")
            self.assertIsNone(response.json()["organization_slug"])

    async def _check_password_logout(self, *, database_url=None):
        async with self.client(database_url=database_url) as first:
            original = await self.register(first, "session-team")
            login = await first.post(
                LOGIN,
                json={
                    "organization": "session-team",
                    "username": "owner",
                    "password": _TEST_PASSWORD,
                },
            )
            self.assertEqual(login.status_code, 200, login.text)
            separate = {"Authorization": f"Bearer {login.json()['token']}"}
            self.assertNotEqual(original, separate)
            self.assertEqual(
                (await first.get(SESSION, headers=original)).status_code, 200
            )
            self.assertEqual((await first.delete(LOGOUT)).status_code, 401)

            async with self.client(database_url=database_url) as second:
                self.assertEqual(
                    (await second.get(SESSION, headers=original)).status_code, 200
                )
                self.assertEqual(
                    (await first.delete(LOGOUT, headers=original)).status_code, 204
                )
                self.assertEqual(
                    (await first.delete(LOGOUT, headers=original)).status_code, 204
                )
                self.assertEqual(
                    (await second.get(SESSION, headers=original)).status_code, 401
                )
                self.assertEqual(
                    (await second.get(SESSION, headers=separate)).status_code, 200
                )

        async with self.client(database_url=database_url) as restarted:
            self.assertEqual(
                (await restarted.get(SESSION, headers=original)).status_code, 401
            )
            self.assertEqual(
                (await restarted.get(SESSION, headers=separate)).status_code, 200
            )

    async def test_password_logout_ends_only_one_persisted_session(self):
        await self._check_password_logout()

    @unittest.skipUnless(
        _TEST_DSN, "Requires an explicitly provided disposable PostgreSQL fixture"
    )
    async def test_password_logout_is_shared_across_postgres_apps(self):
        schema_name = "qa_password_sessions_" + uuid4().hex[:12]
        schema = sql.Identifier(schema_name)
        with psycopg.connect(_TEST_DSN, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
            try:
                await self._check_password_logout(
                    database_url=make_conninfo(
                        _TEST_DSN, options=f"-c search_path={schema_name}"
                    )
                )
            finally:
                connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))

    async def test_failed_session_insert_does_not_reserve_organization(self):
        async with self.client() as api:
            with (
                patch.object(
                    OrganizationAccountStore,
                    "create_session",
                    side_effect=RuntimeError("test write failure"),
                ),
                self.assertRaisesRegex(RuntimeError, "test write failure"),
            ):
                await self.register(api, "retry-registration")
            recovered = await self.register(api, "retry-registration")
            self.assertEqual(
                (await api.get(SESSION, headers=recovered)).status_code, 200
            )

    async def test_browser_logout_keeps_deployment_credential_valid(self):
        token = HmacBearerAuthenticator(_TEST_SECRET).create_token(
            Principal("legacy-team", "legacy-admin")
        )
        headers = {"Authorization": f"Bearer {token}"}
        async with self.client() as api:
            self.assertEqual(
                (await api.delete(LOGOUT, headers=headers)).status_code, 204
            )
            self.assertEqual((await api.get(SESSION, headers=headers)).status_code, 200)

    async def test_header_deployment_does_not_issue_password_sessions(self):
        async with self.client(bearer=False) as api:
            self.assertEqual((await api.post(REGISTER, json={})).status_code, 404)
            self.assertEqual((await api.post(LOGIN, json={})).status_code, 404)
            self.assertEqual((await api.delete(LOGOUT)).status_code, 404)
