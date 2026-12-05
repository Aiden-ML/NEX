"""Known citation spacing can change without legitimizing stale or invented IDs."""

import unittest
from types import SimpleNamespace

from fast_agent.types import LlmStopReason

from agentic_rag.agent.citations import normalize_citations
from agentic_rag.agent.native import NativeAgent
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Evidence, Principal
from agentic_rag.providers.model import ModelConnection


class CitationNormalizationTests(unittest.TestCase):
    def test_only_current_known_ids_are_normalized_and_deduplicated(self):
        answer = (
            "A [证据: current ] B [证据:\ncurrent\t] C [证据: stale ] D [证据:cur rent]"
        )
        normalized, cited = normalize_citations(answer, {"current"})
        self.assertEqual(
            "A [证据:current] B [证据:current] C [证据: stale ] D [证据:cur rent]",
            normalized,
        )
        self.assertEqual(("current", " stale ", "cur rent"), cited)

    def test_empty_or_missing_evidence_never_creates_a_valid_citation(self):
        answer = "A [证据:] B [证据: ] C [证据: old-id ]"
        normalized, cited = normalize_citations(answer, ())
        self.assertEqual(answer, normalized)
        self.assertEqual((" ", " old-id "), cited)


class NativeCitationTests(unittest.IsolatedAsyncioTestCase):
    async def test_child_answer_and_trace_share_normalized_current_citation(self):
        child = NativeAgent(
            CapabilityExecutor([]),
            ModelConnection("https://example.test", "model", "fixture"),
            128,
            1,
            Principal("one", "alice"),
            "child",
            "",
        )
        answers = iter(("Fact [证据: current ]", "Old fact [证据: current ]"))

        async def generate(_):
            answer = next(answers)
            return SimpleNamespace(
                all_text=lambda: answer, stop_reason=LlmStopReason.END_TURN
            )

        child.agent = SimpleNamespace(usage_accumulator=None, generate=generate)
        first = await child.invoke(
            "one", evidence=(Evidence("current", "Title", "Fact"),)
        )
        self.assertEqual("success", first.status)
        self.assertEqual("Fact [证据:current]", first.response.answer)
        self.assertEqual(
            first.response.answer, first.response.trace[-1].metadata["answer"]
        )
        second = await child.invoke(
            "two", evidence=(Evidence("replacement", "Title", "New fact"),)
        )
        self.assertEqual("partial", second.status)
        self.assertEqual("Old fact [证据: current ]", second.response.answer)
        self.assertEqual(
            second.response.answer, second.response.trace[-1].metadata["answer"]
        )


if __name__ == "__main__":
    unittest.main()
