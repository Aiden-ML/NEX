"""Compare local generation on recorded hits before/after HTML header preservation.

This component probe reuses public recorded retrieval hits, not a live Qdrant
query. It calls the real evidence-only Agent generation path with an explicitly
installed free local model. Inputs/outputs are retained; there is no accuracy
score or automatic claim-support verdict. New variants are exposed development
cases, not an independent held-out set. It never changes saved model services.
"""

import argparse
import asyncio
import hashlib
import json
from dataclasses import asdict, replace
from pathlib import Path

import httpx
from benchmark_business_retrieval import candidate_fingerprint

from agentic_rag.agent.service import AgentService
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Evidence, Principal, RetrievalResult
from agentic_rag.data_platform.html_parsing import parse_html
from agentic_rag.data_platform.parsing import ParseLimits
from agentic_rag.providers.local_research import evidence_synthesis_message
from agentic_rag.providers.model import ModelConnection

ROOT = Path(__file__).resolve().parents[1]


class RecordedRetriever:
    """Replay public recorded hits to isolate generation, not measure fresh retrieval."""

    method = "recorded_public_hits_fixture"

    def __init__(self, evidence):
        self.evidence = evidence

    async def search(self, request, principal):
        return RetrievalResult(request.query, self.evidence[: request.limit])


def context_evidence(evidence, source):
    """Replace recorded HTML rows by the same source line, retaining probe lineage."""
    sections = parse_html(source, ParseLimits())["sections"]
    by_line = {item["source_locator"]["line"]: item for item in sections}
    updated = []
    for item in evidence:
        if item.metadata.get("document_key") != "msft-income-fy25":
            updated.append(item)
            continue
        section = by_line[item.metadata["source_locator"]["line"]]
        content = section["text"]
        # These are newly derived probe snapshots, not changed persisted chunk IDs.
        identity = hashlib.sha256((item.id + "\n" + content).encode()).hexdigest()[:32]
        updated.append(
            replace(
                item,
                id="contextprobe_" + identity,
                content=content,
                metadata={
                    "kind": "public_html_context_probe",
                    "recorded_evidence_id": item.id,
                    "source_locator": section["source_locator"],
                    "source_sha256": hashlib.sha256(source).hexdigest(),
                },
            )
        )
    return tuple(updated)


async def run(record_path, output, model, surface):
    """Run a bounded paired case and four variants, preserving every actual response."""
    if output.exists():
        raise ValueError("Output must be a new directory; prior results are immutable")
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get("http://127.0.0.1:11434/api/tags")
    response.raise_for_status()
    identity = next(item for item in response.json()["models"] if item["name"] == model)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    original = next(
        item for item in record["cases"] if item["case_id"] == "business-002"
    )
    before = tuple(Evidence(**item) for item in original["evidence"])
    source = (ROOT / "data/business-statements-v1/msft-income-fy25.html").read_bytes()
    after = context_evidence(before, source)
    cases = (
        (
            "original-before",
            "微软2024财年净利润是多少百万美元？请使用2025年公布的利润表中的2024比较列。",
            before,
        ),
        (
            "original-after",
            "微软2024财年净利润是多少百万美元？请使用2025年公布的利润表中的2024比较列。",
            after,
        ),
        (
            "year-2025",
            "根据所给利润表，微软2025财年净利润是多少？保留原表金额单位。",
            after,
        ),
        (
            "year-2023",
            "根据所给利润表，微软2023财年净利润是多少？保留原表金额单位。",
            after,
        ),
        (
            "english-2024",
            "What was Microsoft's fiscal 2024 net income, in the original table units? Use the comparative column.",
            after,
        ),
        (
            "missing-2027",
            "What was Microsoft's actual fiscal 2027 net income? If the supplied table lacks that year, say so without substituting a different period.",
            after,
        ),
    )
    candidate = candidate_fingerprint()
    script = Path(__file__).read_bytes()
    script_sha256 = hashlib.sha256(script).hexdigest()
    output.mkdir(parents=True)
    (output / "probe-script.py").write_bytes(script)
    connection = ModelConnection(
        "http://127.0.0.1:11434/v1",
        model,
        "local-no-secret",
        extra_body={"reasoning_effort": "none", "temperature": 0, "seed": 23},
    )
    agent = AgentService(
        CapabilityExecutor(()),
        connection,
        timeout_seconds=120,
        max_iterations=1,
        max_tokens=1024,
        allow_general_chat=True,
    )
    rows = []
    for case_id, query, evidence in cases:
        message = evidence_synthesis_message(query, evidence)
        row = {
            "id": case_id,
            "query": query,
            "input_evidence": [asdict(item) for item in evidence],
            "message_sha256": hashlib.sha256(message.encode()).hexdigest(),
        }
        try:
            principal = Principal("public-context-probe", "analyst")
            if surface == "agent":
                autonomous = AgentService(
                    CapabilityExecutor(
                        [register_rag_search(RecordedRetriever(evidence))]
                    ),
                    connection,
                    timeout_seconds=120,
                    max_iterations=3,
                    max_tokens=1024,
                )
                execution = await autonomous.ask(query, principal)
            else:
                execution = await agent.synthesize(message, evidence, principal)
            row.update(
                answer=execution.response.answer,
                status=execution.status,
                stop_reason=execution.response.stop_reason,
                trace=[asdict(item) for item in execution.response.trace],
                prompt_tokens=execution.prompt_tokens,
                completion_tokens=execution.completion_tokens,
                warnings=execution.warnings,
                rag_search_called=any(
                    item.tool_name == "rag_search" for item in execution.response.trace
                ),
            )
        except CapabilityError as error:
            row.update(
                status="error",
                error_type=type(error).__name__,
                code=getattr(error, "code", None),
            )
        rows.append(row)
        report = {
            "kind": "real_local_generation_on_recorded_retrieval_evidence",
            "surface": surface,
            "model": {"name": model, "digest": identity["digest"]},
            "request_options": {
                "reasoning_effort": "none",
                "temperature": 0,
                "seed": 23,
            },
            "candidate": candidate,
            "script_sha256": script_sha256,
            "input_record_sha256": hashlib.sha256(record_path.read_bytes()).hexdigest(),
            "paid_calls": 0,
            "live_vector_retrieval": False,
            "browser": "NOT_RUN",
            "independent_review": False,
            "claim_support": "NOT_AUTOMATICALLY_SCORED",
            "cases": rows,
        }
        (output / "results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps({"id": case_id, "status": row["status"]}), flush=True)
    if candidate["sha256"] != candidate_fingerprint()["sha256"]:
        raise RuntimeError("Source changed during the probe; results need revalidation")
    if hashlib.sha256(Path(__file__).read_bytes()).hexdigest() != script_sha256:
        raise RuntimeError("Probe script changed during generation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--model", required=True, help="An exact already installed local model name"
    )
    parser.add_argument(
        "--surface", choices=("synthesis", "agent"), default="synthesis"
    )
    args = parser.parse_args()
    asyncio.run(
        run(args.record.resolve(), args.output.resolve(), args.model, args.surface)
    )
