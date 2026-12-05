"""Opt-in exact line rules; never infer duplicate financial records by similarity."""

import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class LineInspection:
    """Internal transformed text and audit counts, without retaining removed rows."""

    text: str
    line_count: int
    nonblank_lines: int
    duplicate_lines: int
    noise_lines: int
    findings: tuple[tuple[str, int], ...]


def inspect_lines(
    text: str, *, deduplicate: bool, remove_blank: bool, remove_punctuation: bool
) -> LineInspection:
    """Inspect pre-redaction lines and apply only enabled removal rules.

    Equality includes leading/trailing spaces, excluding only the line ending.
    Whitespace-only lines are blank. Punctuation-only means every nonwhitespace
    character has a Unicode P category; numbers, signs and currency symbols are
    not guessed to be noise. Input line endings on retained rows are preserved.
    Duplicate ratios count additional occurrences among all nonblank input rows.
    """
    rows = text.splitlines(keepends=True)
    retained = []
    seen = set()
    nonblank = duplicates = blanks = punctuation = 0
    removed_duplicates = removed_blanks = removed_punctuation = 0
    for row in rows:
        line = row.rstrip("\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
        content = line.strip()
        if not content:
            blanks += 1
            if remove_blank:
                removed_blanks += 1
                continue
        else:
            nonblank += 1
            is_punctuation = all(
                char.isspace() or unicodedata.category(char).startswith("P")
                for char in content
            )
            is_duplicate = line in seen
            seen.add(line)
            if is_duplicate:
                duplicates += 1
            if is_punctuation:
                punctuation += 1
            if is_punctuation and remove_punctuation:
                removed_punctuation += 1
                continue
            if is_duplicate and deduplicate:
                removed_duplicates += 1
                continue
        retained.append(row)
    counts = (
        ("duplicate_lines_detected", duplicates),
        ("blank_lines_detected", blanks),
        ("punctuation_lines_detected", punctuation),
        ("duplicate_lines_removed", removed_duplicates),
        ("blank_lines_removed", removed_blanks),
        ("punctuation_lines_removed", removed_punctuation),
    )
    return LineInspection(
        "".join(retained),
        len(rows),
        nonblank,
        duplicates,
        blanks + punctuation,
        tuple((code, count) for code, count in counts if count),
    )
