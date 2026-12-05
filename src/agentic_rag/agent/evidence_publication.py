"""Publish evidence-required answers only when their citation identities resolve."""

from collections.abc import Collection
from dataclasses import dataclass

from agentic_rag.agent.citations import normalize_citations


@dataclass(frozen=True, slots=True)
class PublishedAnswer:
    """Public answer plus an explicit diagnostic for withheld model output."""

    answer: str
    cited_ids: tuple[str, ...]
    code: str | None = None
    unverified_answer: str | None = None


def publish_answer(
    answer: str, available_ids: Collection[str], *, require_evidence: bool
) -> PublishedAnswer:
    """Normalize citations and withhold unsupported output on opted-in paths.

    This validates evidence presence and citation identity, not factual support.
    A valid citation can still accompany an incorrect claim. Non-opted-in paths
    retain their existing answer behavior. No model calls or evidence are added.
    """
    normalized, cited = normalize_citations(answer, available_ids)
    code = None
    if require_evidence:
        if not available_ids:
            code = "missing_evidence"
        elif any(item not in available_ids for item in cited):
            code = "invalid_citation"
        elif not cited:
            code = "missing_citation"
    if code is None:
        return PublishedAnswer(normalized, cited)
    message = (
        "当前未取得可支持回答的资料，无法根据现有证据完成回答。"
        if code == "missing_evidence"
        else "本次回答未提供可核验的资料引用，暂不发布未经验证的内容。"
    )
    return PublishedAnswer(message, cited, code, normalized)
