"""Consent, tenant isolation and original-byte sharing across real database accounts."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.contracts import SourceKind
from agentic_rag.persistence.organization_accounts import (
    OrganizationAccount,
    OrganizationAccountStore,
)
from agentic_rag.persistence.sqlite import SQLiteDatabase
from agentic_rag.runtime.collaboration import Collaboration


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = SQLiteDatabase(Path(self.temp.name) / "fixture.db")
        self.accounts = OrganizationAccountStore(self.db)
        self.accounts.register(
            "one",
            "one",
            "One",
            OrganizationAccount("alice", "alice", "admin"),
            "00",
            "hash",
        )
        self.accounts.create_account(
            "one", OrganizationAccount("bob", "bob", "member"), "00", "hash"
        )
        self.accounts.create_account(
            "one", OrganizationAccount("carol", "carol", "member"), "00", "hash"
        )
        self.accounts.register(
            "two",
            "two",
            "Two",
            OrganizationAccount("dave", "dave", "admin"),
            "00",
            "hash",
        )
        self.alice, self.bob = Principal("one", "alice"), Principal("one", "bob")
        self.carol, self.dave = Principal("one", "carol"), Principal("two", "dave")
        self.service = Collaboration(
            self.db, self.accounts, SimpleNamespace(get_chat_reference=self.reference)
        )

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def reference(self, principal, resource_id):
        if principal != self.alice or resource_id != "published-fixture":
            raise PermissionError("Unreadable document")
        return SimpleNamespace(
            name="Policy", cleaned_text="480 per day; return within seven days"
        )

    def test_direct_requires_recipient_consent_and_never_leaks_to_other_accounts(self):
        channel = self.service.create(self.alice, "direct", "", ["bob"])
        channel_id = channel["id"]
        self.assertEqual("pending", channel["status"])
        with self.assertRaises(PermissionError):
            self.service.send(self.alice, channel_id, "premature", [], [], "one")
        with self.assertRaises(PermissionError):
            self.service.decide(self.alice, channel_id, True)
        with self.assertRaises(PermissionError):
            self.service.messages(self.bob, channel_id)
        self.assertEqual([], self.service.channels(self.carol))
        self.assertEqual([], self.service.channels(self.dave))
        with self.assertRaises(KeyError):
            self.service.decide(self.dave, channel_id, True)
        self.service.decide(self.bob, channel_id, True)
        message = self.service.send(
            self.alice, channel_id, "Hello @bob", ["bob"], [], "one"
        )
        self.assertEqual(
            message,
            self.service.send(self.alice, channel_id, "Hello @bob", ["bob"], [], "one"),
        )
        self.assertEqual(
            [message], self.service.messages(self.bob, channel_id)["items"]
        )
        self.assertEqual("alice", message["author_id"])
        self.assertEqual(
            channel_id, self.service.create(self.bob, "direct", "", ["alice"])["id"]
        )
        with self.assertRaises(KeyError):
            self.service.messages(self.carol, channel_id)
        with self.assertRaises(ValueError):
            self.service.create(self.alice, "group", "Invalid", ["dave"])
        with self.assertRaises(ValueError):
            self.service.send(
                self.alice, channel_id, "bad mention", ["carol"], [], "bad"
            )

    def test_pending_request_can_be_decided_outside_the_recent_channel_list(self):
        with patch("agentic_rag.runtime.collaboration.time", return_value=1):
            pending = self.service.create(self.alice, "direct", "", ["bob"])
        with (
            patch("agentic_rag.runtime.collaboration.time", return_value=2),
            self.db.document_transaction("one", "fixture-channel-history"),
        ):
            for index in range(200):
                self.service.create(
                    self.alice, "group", f"Fixture group {index}", ["bob"]
                )

        self.assertNotIn(
            pending["id"], {item["id"] for item in self.service.channels(self.bob)}
        )
        decision = self.service.decide(self.bob, pending["id"], True)
        self.assertEqual({**pending, "status": "active", "name": "alice"}, decision)
        self.assertEqual([], self.service.messages(self.bob, pending["id"])["items"])

    def test_message_history_retains_equal_timestamps_across_pages(self):
        channel_id = self.service.create(self.alice, "group", "History", ["bob"])["id"]
        with patch("agentic_rag.runtime.collaboration.time", return_value=100):
            sent = [
                self.service.send(
                    self.alice, channel_id, str(index), [], [], f"history-{index}"
                )
                for index in range(54)
            ]
            newest = self.service.messages(self.bob, channel_id)
        self.assertEqual(50, len(newest["items"]))
        oldest = self.service.messages(
            self.bob,
            channel_id,
            newest["before"],
            before_id=newest["items"][0]["id"],
        )
        self.assertEqual(
            sorted(sent, key=lambda item: item["id"]), oldest["items"] + newest["items"]
        )
        self.assertIsNone(oldest["before"])
        self.assertEqual(
            [], self.service.messages(self.bob, channel_id, newest["before"])["items"]
        )
        with self.assertRaises(KeyError):
            self.service.messages(
                self.dave, channel_id, newest["before"], before_id=sent[0]["id"]
            )
        with self.assertRaises(ValueError):
            self.service.messages(self.bob, channel_id, before_id=sent[0]["id"])
        with patch("agentic_rag.runtime.collaboration.time", return_value=50):
            self.assertEqual(newest, self.service.messages(self.bob, channel_id))

    def test_directory_limit_does_not_exclude_a_registered_channel_member(self):
        roster_limit = 1000
        with self.db.document_transaction("one", "fixture-roster"):
            for index in range(roster_limit):
                username = f"fixture-{index:04}"
                self.accounts.create_account(
                    "one",
                    OrganizationAccount(username, username, "member"),
                    "00",
                    "hash",
                )
            self.accounts.create_account(
                "one", OrganizationAccount("late", "late", "member"), "00", "hash"
            )
        late_member = Principal("one", "late")
        profiles = self.service.settings
        profiles.save(self.alice, 0, {"name": "Alice Profile"}, {})
        profiles.save(Principal("one", "fixture-0750"), 0, {"name": "Second Batch"}, {})
        profiles.save(late_member, 0, {"name": "Late Profile"}, {})
        profiles.save(self.dave, 0, {"name": "Other Tenant"}, {})
        fetched_profiles = set()
        fetch_all = self.db.fetch_all

        def record_profile_reads(query, parameters=()):
            rows = fetch_all(query, parameters)
            if "FROM user_settings" in query:
                fetched_profiles.update(row["user_id"] for row in rows)
            return rows

        with patch.object(self.db, "fetch_all", side_effect=record_profile_reads):
            directory = self.service.directory(late_member)
        self.assertEqual(roster_limit, len(directory))
        by_id = {member["id"]: member for member in directory}
        self.assertNotIn("late", by_id)
        self.assertEqual("Alice Profile", by_id["alice"]["name"])
        self.assertEqual("Second Batch", by_id["fixture-0750"]["name"])
        self.assertEqual({"alice", "fixture-0750"}, fetched_profiles)
        (exact_member,) = profiles.public_profiles(self.alice, user_id="late")
        self.assertEqual("late", exact_member["id"])
        self.assertEqual("Late Profile", exact_member["name"])
        self.assertEqual([], profiles.public_profiles(self.alice, user_id="dave"))

        channel = self.service.create(self.alice, "direct", "", ["late"])
        self.assertEqual("late", channel["name"])
        self.assertEqual(
            "active", self.service.decide(late_member, channel["id"], True)["status"]
        )
        self.assertEqual("alice", self.service.channels(late_member)[0]["name"])
        message = self.service.send(late_member, channel["id"], "Hello", [], [], "late")
        self.assertEqual(
            [message], self.service.messages(self.alice, channel["id"])["items"]
        )
        with self.assertRaises(KeyError):
            self.service.messages(self.carol, channel["id"])
        with self.assertRaises(PermissionError):
            self.service.messages(Principal("one", "missing"), channel["id"])

    def test_group_files_are_real_bytes_drafts_are_private_and_binding_is_atomic(self):
        channel_id = self.service.create(self.alice, "group", "Fixture", ["bob"])["id"]
        original = b"original-only\x00fixture"
        file = self.service.upload(
            self.alice, channel_id, "fixture.bin", "application/octet-stream", original
        )
        with self.assertRaises(KeyError):
            self.service.download(self.bob, channel_id, file["id"])
        with self.assertRaises(KeyError):
            self.service.send(
                self.bob, channel_id, "steal draft", [], [file["id"]], "bad"
            )
        with self.assertRaises(KeyError):
            self.service.send(
                self.alice,
                channel_id,
                "partial",
                [],
                [file["id"], "missing"],
                "partial",
            )
        self.assertEqual([], self.service.messages(self.bob, channel_id)["items"])
        saved = self.service.send(
            self.alice, channel_id, "View", ["bob"], [file["id"]], "good"
        )
        self.assertEqual(file["id"], saved["files"][0]["id"])
        self.assertEqual(
            original, self.service.download(self.bob, channel_id, file["id"])[2]
        )
        for outsider in (self.carol, self.dave):
            with self.assertRaises(KeyError):
                self.service.download(outsider, channel_id, file["id"])
        with self.assertRaises(KeyError):
            self.service.send(
                self.alice, channel_id, "reuse", [], [file["id"]], "reuse"
            )

    def test_personal_and_knowledge_shares_do_not_grant_broader_access(self):
        channel_id = self.service.create(self.alice, "group", "Shares", ["bob"])["id"]
        personal = self.service.personal
        personal.save_file(
            self.alice, "original", "private.txt", "text/plain", b"private fixture"
        )
        personal.replace_catalogue(
            self.alice,
            0,
            [
                {
                    "id": "entry",
                    "name": "private.txt",
                    "kind": "file",
                    "parentId": None,
                    "size": 15,
                    "type": "text/plain",
                    "storageId": "original",
                }
            ],
        )
        shared = self.service.share(self.alice, channel_id, "personal", "entry")
        knowledge = self.service.share(
            self.alice, channel_id, "knowledge", "published-fixture"
        )
        self.service.send(
            self.alice,
            channel_id,
            "Two selected views",
            [],
            [shared["id"], knowledge["id"]],
            "shares",
        )
        self.assertEqual(
            b"private fixture",
            self.service.download(self.bob, channel_id, shared["id"])[2],
        )
        self.assertIn(
            b"480", self.service.download(self.bob, channel_id, knowledge["id"])[2]
        )
        with self.assertRaises(KeyError):
            personal.read_file(self.bob, "original")
        with self.assertRaises(PermissionError):
            self.service.share(self.bob, channel_id, "knowledge", "published-fixture")

    def test_folder_snapshot_preserves_nested_bytes_excludes_siblings_and_stays_immutable(
        self,
    ):
        channel = self.service.create(self.alice, "group", "Folder", ["bob"])["id"]
        self.service.personal.save_file(
            self.alice, "blob", "child.txt", "text/plain", b"nested original"
        )
        entries = [
            {
                "id": "root",
                "name": "Folder",
                "kind": "folder",
                "parentId": None,
                "size": 0,
            },
            {
                "id": "nested",
                "name": "Nested",
                "kind": "folder",
                "parentId": "root",
                "size": 0,
            },
            {
                "id": "child",
                "name": "child.txt",
                "kind": "file",
                "parentId": "nested",
                "size": 15,
                "type": "text/plain",
                "storageId": "blob",
            },
            {
                "id": "outside",
                "name": "outside.txt",
                "kind": "file",
                "parentId": None,
                "size": 15,
                "type": "text/plain",
                "storageId": "blob",
            },
        ]
        self.service.personal.replace_catalogue(self.alice, 0, entries)
        shared = self.service.share(self.alice, channel, "personal_folder", "root")
        with self.assertRaises(KeyError):
            self.service.bundle_entries(self.bob, channel, shared["id"])
        self.service.send(
            self.alice, channel, "read-only folder", [], [shared["id"]], "folder"
        )
        listing = self.service.bundle_entries(self.bob, channel, shared["id"])
        self.assertEqual(
            ["Nested/", "Nested/child.txt"], [entry["path"] for entry in listing]
        )
        self.assertEqual(
            b"nested original",
            self.service.bundle_entry(self.bob, channel, shared["id"], 1)[2],
        )
        with self.assertRaises(KeyError):
            self.service.bundle_entry(self.carol, channel, shared["id"], 1)
        with self.assertRaises(KeyError):
            self.service.bundle_entry(self.bob, channel, shared["id"], -1)
        with self.assertRaises(KeyError):
            self.service.bundle_entry(self.bob, channel, shared["id"], 0)
        with self.assertRaises(KeyError):
            self.service.share(self.bob, channel, "personal_folder", "root")
        self.service.personal.replace_catalogue(self.alice, 1, [])
        self.assertEqual(
            b"nested original",
            self.service.bundle_entry(self.bob, channel, shared["id"], 1)[2],
        )

    def test_whole_knowledge_snapshot_checks_source_and_each_published_document(self):
        channel = self.service.create(self.alice, "group", "Knowledge", ["bob"])["id"]
        source = SimpleNamespace(name="Knowledge", kind=SourceKind.FILE)
        versions = {
            key: SimpleNamespace(id=key, name="Same name", cleaned_text=text)
            for key, text in (("v1", "480"), ("v2", "960"))
        }
        self.service.data = SimpleNamespace(
            get_source=Mock(return_value=source),
            catalog=SimpleNamespace(
                documents=Mock(
                    return_value=SimpleNamespace(
                        items=[SimpleNamespace(id=key) for key in versions],
                        next_after_key=None,
                    )
                )
            ),
            get_chat_reference=Mock(side_effect=lambda caller, key: versions[key]),
        )
        shared = self.service.share(self.alice, channel, "knowledge_base", "source")
        self.assertEqual(2, self.service.data.get_source.call_count)
        self.assertEqual(2, self.service.data.get_chat_reference.call_count)
        self.service.send(
            self.alice, channel, "whole snapshot", [], [shared["id"]], "knowledge"
        )
        listing = self.service.bundle_entries(self.bob, channel, shared["id"])
        self.assertEqual(2, len({entry["path"] for entry in listing}))
        self.assertEqual(
            [b"480", b"960"],
            [
                self.service.bundle_entry(
                    self.bob, channel, shared["id"], entry["index"]
                )[2]
                for entry in listing
            ],
        )
        self.service.data.get_source.side_effect = PermissionError("revoked")
        with self.assertRaises(PermissionError):
            self.service.share(self.alice, channel, "knowledge_base", "source")
        # Explicitly sent copies survive source revocation, without reopening source access.
        self.assertEqual(
            b"480", self.service.bundle_entry(self.bob, channel, shared["id"], 0)[2]
        )

    def test_oversized_or_incomplete_bundle_never_creates_a_partial_draft(self):
        channel = self.service.create(self.alice, "group", "Bounds", ["bob"])["id"]
        source = SimpleNamespace(name="Too many", kind=SourceKind.FILE)
        self.service.data = SimpleNamespace(
            get_source=Mock(return_value=source),
            catalog=SimpleNamespace(
                documents=Mock(
                    return_value=SimpleNamespace(items=[], next_after_key="more")
                )
            ),
        )
        with self.assertRaises(ValueError):
            self.service.share(self.alice, channel, "knowledge_base", "source")
        self.assertEqual(
            0,
            self.db.fetch_one("SELECT COUNT(*) AS total FROM collaboration_files")[
                "total"
            ],
        )
        source.kind = SourceKind.DATABASE
        with self.assertRaises(ValueError):
            self.service.share(self.alice, channel, "knowledge_base", "source")
        from agentic_rag.runtime.collaboration_bundles import pack_entries

        with self.assertRaises(ValueError):
            pack_entries([("large", "text/plain", b"x" * (8 * 1024 * 1024 + 1))])
        with self.assertRaises(ValueError):
            pack_entries(
                [(f"{index}/", "application/x-directory", b"") for index in range(101)]
            )
