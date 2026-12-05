"""Deterministic, policy-driven data cleaning for enterprise ingestion.

The pipeline never writes over raw input. It returns a cleaned value plus a
machine-readable quality report. Reports contain counts and rule identifiers,
not the sensitive values that were redacted.
"""

import math
import re
import unicodedata
from dataclasses import dataclass, replace

from agentic_rag.data_platform.cleaning_rules import inspect_lines


class CleaningError(ValueError):
    """Safe quality rejection, optionally with section and document reports.

    Reports contain rule identifiers, counts and provenance, never source text.
    Legacy cleaners may still raise this error with only a message.
    """

    def __init__(
        self,
        message: str,
        *,
        report: "CleaningReport | None" = None,
        document_report: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message)
        self.report = report
        self.document_report = document_report


class CleaningDependencyError(CleaningError):
    """Cleaning could not run; distinguish a provider outage from quality rejection."""


@dataclass(frozen=True, slots=True)
class CleaningPolicy:
    """Validated worker-owned policy; document metadata cannot override it.

    Exact line deduplication and noise removal are opt-in. Line ratios measure
    the input to those rules, before any removal: duplicates / nonblank lines,
    and (blank + punctuation-only lines) / all lines. Optional limits are disabled
    by default. Redaction uses replaced character lengths / original input chars.
    """

    normalize_unicode: bool = True
    remove_control_chars: bool = True
    collapse_whitespace: bool = True
    redact_pii: bool = True
    min_chars: int = 1
    max_chars: int = 2_000_000
    max_redaction_ratio: float = 0.35
    custom_redaction_patterns: tuple[tuple[str, str], ...] = ()
    deduplicate_lines: bool = False
    remove_blank_lines: bool = False
    remove_punctuation_lines: bool = False
    max_duplicate_line_ratio: float | None = None
    max_noise_line_ratio: float | None = None

    def __post_init__(self) -> None:
        for name in (
            "normalize_unicode",
            "remove_control_chars",
            "collapse_whitespace",
            "redact_pii",
            "deduplicate_lines",
            "remove_blank_lines",
            "remove_punctuation_lines",
        ):
            if type(getattr(self, name)) is not bool:
                raise ValueError("cleaning switches must be booleans")
        if (
            type(self.min_chars) is not int
            or type(self.max_chars) is not int
            or not 0 <= self.min_chars <= self.max_chars <= 2_000_000
            or self.max_chars == 0
        ):
            raise ValueError("cleaning character limits are invalid")
        for name in (
            "max_redaction_ratio",
            "max_duplicate_line_ratio",
            "max_noise_line_ratio",
        ):
            value = getattr(self, name)
            if value is None and name != "max_redaction_ratio":
                continue
            if (
                type(value) not in (int, float)
                or not 0 <= value <= 1
                or not math.isfinite(value)
            ):
                raise ValueError("cleaning ratios must be finite numbers in [0, 1]")
        patterns = self.custom_redaction_patterns
        if type(patterns) is not tuple or len(patterns) > 32:
            raise ValueError("custom patterns must be a tuple with at most 32 rules")
        codes = {"email", "phone_cn", "id_card_cn"}
        for rule in patterns:
            if (
                type(rule) is not tuple
                or len(rule) != 2
                or type(rule[0]) is not str
                or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", rule[0])
                or rule[0] in codes
                or type(rule[1]) is not str
                or not 1 <= len(rule[1]) <= 2048
            ):
                raise ValueError("custom redaction rule is invalid")
            try:
                compiled = re.compile(rule[1])
            except (re.error, OverflowError, RecursionError):
                raise ValueError("custom redaction pattern is invalid") from None
            if compiled.search("") is not None:
                raise ValueError("custom redaction patterns must consume characters")
            codes.add(rule[0])


@dataclass(frozen=True, slots=True)
class CleaningFinding:
    """Quality or transformation finding without raw sensitive content."""

    code: str
    severity: str
    count: int
    message: str


@dataclass(frozen=True, slots=True)
class PreprocessingProof:
    """Verified remote transformation metadata, without text or connection secrets.

    Hashes describe the remote step, before the local PII and quality policy.
    They bind a provider's response to this request; they are not attestations of
    the provider's implementation or independent proof of operator execution.
    """

    engine: str
    engine_version: str
    profile: str
    operators: tuple[str, ...]
    upstream_revision: str
    input_sha256: str
    output_sha256: str
    input_chars: int
    output_chars: int

    def as_dict(self) -> dict[str, object]:
        """Return JSON-compatible, audit-safe metadata for durable reports."""
        return {
            "engine": self.engine,
            "engine_version": self.engine_version,
            "profile": self.profile,
            "operators": list(self.operators),
            "upstream_revision": self.upstream_revision,
            "input_sha256": self.input_sha256,
            "output_sha256": self.output_sha256,
            "input_chars": self.input_chars,
            "output_chars": self.output_chars,
        }


@dataclass(frozen=True, slots=True)
class CleaningReport:
    """Audit-safe summary of one cleaning execution."""

    policy_version: str
    input_chars: int
    output_chars: int
    redacted_chars: int
    findings: tuple[CleaningFinding, ...] = ()
    line_count: int = 0
    nonblank_lines: int = 0
    duplicate_lines: int = 0
    noise_lines: int = 0
    preprocessors: tuple[PreprocessingProof, ...] = ()

    @property
    def status(self) -> str:
        return (
            "rejected"
            if any(item.severity == "error" for item in self.findings)
            else "passed"
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "policy_version": self.policy_version,
            "input_chars": self.input_chars,
            "output_chars": self.output_chars,
            "redacted_chars": self.redacted_chars,
            "line_count": self.line_count,
            "nonblank_lines": self.nonblank_lines,
            "duplicate_lines": self.duplicate_lines,
            "noise_lines": self.noise_lines,
            "status": self.status,
            "findings": [
                {
                    "code": item.code,
                    "severity": item.severity,
                    "count": item.count,
                    "message": item.message,
                }
                for item in self.findings
            ],
            "preprocessors": [item.as_dict() for item in self.preprocessors],
        }


@dataclass(frozen=True, slots=True)
class CleaningResult:
    """Cleaned text and its audit-safe report."""

    text: str
    report: CleaningReport


class StandardTextCleaner:
    """Run the platform's deterministic text-cleaning policy."""

    _EMAIL_LOCAL = r"[A-Za-z0-9._%+-]"
    _PII_PATTERNS = (
        (
            "email",
            # A failed address check consumes the entire local-part run. No
            # later start within that run can change the domain check.
            re.compile(
                rf"(?P<address>{_EMAIL_LOCAL}++@[A-Za-z0-9.-]+\.[A-Za-z]{{2,}})"
                rf"|{_EMAIL_LOCAL}++"
            ),
            "[REDACTED_EMAIL]",
        ),
        ("phone_cn", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"), "[REDACTED_PHONE]"),
        (
            "id_card_cn",
            re.compile(r"(?<![0-9Xx])\d{17}[0-9Xx](?![0-9Xx])"),
            "[REDACTED_ID]",
        ),
    )

    def __init__(self, policy: CleaningPolicy | None = None) -> None:
        self.policy = policy or CleaningPolicy()

    def with_redactions(self, patterns: tuple[tuple[str, str], ...]):
        """Clone the deployment policy with additive trusted rules; never mutate shared workers."""
        return StandardTextCleaner(
            replace(
                self.policy,
                custom_redaction_patterns=self.policy.custom_redaction_patterns
                + patterns,
            )
        )

    def clean(self, text: str) -> CleaningResult:
        """Return cleaned text or raise CleaningError with an audit-safe report.

        Existing redaction placeholders are opaque to every subsequent pattern.
        Line rules run before redaction so distinct PII rows never become false
        duplicates merely because their replacement placeholders are identical.
        """

        if not isinstance(text, str):
            raise TypeError("Cleaning input must be text")
        input_chars = len(text)
        if input_chars > self.policy.max_chars:
            raise CleaningError(
                "input exceeds the configured character limit",
                report=CleaningReport(
                    "standard-text-v2",
                    input_chars,
                    0,
                    0,
                    (
                        CleaningFinding(
                            "input_too_long",
                            "error",
                            1,
                            "Input exceeds character limit",
                        ),
                    ),
                ),
            )
        value = text
        findings: list[CleaningFinding] = []

        if self.policy.normalize_unicode:
            normalized = unicodedata.normalize("NFKC", value)
            if normalized != value:
                findings.append(
                    CleaningFinding(
                        "unicode_normalized", "info", 1, "Unicode normalized"
                    )
                )
            value = normalized

        if self.policy.remove_control_chars:
            value, count = re.subn(r"[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]", "", value)
            if count:
                findings.append(
                    CleaningFinding(
                        "control_chars_removed",
                        "info",
                        count,
                        "Control characters removed",
                    )
                )

        lines = inspect_lines(
            value,
            deduplicate=self.policy.deduplicate_lines,
            remove_blank=self.policy.remove_blank_lines,
            remove_punctuation=self.policy.remove_punctuation_lines,
        )
        value = lines.text
        for code, count in lines.findings:
            findings.append(CleaningFinding(code, "info", count, "Line rule count"))
        for code, count, total, threshold in (
            (
                "duplicate_line_ratio_too_high",
                lines.duplicate_lines,
                lines.nonblank_lines,
                self.policy.max_duplicate_line_ratio,
            ),
            (
                "noise_line_ratio_too_high",
                lines.noise_lines,
                lines.line_count,
                self.policy.max_noise_line_ratio,
            ),
        ):
            if threshold is not None and total and count / total > threshold:
                findings.append(
                    CleaningFinding(
                        code, "error", count, "Line ratio exceeds threshold"
                    )
                )

        if self.policy.collapse_whitespace:
            value, count = re.subn(r"[ \t]+", " ", value)
            value, newline_count = re.subn(r"\n{3,}", "\n\n", value)
            value = value.strip()
            if count or newline_count:
                findings.append(
                    CleaningFinding(
                        "whitespace_normalized",
                        "info",
                        count + newline_count,
                        "Whitespace normalized",
                    )
                )

        redacted_chars = 0
        if self.policy.redact_pii:
            for code, pattern, replacement in self._PII_PATTERNS:
                if code == "email" and "@" not in value:
                    continue
                value, count, char_count = _redact(
                    value,
                    pattern,
                    replacement,
                    match_group="address" if code == "email" else 0,
                )
                if count:
                    redacted_chars += char_count
                    findings.append(
                        CleaningFinding(
                            code, "warning", count, f"{code} values redacted"
                        )
                    )
            for code, pattern_text in self.policy.custom_redaction_patterns:
                pattern = re.compile(pattern_text)
                value, count, char_count = _redact(value, pattern, "[REDACTED_CUSTOM]")
                if count:
                    redacted_chars += char_count
                    findings.append(
                        CleaningFinding(
                            code, "warning", count, "Custom pattern values redacted"
                        )
                    )

        if len(value) < self.policy.min_chars:
            findings.append(
                CleaningFinding(
                    "content_too_short",
                    "error",
                    1,
                    "Cleaned content is empty or too short",
                )
            )
        if (
            input_chars
            and redacted_chars / input_chars > self.policy.max_redaction_ratio
        ):
            findings.append(
                CleaningFinding(
                    "redaction_ratio_too_high",
                    "error",
                    redacted_chars,
                    "Redaction ratio exceeds the configured threshold",
                )
            )
        report = CleaningReport(
            policy_version="standard-text-v2",
            input_chars=input_chars,
            output_chars=len(value),
            redacted_chars=redacted_chars,
            findings=tuple(findings),
            line_count=lines.line_count,
            nonblank_lines=lines.nonblank_lines,
            duplicate_lines=lines.duplicate_lines,
            noise_lines=lines.noise_lines,
        )
        if report.status == "rejected":
            raise CleaningError(
                "cleaning quality gate rejected the document", report=report
            )
        return CleaningResult(text=value, report=report)


# Only markers this cleaner actually emits are opaque. Arbitrary source text
# such as [REDACTED_13812345678] must not hide PII inside a forged marker.
_PLACEHOLDER = re.compile(r"\[REDACTED_(?:EMAIL|PHONE|ID|CUSTOM)\]")


def _redact(
    value: str,
    pattern: re.Pattern[str],
    replacement: str,
    *,
    match_group: str | int = 0,
) -> tuple[str, int, int]:
    """Redact unprotected spans independently; placeholders cannot hide nearby PII.

    Even a broad custom pattern cannot consume a marker and thereby suppress
    replacement of the surrounding text. A nonparticipating or empty match
    group preserves the original match and does not contribute to the counts.
    When a capture is named, it must cover the whole matched text to replace.
    """
    parts = []
    cursor = count = char_count = 0

    def redact_match(match):
        nonlocal count, char_count
        start, end = match.span(match_group)
        if start == end:
            return match.group(0)
        count += 1
        char_count += end - start
        return replacement

    for placeholder in _PLACEHOLDER.finditer(value):
        parts.extend(
            (
                pattern.sub(redact_match, value[cursor : placeholder.start()]),
                placeholder.group(0),
            )
        )
        cursor = placeholder.end()
    parts.append(pattern.sub(redact_match, value[cursor:]))
    return "".join(parts), count, char_count
