"""Repeated child invocations must record deltas rather than cumulative tokens."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from fast_agent.llm.provider_types import Provider
from fast_agent.llm.usage_tracking import (
    CompletionTokenUsage,
    PromptTokenUsage,
    TurnUsage,
    UsageAccumulator,
    UsageSchema,
)
from fast_agent.types import LlmStopReason

from agentic_rag.agent.native import NativeAgent
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Principal
from agentic_rag.providers.model import ModelConnection


class NativeUsageTests(unittest.IsolatedAsyncioTestCase):
    async def test_two_child_calls_record_each_actual_delta_once(self):
        receipts = Mock()
        child = NativeAgent(
            CapabilityExecutor([]),
            ModelConnection("https://example.test", "model", "fixture"),
            1024,
            8,
            Principal("one", "alice"),
            "child",
            "",
            receipts,
        )
        usage = UsageAccumulator()

        async def generate(_):
            usage.add_turn(
                TurnUsage(
                    provider=Provider.GENERIC,
                    usage_schema=UsageSchema.OPENAI_CHAT,
                    model="model",
                    prompt=PromptTokenUsage(total=100),
                    completion=CompletionTokenUsage(total=20),
                )
            )
            return SimpleNamespace(
                all_text=lambda: "Fixture answer", stop_reason=LlmStopReason.END_TURN
            )

        child.agent = SimpleNamespace(usage_accumulator=usage, generate=generate)
        first = await child.invoke("one")
        second = await child.invoke("two")
        self.assertNotEqual(first.run_id, second.run_id)
        self.assertEqual((100, 20), (first.prompt_tokens, first.completion_tokens))
        self.assertEqual((100, 20), (second.prompt_tokens, second.completion_tokens))
        self.assertEqual(
            [(100, 20), (100, 20)], [call.args[-2:] for call in receipts.call_args_list]
        )

    async def test_unknown_prior_usage_does_not_hide_current_known_usage(self):
        child = NativeAgent(
            CapabilityExecutor([]),
            ModelConnection("https://example.test", "model", "fixture"),
            1024,
            1,
            Principal("one", "alice"),
            "child",
            "",
        )
        usage = UsageAccumulator()
        for values in ({}, {"prompt_tokens": 100, "completion_tokens": 20}):

            async def generate(_, values=values):
                usage.add_turn(
                    TurnUsage(
                        provider=Provider.GENERIC,
                        usage_schema=UsageSchema.OPENAI_CHAT,
                        model="model",
                        prompt=PromptTokenUsage(total=values.get("prompt_tokens")),
                        completion=CompletionTokenUsage(
                            total=values.get("completion_tokens")
                        ),
                    )
                )
                return SimpleNamespace(
                    all_text=lambda: "Fixture answer",
                    stop_reason=LlmStopReason.END_TURN,
                )

            child.agent = SimpleNamespace(usage_accumulator=usage, generate=generate)
            result = await child.invoke("one")
            self.assertEqual(
                (values.get("prompt_tokens"), values.get("completion_tokens")),
                (result.prompt_tokens, result.completion_tokens),
            )

    async def test_generation_error_is_not_replaced_by_usage_arithmetic(self):
        child = NativeAgent(
            CapabilityExecutor([]),
            ModelConnection("https://example.test", "model", "fixture"),
            1024,
            1,
            Principal("one", "alice"),
            "child",
            "",
        )

        async def generate(_):
            raise RuntimeError("original generation failure")

        child.agent = SimpleNamespace(
            usage_accumulator=UsageAccumulator(), generate=generate
        )
        with self.assertRaisesRegex(RuntimeError, "original generation failure"):
            await child.invoke("one")
