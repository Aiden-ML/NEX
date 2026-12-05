"""Canonicalize citation spacing only for evidence available to this execution."""

import re
from collections.abc import Collection

_CITATION = re.compile(r"\[证据:([^\]]+)\]")


def normalize_citations(
    answer: str, available_ids: Collection[str]
) -> tuple[str, tuple[str, ...]]:
    """Return the answer and ordered unique citation IDs without granting evidence.

    Strip surrounding whitespace only when the resulting ID belongs to the
    current evidence set. Unknown IDs and their original markers remain intact
    so callers can reject them. Internal whitespace is never removed. Empty
    markers remain unchanged and do not become valid citations. This function
    checks identity only; it does not verify that evidence supports a claim.
    """

    def canonicalize(match: re.Match[str]) -> str:
        evidence_id = match.group(1).strip()
        if evidence_id and evidence_id in available_ids:
            return f"[证据:{evidence_id}]"
        return match.group(0)

    normalized = _CITATION.sub(canonicalize, answer)
    return normalized, tuple(dict.fromkeys(_CITATION.findall(normalized)))
