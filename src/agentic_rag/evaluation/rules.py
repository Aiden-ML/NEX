"""Bounded, declarative answer checks with immutable evaluator provenance."""

import json
import math
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from agentic_rag.evaluation.contracts import MetricResult, TraceRun

CUSTOM_METRIC = re.compile(r"custom:evalpreset_[0-9a-f]{32}\Z")


class AnswerRule(BaseModel):
    """Fixed algorithms only: no Python, regex, network access or executable plugins.

    Text matching uses literal terms and optional Unicode casefold. Exact text
    ignores outer whitespace only. JSON requires one object without duplicate
    keys or non-finite numbers. Invalid/oversized output fails the rule.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["contains_all", "excludes_all", "exact_text", "json_object"]
    terms: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        default_factory=list, max_length=20
    )
    case_sensitive: StrictBool = True

    @model_validator(mode="after")
    def valid_terms(self):
        count = len(self.terms)
        if self.kind == "json_object" and count:
            raise ValueError("JSON object checks do not accept text terms")
        if self.kind == "exact_text" and count != 1:
            raise ValueError("Exact text requires one term")
        if self.kind in ("contains_all", "excludes_all") and not count:
            raise ValueError("Text checks require at least one literal term")
        if len(set(self.terms)) != count:
            raise ValueError("Repeated terms are not allowed")
        return self


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _nonfinite(value):
    raise ValueError("Non-finite JSON number")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def score_answer_rules(trace: TraceRun, evaluators: tuple[dict, ...]):
    """Score successful answers with the exact saved definitions; errors never receive pass credit."""
    if trace.status not in ("success", "partial"):
        return ()
    results = []
    for evaluator in evaluators:
        rule = AnswerRule.model_validate(evaluator["payload"])
        answer = trace.answer.strip()
        passed = False
        if len(answer) <= 200000:
            if rule.kind == "json_object":
                try:
                    passed = isinstance(
                        json.loads(
                            answer,
                            object_pairs_hook=_object,
                            parse_constant=_nonfinite,
                            parse_float=_finite_float,
                        ),
                        dict,
                    )
                except (ValueError, RecursionError):
                    passed = False
            else:
                terms = rule.terms
                if not rule.case_sensitive:
                    answer, terms = (
                        answer.casefold(),
                        [term.casefold() for term in terms],
                    )
                if rule.kind == "contains_all":
                    passed = all(term in answer for term in terms)
                elif rule.kind == "excludes_all":
                    passed = all(term not in answer for term in terms)
                else:
                    passed = answer == terms[0]
        results.append(
            MetricResult(
                f"custom:{evaluator['id']}",
                float(passed),
                f"answer_rule_v1:{evaluator['id']}",
                {"evaluator": evaluator},
            )
        )
    return tuple(results)
