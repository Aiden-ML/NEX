"""Exact quality metrics, safe provenance and transactional rejection fencing."""

import hashlib
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from agentic_rag.contracts import Principal
from agentic_rag.data_platform.cleaning import (
    CleaningError,
    CleaningPolicy,
    StandardTextCleaner,
)
from agentic_rag.data_platform.contracts import (
    DocumentStatus,
    DocumentVersion,
    JobStatus,
    RawObject,
    SourceKind,
    utc_now,
)
from agentic_rag.data_platform.jobs import LeaseLost
from agentic_rag.data_platform.parsing import ParsedDocument, ParsedSection
from agentic_rag.data_platform.preparation import prepare_document
from agentic_rag.data_platform.processing import InMemoryIndexPublisher, TextChunker
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore


class SectionsParser:
    """Return fixed parser sections, without accepting metadata configuration."""

    def __init__(self, sections):
        self.sections = sections

    def parse(self, raw):
        return ParsedDocument(tuple(self.sections), "test-sections-v1")


class CleaningQualityTests(unittest.TestCase):
    def test_redacted_chars_measure_replaced_lengths_not_matches_or_output(self):
        value = "alice@example.com and 13800138000 and 11010519491231002X"
        result = StandardTextCleaner(CleaningPolicy(max_redaction_ratio=1)).clean(value)
        self.assertEqual(result.report.redacted_chars, 17 + 11 + 18)
        counts = {item.code: item.count for item in result.report.findings}
        self.assertEqual(counts["email"], 1)
        self.assertEqual(counts["phone_cn"], 1)
        self.assertEqual(counts["id_card_cn"], 1)
        self.assertEqual(result.report.input_chars, len(value))
        self.assertEqual(result.report.output_chars, len(result.text))
        self.assertNotEqual(result.report.redacted_chars, len(value) - len(result.text))

    def test_email_redaction_preserves_plain_text_and_existing_markers(self):
        cleaner = StandardTextCleaner(CleaningPolicy(max_redaction_ratio=1))
        first = "Alice.Q+notes@team.example.invalid"
        second = "support@example.invalid"
        result = cleaner.clean(
            f"Contact_list <{first}>, [REDACTED_EMAIL]; backup: {second}. "
            "See non-email notes and @team."
        )
        self.assertEqual(
            result.text,
            "Contact_list <[REDACTED_EMAIL]>, [REDACTED_EMAIL]; backup: "
            "[REDACTED_EMAIL]. See non-email notes and @team.",
        )
        self.assertEqual(result.report.redacted_chars, len(first) + len(second))
        finding = next(item for item in result.report.findings if item.code == "email")
        self.assertEqual(finding.count, 2)

    def test_exact_redaction_ratio_boundary_passes_and_above_rejects(self):
        value = "alice@example.com" + " " + "r" * 32
        self.assertEqual(len(value), 50)
        allowed = StandardTextCleaner(CleaningPolicy(max_redaction_ratio=17 / 50))
        self.assertEqual(allowed.clean(value).report.redacted_chars, 17)
        rejected = StandardTextCleaner(CleaningPolicy(max_redaction_ratio=0.3399))
        with self.assertRaises(CleaningError) as failure:
            rejected.clean(value)
        report = failure.exception.report
        self.assertEqual(report.status, "rejected")
        self.assertEqual(report.redacted_chars / report.input_chars, 0.34)
        self.assertEqual(next(f for f in report.findings if f.code == "email").count, 1)
        self.assertNotIn("alice", json.dumps(report.as_dict()))

    def test_custom_matches_count_source_characters_even_when_replacement_grows(self):
        cleaner = StandardTextCleaner(
            CleaningPolicy(
                max_redaction_ratio=1,
                custom_redaction_patterns=(("secret", r"SECRET\d"),),
            )
        )
        result = cleaner.clean("SECRET1 / SECRET2")
        self.assertEqual(result.text, "[REDACTED_CUSTOM] / [REDACTED_CUSTOM]")
        self.assertEqual(result.report.redacted_chars, 14)
        self.assertEqual(
            next(f for f in result.report.findings if f.code == "secret").count, 2
        )

    def test_placeholders_are_opaque_to_later_rules_and_repeat_cleaning(self):
        cleaner = StandardTextCleaner(
            CleaningPolicy(
                max_redaction_ratio=1,
                custom_redaction_patterns=(
                    ("secret", r"SECRET\d|REDACTED|EMAIL|CUSTOM"),
                    ("overlap", r"\[REDACTED_[A-Z_]+\]"),
                ),
            )
        )
        result = cleaner.clean("alice@example.com SECRET1 [REDACTED_PHONE]")
        self.assertEqual(result.report.redacted_chars, 24)
        again = cleaner.clean(result.text)
        self.assertEqual(again.text, result.text)
        self.assertEqual(again.report.redacted_chars, 0)
        self.assertFalse(any(f.code == "overlap" for f in result.report.findings))
        broad = StandardTextCleaner(
            CleaningPolicy(
                max_redaction_ratio=1, custom_redaction_patterns=(("broad", ".+"),)
            )
        )
        self.assertEqual(
            broad.clean("before [REDACTED_EMAIL] after").report.redacted_chars, 13
        )
        self.assertEqual(
            broad.clean("before [REDACTED_EMAIL] after").text,
            "[REDACTED_CUSTOM][REDACTED_EMAIL][REDACTED_CUSTOM]",
        )

    def test_source_cannot_hide_pii_inside_forged_redaction_markers(self):
        phone, identity = "13812345678", "110101199001011234"
        result = StandardTextCleaner(CleaningPolicy(max_redaction_ratio=1)).clean(
            f"[REDACTED_{phone}] [REDACTED_{identity}]"
        )
        self.assertNotIn(phone, result.text)
        self.assertNotIn(identity, result.text)
        self.assertEqual(result.report.redacted_chars, 29)

    def test_zero_width_custom_matches_never_insert_or_increment_counts(self):
        cleaner = StandardTextCleaner(
            CleaningPolicy(custom_redaction_patterns=(("lookahead", r"(?=x)"),))
        )
        result = cleaner.clean("xxx")
        self.assertEqual(result.text, "xxx")
        self.assertEqual(result.report.redacted_chars, 0)

    def test_default_preserves_repeated_financial_rows_and_punctuation(self):
        value = "季度 营收\n第一季度 100\n第一季度 100\n第二季度 100\n\n---"
        result = StandardTextCleaner().clean(value)
        self.assertEqual(result.text, value)
        self.assertEqual(result.report.duplicate_lines, 1)
        self.assertEqual(result.report.noise_lines, 2)
        self.assertEqual(result.report.line_count, 6)
        self.assertFalse(
            any(f.code.endswith("_removed") for f in result.report.findings)
        )

    def test_disabled_line_rules_preserve_blank_lines_and_line_endings(self):
        value = "营收 100\r\n\r\n\r\n---\r\n营收 100\r\n"
        result = StandardTextCleaner(CleaningPolicy(collapse_whitespace=False)).clean(
            value
        )
        self.assertEqual(result.text, value)

    def test_line_deduplication_is_exact_and_explicit(self):
        cleaner = StandardTextCleaner(
            CleaningPolicy(deduplicate_lines=True, collapse_whitespace=False)
        )
        result = cleaner.clean("营收 100\r\n营收 100\n 营收 100\n营收 100 \n净利 100")
        self.assertEqual(result.text, "营收 100\r\n 营收 100\n营收 100 \n净利 100")
        self.assertEqual(result.report.duplicate_lines, 1)
        self.assertEqual(result.text.count("100"), 4)

    def test_optional_noise_removal_preserves_numbers_and_financial_symbols(self):
        cleaner = StandardTextCleaner(
            CleaningPolicy(
                collapse_whitespace=False,
                remove_blank_lines=True,
                remove_punctuation_lines=True,
            )
        )
        result = cleaner.clean("营收\n \n---\n！！！\n-100.50\n+\n$\n100\n100")
        self.assertEqual(result.text, "营收\n-100.50\n+\n$\n100\n100")
        self.assertEqual(result.report.noise_lines, 3)
        self.assertEqual(result.report.duplicate_lines, 1)
        counts = {item.code: item.count for item in result.report.findings}
        self.assertEqual(counts["blank_lines_removed"], 1)
        self.assertEqual(counts["punctuation_lines_removed"], 2)

    def test_duplicate_and_noise_ratio_boundaries_measure_pre_removal_input(self):
        value = "row\nrow\n\n---"
        cleaner = StandardTextCleaner(
            CleaningPolicy(max_duplicate_line_ratio=1 / 3, max_noise_line_ratio=0.5)
        )
        result = cleaner.clean(value)
        self.assertEqual(result.report.nonblank_lines, 3)
        self.assertEqual(result.report.duplicate_lines, 1)
        self.assertEqual(result.report.noise_lines, 2)
        self.assertEqual(result.report.line_count, 4)
        for threshold in (
            {"max_duplicate_line_ratio": 0.32},
            {"max_noise_line_ratio": 0.49},
        ):
            with (
                self.subTest(threshold=threshold),
                self.assertRaises(CleaningError) as error,
            ):
                StandardTextCleaner(
                    CleaningPolicy(
                        deduplicate_lines=True,
                        remove_blank_lines=True,
                        remove_punctuation_lines=True,
                        **threshold,
                    )
                ).clean(value)
            self.assertEqual(error.exception.report.status, "rejected")

    def test_different_pii_lines_are_not_deduplicated_by_their_placeholders(self):
        result = StandardTextCleaner(
            CleaningPolicy(deduplicate_lines=True, max_redaction_ratio=1)
        ).clean("alice@example.com\nbobby@example.com")
        self.assertEqual(result.text, "[REDACTED_EMAIL]\n[REDACTED_EMAIL]")
        self.assertEqual(result.report.duplicate_lines, 0)
        self.assertEqual(result.report.redacted_chars, 34)

    def test_character_limit_rejections_have_safe_reports(self):
        for policy, value, code in (
            (CleaningPolicy(max_chars=3), "secret", "input_too_long"),
            (CleaningPolicy(min_chars=3), "a", "content_too_short"),
        ):
            with self.subTest(code=code), self.assertRaises(CleaningError) as error:
                StandardTextCleaner(policy).clean(value)
            report = error.exception.report
            self.assertEqual(report.status, "rejected")
            self.assertEqual(report.input_chars, len(value))
            self.assertIn(code, [f.code for f in report.findings])
            self.assertNotIn("secret", json.dumps(report.as_dict()))

    def test_policy_rejects_nonfinite_wrong_types_and_out_of_bounds(self):
        invalid = [
            {"min_chars": True},
            {"min_chars": -1},
            {"min_chars": 4, "max_chars": 3},
            {"max_chars": 2_000_001},
            {"max_chars": 0},
            {"max_chars": 12.0},
            {"custom_redaction_patterns": []},
            {"custom_redaction_patterns": (("bad email@x", "x"),)},
            {"custom_redaction_patterns": (("email", "x"),)},
            {"custom_redaction_patterns": (("secret", "[private"),)},
            {"custom_redaction_patterns": (("secret", "x{999999999999999999999999}"),)},
            {"custom_redaction_patterns": (("secret", "(" * 1024),)},
            {"custom_redaction_patterns": (("secret", ""),)},
            {"custom_redaction_patterns": (("secret", "x*"),)},
            {"custom_redaction_patterns": (("secret", "x" * 2049),)},
            {"custom_redaction_patterns": (("secret", "x"),) * 33},
            {"custom_redaction_patterns": (("same", "x"), ("same", "y"))},
        ]
        for name in (
            "normalize_unicode",
            "remove_control_chars",
            "collapse_whitespace",
            "redact_pii",
            "deduplicate_lines",
            "remove_blank_lines",
            "remove_punctuation_lines",
        ):
            invalid.extend({name: value} for value in (0, 1, "true", None))
        for name in (
            "max_redaction_ratio",
            "max_duplicate_line_ratio",
            "max_noise_line_ratio",
        ):
            invalid.extend(
                {name: value}
                for value in (
                    float("nan"),
                    float("inf"),
                    -0.1,
                    1.1,
                    True,
                    "0.5",
                    [],
                    1j,
                )
            )
        invalid.append({"max_redaction_ratio": None})
        for policy in invalid:
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                CleaningPolicy(**policy)


class PreparationQualityTests(unittest.TestCase):
    def setUp(self):
        self.raw = RawObject(
            "raw",
            "tenant",
            "source",
            "test.txt",
            "text/plain",
            b"raw",
            hashlib.sha256(b"raw").hexdigest(),
        )
        self.version = DocumentVersion(
            "version", "tenant", "source", "raw", "document", 1, "test", "text/plain"
        )

    def test_rejection_retains_failed_section_page_and_prior_counts_without_text(self):
        parser = SectionsParser(
            [
                ParsedSection("Safe financial context with revenue evidence.", 3),
                ParsedSection("alice@example.com", 7),
                ParsedSection("Unprocessed private section.", 9),
            ]
        )
        with self.assertRaises(CleaningError) as error:
            prepare_document(
                self.version, self.raw, parser, StandardTextCleaner(), TextChunker()
            )
        rejection = error.exception
        self.assertEqual(rejection.report.redacted_chars, 17)
        report = rejection.document_report
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report["failed_section_number"], 2)
        self.assertEqual(report["failed_page_number"], 7)
        self.assertEqual(report["section_count"], 3)
        self.assertEqual([s["section_number"] for s in report["sections"]], [1, 2])
        self.assertEqual([s["page_number"] for s in report["sections"]], [3, 7])
        for value in ("alice@example.com", "Safe financial", "Unprocessed private"):
            self.assertNotIn(value, json.dumps(report))
            self.assertNotIn(value, str(rejection))
        self.assertEqual(self.version.cleaned_text, "")

    def test_single_section_success_keeps_compatible_report_and_page_provenance(self):
        version, chunks = prepare_document(
            self.version,
            self.raw,
            SectionsParser([ParsedSection("Revenue 100", 4)]),
            StandardTextCleaner(),
            TextChunker(),
        )
        self.assertEqual(version.cleaning_report["policy_version"], "standard-text-v2")
        self.assertEqual(version.cleaning_report["section_number"], 1)
        self.assertEqual(version.cleaning_report["page_number"], 4)
        self.assertEqual(chunks[0].metadata["page_number"], 4)

    def test_legacy_error_message_is_not_copied_into_rejection_report(self):
        class LegacyCleaner:
            def clean(self, text):
                raise CleaningError("private document text must stay out of the report")

        with self.assertRaises(CleaningError) as error:
            prepare_document(
                self.version,
                self.raw,
                SectionsParser([ParsedSection("private", 2)]),
                LegacyCleaner(),
                TextChunker(),
            )
        report = error.exception.document_report
        self.assertEqual(report["failed_page_number"], 2)
        self.assertEqual(report["sections"][0]["policy_version"], "custom")
        self.assertNotIn("private", json.dumps(report))
        self.assertNotIn("private", str(error.exception))


class PausedRejectingCleaner:
    """Pause quality failure after lease claim so another executor can act."""

    def __init__(self):
        self.entered, self.release = Event(), Event()

    def clean(self, text):
        self.entered.set()
        if not self.release.wait(5):
            raise TimeoutError("Test did not release cleaner")
        return StandardTextCleaner(CleaningPolicy(min_chars=100)).clean("short")


class LifecycleQualityTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "quality.db"
        self.dbs = [SQLiteDatabase(path), SQLiteDatabase(path)]
        for db in self.dbs:
            self.addCleanup(db.close)
        self.stores = [SQLiteDataPlatformStore(db) for db in self.dbs]
        self.publisher = InMemoryIndexPublisher()
        self.services = [
            DataPlatformService(store, self.publisher) for store in self.stores
        ]
        self.owner = Principal("tenant", "owner")
        source = self.services[0].register_source(
            self.owner, name="Reports", kind=SourceKind.FILE
        )
        self.version, self.job = self.services[0].ingest_text(
            self.owner,
            source_id=source.id,
            document_key="report",
            name="report.txt",
            text="Business report with documented financial context and revenue evidence.",
        )

    def test_rejection_report_job_and_lineage_persist_across_database_reopen(self):
        self.services[0]._lifecycle.parser = SectionsParser(
            [
                ParsedSection("Revenue evidence for the current business period.", 1),
                ParsedSection("alice@example.com", 2),
            ]
        )
        with self.assertRaises(CleaningError):
            self.services[0].process_document(self.owner, self.version.id, self.job)
        self.dbs[0].close()
        db = SQLiteDatabase(Path(self.directory.name) / "quality.db")
        self.addCleanup(db.close)
        service = DataPlatformService(SQLiteDataPlatformStore(db), self.publisher)
        version = service.get_version(self.owner, self.version.id)
        self.assertEqual(version.status, DocumentStatus.DRAFT)
        self.assertEqual(version.cleaned_text, "")
        self.assertEqual(version.cleaning_report["status"], "rejected")
        self.assertEqual(version.cleaning_report["failed_page_number"], 2)
        self.assertEqual(version.cleaning_report["sections"][1]["redacted_chars"], 17)
        self.assertEqual(service.get_job(self.owner, self.job).status, JobStatus.FAILED)
        self.assertEqual(
            service.get_job(self.owner, self.job).error,
            "Document execution failed (CleaningError)",
        )
        self.assertIsNone(self.stores[1].get_lease(self.owner.tenant_id, self.job))
        events = [
            e
            for e in service.get_lineage(self.owner, self.version.id)
            if e.event_type == "cleaning_rejected"
        ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].metadata["cleaning_report"], version.cleaning_report)
        self.assertTrue(events[0].metadata["version_report_updated"])
        self.assertEqual(events[0].input_ids, (version.raw_object_id, version.id))
        self.assertNotIn("alice", json.dumps(events[0].metadata))
        self.assertEqual(self.publisher.published, {})
        self.assertEqual(
            self.stores[1].list_chunks(self.owner.tenant_id, version.id), []
        )

    def test_lineage_failure_rolls_back_report_job_and_lease_together(self):
        self.services[0]._lifecycle.cleaner = StandardTextCleaner(
            CleaningPolicy(min_chars=100)
        )
        original = self.stores[0].save_lineage

        def fail_rejection(event):
            if event.event_type == "cleaning_rejected":
                raise RuntimeError("simulated lineage outage")
            original(event)

        with (
            patch.object(self.stores[0], "save_lineage", side_effect=fail_rejection),
            self.assertRaisesRegex(RuntimeError, "simulated lineage outage"),
        ):
            self.services[0].process_document(self.owner, self.version.id, self.job)
        current = self.services[1].get_version(self.owner, self.version.id)
        self.assertEqual(current.cleaning_report, {})
        self.assertEqual(
            self.services[1].get_job(self.owner, self.job).status, JobStatus.RUNNING
        )
        self.assertIsNotNone(self.stores[1].get_lease(self.owner.tenant_id, self.job))

    def test_later_success_replaces_old_rejection_and_preserves_rejection_lineage(self):
        lifecycle = self.services[0]._lifecycle
        lifecycle.cleaner = StandardTextCleaner(CleaningPolicy(min_chars=100))
        with self.assertRaises(CleaningError):
            self.services[0].process_document(self.owner, self.version.id, self.job)
        self.services[0].retry_job(self.owner, self.job)
        lifecycle.cleaner = StandardTextCleaner()
        current = self.services[0].process_document(
            self.owner, self.version.id, self.job
        )
        self.assertEqual(current.status, DocumentStatus.PUBLISHED)
        self.assertEqual(current.cleaning_report["status"], "passed")
        self.assertEqual(
            [
                e.event_type
                for e in self.services[0].get_lineage(self.owner, self.version.id)
            ],
            ["ingested", "cleaning_rejected", "processed_and_published"],
        )

    def test_rejection_never_overwrites_an_already_published_result(self):
        published = self.services[0].process_document(
            self.owner, self.version.id, self.job
        )
        with self.stores[0].document_transaction(
            self.owner.tenant_id, self.version.document_key
        ):
            extra = self.services[0]._jobs.create(
                self.owner.tenant_id, "process_document", self.version.id
            )
        self.services[0]._lifecycle.cleaner = StandardTextCleaner(
            CleaningPolicy(min_chars=100)
        )
        with self.assertRaises(CleaningError):
            self.services[0].process_document(self.owner, self.version.id, extra.id)
        self.assertEqual(
            self.services[1].get_version(self.owner, self.version.id), published
        )
        self.assertEqual(
            self.services[1].get_job(self.owner, extra.id).status, JobStatus.FAILED
        )
        self.assertTrue(self.publisher.published[self.version.id])
        event = self.services[1].get_lineage(self.owner, self.version.id)[-1]
        self.assertEqual(event.event_type, "cleaning_rejected")
        self.assertFalse(event.metadata["version_report_updated"])

    def _expire_old_lease(self):
        lease = self.stores[1].get_lease(self.owner.tenant_id, self.job)
        with self.stores[1].document_transaction(
            self.owner.tenant_id, self.version.document_key
        ):
            self.stores[1].save_lease(
                replace(lease, expires_at=utc_now() - timedelta(seconds=1))
            )

    def test_stale_rejection_cannot_overwrite_new_execution_or_its_lease(self):
        paused = PausedRejectingCleaner()
        self.services[0]._lifecycle.cleaner = paused
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(
                self.services[0].process_document, self.owner, self.version.id, self.job
            )
            try:
                self.assertTrue(paused.entered.wait(3))
                self._expire_old_lease()
                with (
                    self.stores[1].document_guard(
                        self.owner.tenant_id, self.version.document_key
                    ),
                    self.stores[1].document_transaction(
                        self.owner.tenant_id, self.version.document_key
                    ),
                ):
                    lease = self.services[1]._jobs.claim(
                        self.owner.tenant_id, self.job, seconds=120
                    )
            finally:
                paused.release.set()
            with self.assertRaises(LeaseLost):
                old.result(timeout=3)
        self.assertEqual(
            self.stores[1].get_lease(self.owner.tenant_id, self.job), lease
        )
        self.assertEqual(
            self.services[1].get_job(self.owner, self.job).status, JobStatus.RUNNING
        )
        self.assertEqual(
            self.services[1].get_version(self.owner, self.version.id).cleaning_report,
            {},
        )
        self.assertEqual(
            [
                e.event_type
                for e in self.services[1].get_lineage(self.owner, self.version.id)
            ],
            ["ingested"],
        )

    def test_stale_rejection_cannot_overwrite_new_owner_success(self):
        paused = PausedRejectingCleaner()
        self.services[0]._lifecycle.cleaner = paused
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(
                self.services[0].process_document, self.owner, self.version.id, self.job
            )
            try:
                self.assertTrue(paused.entered.wait(3))
                self._expire_old_lease()
                published = self.services[1].process_document(
                    self.owner, self.version.id, self.job
                )
            finally:
                paused.release.set()
            with self.assertRaises(LeaseLost):
                old.result(timeout=3)
        self.assertEqual(
            self.services[1].get_version(self.owner, self.version.id), published
        )
        self.assertEqual(
            self.services[1].get_job(self.owner, self.job).status, JobStatus.SUCCEEDED
        )
        self.assertFalse(
            any(
                e.event_type == "cleaning_rejected"
                for e in self.services[1].get_lineage(self.owner, self.version.id)
            )
        )

    def test_tombstone_is_preserved_when_paused_cleaning_later_rejects(self):
        paused = PausedRejectingCleaner()
        self.services[0]._lifecycle.cleaner = paused
        with ThreadPoolExecutor(max_workers=1) as pool:
            old = pool.submit(
                self.services[0].process_document, self.owner, self.version.id, self.job
            )
            try:
                self.assertTrue(paused.entered.wait(3))
                self.services[1].delete_version(self.owner, self.version.id)
            finally:
                paused.release.set()
            with self.assertRaises(CleaningError):
                old.result(timeout=3)
        current = self.services[1].get_version(self.owner, self.version.id)
        self.assertEqual(current.status, DocumentStatus.DELETED)
        self.assertEqual(current.cleaning_report, {})
        self.assertEqual(
            self.services[1].get_job(self.owner, self.job).status, JobStatus.CANCELLED
        )
        self.assertFalse(
            any(
                e.event_type == "cleaning_rejected"
                for e in self.services[1].get_lineage(self.owner, self.version.id)
            )
        )


if __name__ == "__main__":
    unittest.main()
