"""Run one ledger-reserved synthesis request using a server-only model on stdin.

Prepare retrieval snapshots and a paid-evaluation ledger first. This command
never discovers credentials, retries a failed call or approves a full run.
It uses the production evidence-only Agent path, not autonomous tool selection.
"""

import argparse
import asyncio
import hashlib
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

from agentic_rag.agent.service import AgentService
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.contracts import Evidence, Principal
from agentic_rag.evaluation.metrics import _number_values
from agentic_rag.providers.local_research import evidence_synthesis_message
from agentic_rag.providers.model import ModelConnection


def value_present(value, answer):
    """Check numeric magnitude/sign only; units and period need separate review."""
    expected = {number for number, _ in _number_values(value)}
    observed = {number for number, _ in _number_values(answer)}
    return bool(expected) and expected <= observed


def verify_freeze(root, directory):
    """Reject changed inputs before a paid request; return the frozen receipt hash."""
    receipt = directory / "freeze.json"
    for name, expected in json.loads(receipt.read_text(encoding="utf-8")).items():
        path = (root / name).resolve()
        if (
            not path.is_relative_to(root)
            or hashlib.sha256(path.read_bytes()).hexdigest() != expected
        ):
            raise ValueError("Frozen pilot input changed")
    return hashlib.sha256(receipt.read_bytes()).hexdigest()


async def run(args, connection):
    """Consume one existing reservation; write an explicit failure if inference fails."""
    records = json.loads((args.directory / "pilot.json").read_text(encoding="utf-8"))
    attempt = next(
        (item for item in records["attempts"] if item["attempt"] == args.attempt), None
    )
    if not attempt or records["status"] != "reserved":
        raise ValueError("A valid reserved pilot attempt is required")
    ledger = json.loads((args.directory / "spend.json").read_text(encoding="utf-8"))
    if not any(item["attempt"] == args.attempt for item in ledger["reserved"]):
        raise ValueError("Attempt is no longer reserved in the spend ledger")
    if attempt["model"] not in {
        "deepseek-v4.1-flash-1017#bm25",
        "deepseek-v4.1-flash-1017#overlap",
    }:
        raise ValueError("Unexpected pilot arm")
    output = args.directory / (args.attempt + ".json")
    if output.exists():
        raise ValueError("Attempt already ran; automatic retries are forbidden")
    arm = (
        "bm25_published_chunks"
        if attempt["model"].endswith("#bm25")
        else "token_overlap"
    )
    case_id = ("business-001", "business-044", "business-048")[attempt["row"] - 1]
    root = Path(__file__).resolve().parents[1]
    freeze_hash = verify_freeze(root, args.directory)
    cases = {
        item["id"]: item
        for item in (
            json.loads(line)
            for line in (root / "evals/business/cases-v1.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        )
    }
    trace_bytes = (args.directory.parent / "retrieval-traces.jsonl").read_bytes()
    source = next(
        item
        for item in (json.loads(line) for line in trace_bytes.decode().splitlines())
        if item["arm"] == arm and item["id"] == case_id
    )
    titles = {
        item["id"]: item["title"]
        for item in json.loads(
            (root / "evals/business/sources-v1.json").read_text(encoding="utf-8")
        )["sources"]
    }
    evidence = tuple(
        Evidence(
            item["id"],
            titles.get(
                item["metadata"].get("document_key"), "Financial statement passage"
            ),
            item["content"],
            metadata=item["metadata"],
        )
        for item in source["evidence"]
    )
    message = evidence_synthesis_message(source["prompt"], evidence)
    # A UTF-8 byte bound conservatively bounds text tokens, leaving instruction overhead.
    if len(message.encode()) > 29000:
        raise ValueError("Input exceeds the reserved 32000-token planning budget")
    report = {
        "attempt": args.attempt,
        "case_id": case_id,
        "arm": arm,
        "configured_route": connection.model,
        "trace_sha256": hashlib.sha256(trace_bytes).hexdigest(),
        "kind": "real_evidence_only_synthesis_pilot",
        "independent_human_review": False,
        "invoice_cost_usd": None,
        "freeze_sha256": freeze_hash,
    }
    output.write_text(
        json.dumps({**report, "status": "started_unknown_cost"}), encoding="utf-8"
    )
    started = perf_counter()
    try:
        agent = AgentService(
            CapabilityExecutor(()),
            connection,
            max_tokens=8192,
            max_iterations=1,
            timeout_seconds=120,
            allow_general_chat=True,
        )
        result = await agent.synthesize(
            message, evidence, Principal("financial-passages", "analyst")
        )
        cited = re.findall(r"\[证据:([^\]]+)\]", result.response.answer)
        supplied = {item.id for item in evidence}
        report.update(
            {
                "status": result.status,
                "run_id": result.run_id,
                "answer": result.response.answer,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
                "warnings": result.warnings,
                "supplied_ids": sorted(supplied),
                "cited_ids": cited,
                "available_citation_ids_only": all(item in supplied for item in cited),
                "required_citations_present": bool(cited)
                if cases[case_id]["answerable"]
                else not cited,
                "expected_values_present": [
                    value_present(value, result.response.answer)
                    for value in cases[case_id]["expected_values"]
                ],
                "observed_trace": [asdict(item) for item in result.response.trace],
            }
        )
    except Exception as error:  # noqa: BLE001 - preserve failed paid attempts without reflecting provider bodies
        report.update({"status": "error", "error_type": type(error).__name__})
    report["latency_ms"] = (perf_counter() - started) * 1000
    report["frozen_inputs_unchanged"] = (
        verify_freeze(root, args.directory) == freeze_hash
    )
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                key: report.get(key)
                for key in (
                    "attempt",
                    "case_id",
                    "status",
                    "run_id",
                    "prompt_tokens",
                    "completion_tokens",
                    "expected_values_present",
                    "available_citation_ids_only",
                    "latency_ms",
                )
            },
            ensure_ascii=False,
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--attempt", required=True)
    args = parser.parse_args()
    connection = ModelConnection(**json.load(sys.stdin))
    asyncio.run(run(args, connection))


if __name__ == "__main__":
    main()
