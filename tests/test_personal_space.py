"""Exercise personal file bytes, catalogue conflicts and account isolation."""

import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import patch

import httpx

from agentic_rag.api.app import create_app
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.persistence.personal_space import ENTRY_LIMIT, PersonalSpaceStore
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.auth import HmacBearerAuthenticator
from agentic_rag.runtime.business import BusinessRuntime
from agentic_rag.runtime.config import AppSettings

BASE = "/v1/workspace/personal-space"


class PersonalSpaceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.settings = AppSettings(
            database_path=str(Path(directory) / "space.db"),
            auth_mode="bearer",
            auth_secret="personal-space-isolated-test-only",
        )
        auth = HmacBearerAuthenticator(self.settings.auth_secret)
        self.owner = {
            "Authorization": "Bearer " + auth.create_token(Principal("org", "owner"))
        }
        self.peer = {
            "Authorization": "Bearer " + auth.create_token(Principal("org", "peer"))
        }
        self.foreign = {
            "Authorization": "Bearer " + auth.create_token(Principal("other", "owner"))
        }
        self.client = await self.open_client()

    async def open_client(self):
        app = create_app(
            self.settings, business_runtime=BusinessRuntime(CapabilityExecutor([]))
        )
        await self.stack.enter_async_context(app.router.lifespan_context(app))
        return await self.stack.enter_async_context(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            )
        )

    async def upload(self, content=b"Synthetic file contents", file_id="blob-1"):
        return await self.client.put(
            BASE + f"/files/{file_id}?name=fixture.txt",
            headers={**self.owner, "Content-Type": "text/plain"},
            content=content,
        )

    def entry(self, **changes):
        return {
            "id": "entry-1",
            "storageId": "blob-1",
            "name": "fixture.txt",
            "kind": "file",
            "parentId": None,
            "size": 23,
            "type": "text/plain",
            **changes,
        }

    async def test_bytes_and_catalogue_survive_reopening_and_are_owner_scoped(self):
        content = b"Synthetic file contents"
        self.assertEqual((await self.upload(content)).status_code, 201)
        saved = await self.client.put(
            BASE,
            headers=self.owner,
            json={
                "revision": 0,
                "entries": [self.entry(size=len(content))],
            },
        )
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 1)
        reopened = await self.open_client()
        self.assertEqual(
            (await reopened.get(BASE, headers=self.owner)).json()["entries"][0]["size"],
            len(content),
        )
        original = await reopened.get(BASE + "/files/blob-1", headers=self.owner)
        self.assertEqual(original.content, content)
        self.assertEqual(original.headers["x-content-type-options"], "nosniff")
        self.assertIn("no-store", original.headers["cache-control"])
        for identity in (self.peer, self.foreign):
            self.assertEqual(
                (await reopened.get(BASE, headers=identity)).json()["entries"], []
            )
            self.assertEqual(
                (
                    await reopened.get(BASE + "/files/blob-1", headers=identity)
                ).status_code,
                404,
            )
        self.assertEqual((await reopened.get(BASE)).status_code, 401)

    async def test_catalogue_authentication_precedes_body_reads(self):
        consumed = []

        async def body():
            consumed.append(True)
            yield b'{"revision":0,"entries":[]}'

        result = await self.client.put(
            BASE, headers={"Content-Type": "application/json"}, content=body()
        )
        self.assertEqual(result.status_code, 401)
        self.assertEqual(consumed, [])

    async def test_catalogue_caps_declared_and_streamed_json(self):
        body = b'{"revision":0,"entries":[]}'

        async def chunks():
            yield body[:10]
            yield body[10:]

        with patch(
            "agentic_rag.api.personal_space._CATALOGUE_REQUEST_BYTES", len(body) - 1
        ):
            for content in (body, chunks()):
                result = await self.client.put(
                    BASE,
                    headers={**self.owner, "Content-Type": "application/json"},
                    content=content,
                )
                self.assertEqual(result.status_code, 413)
        self.assertEqual(
            (await self.client.get(BASE, headers=self.owner)).json()["revision"], 0
        )

    async def test_catalogue_openapi_keeps_the_nested_entry_contract(self):
        response = await self.client.get("/openapi.json")
        schema = response.json()["paths"][BASE]["put"]
        body = schema["requestBody"]["content"]["application/json"]["schema"]
        self.assertEqual(body["properties"]["entries"]["maxItems"], ENTRY_LIMIT)
        self.assertIn("parentId", body["properties"]["entries"]["items"]["properties"])
        self.assertIn("413", schema["responses"])

    def test_parent_validation_reuses_complete_chains_at_the_entry_limit(self):
        path = Path(self.settings.database_path).with_name("nested-space.db")
        database = SQLiteDatabase(path)
        self.addCleanup(database.close)
        store = PersonalSpaceStore(database)
        parent_reads = 0

        class Folder(dict):
            def get(self, key, default=None):
                nonlocal parent_reads
                if key == "parentId":
                    parent_reads += 1
                return super().get(key, default)

        entries = [
            Folder(
                id=f"folder-{index}",
                name="Folder",
                kind="folder",
                parentId=f"folder-{index - 1}" if index else None,
                size=0,
                type="",
            )
            for index in reversed(range(ENTRY_LIMIT))
        ]
        saved = store.replace_catalogue(Principal("org", "owner"), 0, entries)
        self.assertEqual(len(saved["entries"]), ENTRY_LIMIT)
        self.assertLessEqual(parent_reads, ENTRY_LIMIT * 3)

    async def test_stale_catalogue_cannot_overwrite_newer_tree_or_file_bytes(self):
        self.assertEqual((await self.upload()).status_code, 201)
        payload = {"revision": 0, "entries": [self.entry(size=23)]}
        response = await self.client.put(BASE, headers=self.owner, json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        stale = await self.client.put(
            BASE, headers=self.owner, json={"revision": 0, "entries": []}
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(
            (await self.client.get(BASE, headers=self.owner)).json()["entries"][0][
                "id"
            ],
            "entry-1",
        )
        self.assertEqual((await self.upload(b"replacement")).status_code, 409)
        self.assertEqual(
            (await self.client.get(BASE + "/files/blob-1", headers=self.owner)).content,
            b"Synthetic file contents",
        )

    async def test_rejects_forged_metadata_missing_blobs_and_invalid_hierarchy(self):
        self.assertEqual((await self.upload()).status_code, 201)
        invalid = [
            [self.entry(size=0)],
            [self.entry(storageId="missing")],
            [self.entry(parentId="missing-folder")],
            [self.entry(name="../escape")],
            [self.entry(), self.entry(id="duplicate-name")],
            [
                {
                    "id": "folder",
                    "name": "Folder",
                    "kind": "folder",
                    "parentId": "folder",
                    "size": 0,
                    "type": "",
                }
            ],
        ]
        for entries in invalid:
            result = await self.client.put(
                BASE, headers=self.owner, json={"revision": 0, "entries": entries}
            )
            self.assertEqual(result.status_code, 422, result.text)
        self.assertEqual(
            (await self.client.get(BASE, headers=self.owner)).json()["revision"], 0
        )

    async def test_folders_trash_restore_and_binary_round_trip(self):
        content = bytes(range(256))
        self.assertEqual((await self.upload(content)).status_code, 201)
        folder = {
            "id": "folder",
            "name": "Documents",
            "kind": "folder",
            "parentId": None,
            "size": 0,
            "type": "",
        }
        file = self.entry(size=256, parentId="folder")
        response = await self.client.put(
            BASE, headers=self.owner, json={"revision": 0, "entries": [folder, file]}
        )
        self.assertEqual(response.status_code, 200, response.text)
        trashed = [
            {**entry, "trashed": True, "trashRoot": "folder"}
            for entry in (folder, file)
        ]
        response = await self.client.put(
            BASE, headers=self.owner, json={"revision": 1, "entries": trashed}
        )
        self.assertEqual(response.status_code, 200, response.text)
        response = await self.client.put(
            BASE, headers=self.owner, json={"revision": 2, "entries": [folder, file]}
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            (await self.client.get(BASE + "/files/blob-1", headers=self.owner)).content,
            content,
        )

    async def test_upload_size_and_content_type_bounds(self):
        oversized = await self.client.put(
            BASE + "/files/large?name=large.bin",
            headers={**self.owner, "Content-Length": str(8 * 1024 * 1024 + 1)},
            content=b"x",
        )
        self.assertEqual(oversized.status_code, 413)
        invalid = await self.client.put(
            BASE + "/files/bad?name=bad.txt",
            headers={**self.owner, "Content-Type": "bad-type"},
            content=b"x",
        )
        self.assertEqual(invalid.status_code, 422)


if __name__ == "__main__":
    unittest.main()
