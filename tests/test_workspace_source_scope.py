"""Verify workspace source creation and enrollment with real isolated SQLite state."""

import unittest
from contextlib import AsyncExitStack
from unittest.mock import patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.organization_accounts import (
    OrganizationAccount,
    OrganizationAccountStore,
)
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings


class WorkspaceSourceScopeTests(unittest.IsolatedAsyncioTestCase):
    """Keep enterprise enrollment atomic and deny unapproved enterprise creation."""

    async def asyncSetUp(self):
        secret = "workspace-source-scope-test-only"
        self.auth = HmacBearerAuthenticator(secret)
        self.app = create_app(
            AppSettings(
                database_path=":memory:",
                auth_mode="bearer",
                auth_secret=secret,
                workspace_admins=frozenset({("tenant", "admin")}),
            ),
            business_runtime=BusinessRuntime(CapabilityExecutor([])),
        )
        # Signed fixture identities must also belong to the managed organization.
        accounts = OrganizationAccountStore(self.app.state.platform.database)
        accounts.register(
            "tenant",
            "source-scope-fixture",
            "Source scope fixture",
            OrganizationAccount("admin", "admin", "admin"),
            "00" * 16,
            "00" * 32,
        )
        accounts.create_account(
            "tenant",
            OrganizationAccount("member", "member", "member"),
            "00" * 16,
            "00" * 32,
        )
        stack = AsyncExitStack()
        self.addAsyncCleanup(stack.aclose)
        await stack.enter_async_context(self.app.router.lifespan_context(self.app))
        self.client = await stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app), base_url="http://test"
            )
        )

    def headers(self, user_id, tenant="tenant"):
        return {
            "Authorization": "Bearer "
            + self.auth.create_token(Principal(tenant, user_id))
        }

    async def create_source(self, user, scope, kind="file"):
        return await self.client.post(
            "/v1/data/sources",
            headers=self.headers(user),
            json={"name": f"{scope} fixture", "kind": kind, "scope": scope},
        )

    async def test_enterprise_creation_enrolls_without_granting_content_access(self):
        # Regression: QA-KB-001 - source creation had no enterprise enrollment.
        response = await self.create_source("admin", "enterprise")
        self.assertEqual(response.status_code, 201)
        created = response.json()
        self.assertEqual(created["scope"], "enterprise")
        inventory = await self.client.get(
            "/v1/workspace/access/sources", headers=self.headers("member")
        )
        self.assertEqual([row["id"] for row in inventory.json()], [created["id"]])
        visible = await self.client.get(
            "/v1/data/sources", headers=self.headers("member")
        )
        self.assertEqual(visible.json(), [])
        own = await self.client.get("/v1/data/sources", headers=self.headers("admin"))
        self.assertEqual(own.json()[0]["scope"], "enterprise")

    async def test_personal_sources_stay_private_for_both_roles_and_both_kinds(self):
        for user in ("admin", "member"):
            for kind in ("file", "database"):
                with self.subTest(user=user, kind=kind):
                    response = await self.create_source(user, "personal", kind)
                    self.assertEqual(response.status_code, 201)
                    self.assertEqual(response.json()["scope"], "personal")
        inventory = await self.client.get(
            "/v1/workspace/access/sources", headers=self.headers("member")
        )
        self.assertEqual(inventory.json(), [])
        for user in ("admin", "member"):
            visible = await self.client.get(
                "/v1/data/sources", headers=self.headers(user)
            )
            self.assertEqual(len(visible.json()), 2)

    async def test_member_cannot_create_enterprise_source_and_invalid_scope_is_rejected(
        self,
    ):
        for kind in ("file", "database"):
            response = await self.create_source("member", "enterprise", kind)
            self.assertEqual(response.status_code, 403)
        response = await self.create_source("admin", "other")
        self.assertEqual(response.status_code, 422)
        for user in ("admin", "member"):
            visible = await self.client.get(
                "/v1/data/sources", headers=self.headers(user)
            )
            self.assertEqual(visible.json(), [])

    async def test_enrollment_failure_rolls_back_source_and_owner_policy(self):
        service = self.app.state.platform.enterprise_access
        with patch.object(
            service.store, "set_source", side_effect=ValueError("fixture")
        ):
            response = await self.create_source("admin", "enterprise")
        self.assertEqual(response.status_code, 400)
        visible = await self.client.get(
            "/v1/data/sources", headers=self.headers("admin")
        )
        self.assertEqual(visible.json(), [])
        self.assertEqual(
            self.app.state.platform.database.fetch_all(
                "SELECT resource_id FROM resource_policies", ()
            ),
            [],
        )

    async def test_request_history_is_personal_and_admin_inbox_is_organization_wide(
        self,
    ):
        source = await self.create_source("admin", "enterprise")
        self.assertEqual(source.status_code, 201, source.text)
        source_id = source.json()["id"]
        requests_path = "/v1/workspace/access/requests"
        submitted = {}
        for user in ("admin", "member"):
            response = await self.client.post(
                requests_path,
                headers=self.headers(user),
                json={
                    "source_ids": [source_id],
                    "reason": "Review the enterprise fixture",
                },
            )
            self.assertEqual(response.status_code, 201, response.text)
            submitted[user] = response.json()

        for user, application in submitted.items():
            with self.subTest(user=user):
                history = await self.client.get(
                    requests_path, headers=self.headers(user)
                )
                self.assertEqual(history.status_code, 200, history.text)
                self.assertEqual(history.json(), [application])

        inbox = await self.client.get(
            requests_path, params={"inbox": "true"}, headers=self.headers("admin")
        )
        self.assertEqual(inbox.status_code, 200, inbox.text)
        self.assertCountEqual(inbox.json(), submitted.values())
        member_history = await self.client.get(
            f"{requests_path}/{submitted['member']['id']}",
            headers=self.headers("member"),
        )
        self.assertEqual(member_history.status_code, 200, member_history.text)
        self.assertEqual(member_history.json(), submitted["member"])
        other_history = await self.client.get(
            f"{requests_path}/{submitted['admin']['id']}",
            headers=self.headers("member"),
        )
        self.assertEqual(other_history.status_code, 404, other_history.text)

    async def test_direct_grants_in_managed_organization_require_a_member(self):
        accounts = OrganizationAccountStore(self.app.state.platform.database)
        accounts.register(
            "other-tenant",
            "other-fixture",
            "Other fixture",
            OrganizationAccount("other-admin", "other-admin", "admin"),
            "00" * 16,
            "00" * 32,
        )
        source = await self.create_source("admin", "personal")
        self.assertEqual(source.status_code, 201, source.text)
        source_id = source.json()["id"]
        admin = self.headers("admin")
        intake = await self.client.post(
            "/v1/data/documents/text",
            headers=admin,
            json={
                "source_id": source_id,
                "document_key": "sharing-fixture",
                "name": "fixture.txt",
                "text": "Synthetic text for the sharing contract.",
            },
        )
        self.assertEqual(intake.status_code, 202, intake.text)
        version_id = intake.json()["version"]["id"]
        for resource_path in (
            f"/v1/data/sources/{source_id}",
            f"/v1/data/documents/{version_id}",
        ):
            with self.subTest(resource=resource_path):
                permissions_path = resource_path + "/permissions"
                before = await self.client.get(permissions_path, headers=admin)
                self.assertEqual(before.status_code, 200, before.text)
                for recipient in ("missing-member", "other-admin"):
                    rejected = await self.client.put(
                        f"{permissions_path}/{recipient}",
                        headers=admin,
                        json={"role": "reader"},
                    )
                    self.assertEqual(rejected.status_code, 404, rejected.text)
                after = await self.client.get(permissions_path, headers=admin)
                self.assertEqual(after.status_code, 200, after.text)
                self.assertEqual(after.json(), before.json())

                granted = await self.client.put(
                    f"{permissions_path}/member", headers=admin, json={"role": "reader"}
                )
                self.assertEqual(granted.status_code, 204, granted.text)
                after = await self.client.get(permissions_path, headers=admin)
                self.assertEqual(after.status_code, 200, after.text)
                self.assertEqual(
                    [
                        (grant["user_id"], grant["role"])
                        for grant in after.json()["grants"]
                    ],
                    [("member", "reader")],
                )

    async def test_approval_and_role_changes_immediately_control_preview_and_writes(
        self,
    ):
        admin, member = self.headers("admin"), self.headers("member")
        source = (await self.create_source("admin", "enterprise")).json()
        intake = await self.client.post(
            "/v1/data/documents/text",
            headers=admin,
            json={
                "source_id": source["id"],
                "document_key": "approval-fixture",
                "name": "approved.txt",
                "text": "Synthetic enterprise policy for approval acceptance.",
            },
        )
        self.assertEqual(intake.status_code, 202)
        document = intake.json()
        path = f"/v1/data/documents/{document['version']['id']}"
        processed = await self.client.post(
            path + "/process", headers=admin, json={"job_id": document["job_id"]}
        )
        self.assertEqual(processed.status_code, 200)
        self.assertEqual(
            (await self.client.get(path + "/preview", headers=member)).status_code, 403
        )
        access = "/v1/workspace/access"
        requested = await self.client.post(
            access + "/requests",
            headers=member,
            json={"source_ids": [source["id"]], "reason": "Synthetic approval test"},
        )
        self.assertEqual(requested.status_code, 201)
        approved = await self.client.post(
            f"{access}/requests/{requested.json()['id']}/decision",
            headers=admin,
            json={"status": "approved"},
        )
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(
            (await self.client.get(path + "/preview", headers=member)).status_code, 200
        )
        visible = (await self.client.get("/v1/data/sources", headers=member)).json()
        self.assertEqual(visible[0]["access_role"], "reader")
        self.assertEqual(visible[0]["scope"], "enterprise")
        self.assertTrue(visible[0]["read_only"])
        catalog = await self.client.get("/v1/data/documents", headers=member)
        self.assertEqual(catalog.status_code, 200, catalog.text)
        (entry,) = catalog.json()["items"]
        self.assertEqual(entry["id"], document["version"]["id"])
        self.assertIs(entry["can_edit"], False)
        self.assertEqual(
            (await self.client.post(path + "/rebuild", headers=member)).status_code, 403
        )
        revoked = await self.client.delete(
            f"{access}/sources/{source['id']}/approvals/member", headers=admin
        )
        self.assertEqual(revoked.status_code, 204)
        self.assertEqual(
            (await self.client.get(path + "/preview", headers=member)).status_code, 403
        )
        role = await self.client.post(
            access + "/roles",
            headers=admin,
            json={"name": "Fixture reader", "source_ids": [source["id"]]},
        )
        self.assertEqual(role.status_code, 201)
        role_id = role.json()["id"]
        missing_member = await self.client.put(
            access + "/members/missing-member/role",
            headers=admin,
            json={"role_id": role_id},
        )
        self.assertEqual(missing_member.status_code, 404)
        assigned = await self.client.put(
            access + "/members/member/role", headers=admin, json={"role_id": role_id}
        )
        self.assertEqual(assigned.status_code, 200)
        self.assertEqual(
            (await self.client.get(path + "/preview", headers=member)).status_code, 200
        )
        changed = await self.client.put(
            access + "/roles/" + role_id,
            headers=admin,
            json={"name": "Fixture reader", "source_ids": []},
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(
            (await self.client.get(path + "/preview", headers=member)).status_code, 403
        )
