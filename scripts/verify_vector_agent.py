"""Exercise autonomous rag_search with an existing free local model and real vectors.

This bounded development probe uses public benchmark state. It does not change
saved model services or call a hosted provider. Recorded value presence is a
diagnostic, not independent factual scoring or a held-out quality estimate.
"""

import argparse
import asyncio
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import httpx
from benchmark_business_retrieval import candidate_fingerprint

from agentic_rag.agent.service import AgentService
from agentic_rag.capabilities.contracts import CapabilityError
from agentic_rag.capabilities.executor import CapabilityExecutor
from agentic_rag.capabilities.search import register_rag_search
from agentic_rag.contracts import Principal
from agentic_rag.data_platform.qdrant import HttpEmbeddingProvider, QdrantIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.providers.model import ModelConnection
from agentic_rag.retrieval.qdrant import QdrantRetriever

ROOT = Path(__file__).resolve().parents[1]


async def run(directory, record_name, model, reasoning_effort):
    """Run four fixed questions with caller-scoped tools and normal Agent generation."""
    before = candidate_fingerprint()
    if Path(record_name).name != record_name or not record_name.endswith(".json"):
        raise ValueError("Record name must be a JSON basename")
    if (directory / record_name).exists():
        raise ValueError("Probe record already exists; use a new record name")
    async with httpx.AsyncClient(timeout=10) as client:
        tags = await client.get("http://127.0.0.1:11434/api/tags")
    tags.raise_for_status()
    identity = next(
        (item for item in tags.json()["models"] if item["name"] == model), None
    )
    if identity is None:
        raise ValueError(
            "The explicitly selected model must be installed locally; no pull is performed"
        )
    source = json.loads((directory / "results.json").read_text(encoding="utf-8"))
    cases = {
        item["id"]: item
        for item in (
            json.loads(line)
            for line in (ROOT / "evals/business/cases-v1.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        )
    }
    collection = source["services"]["collection"]
    if not collection.startswith("nex_business_"):
        raise ValueError("Isolated public benchmark state is required")
    publisher = QdrantIndexPublisher(
        "http://127.0.0.1:55446",
        collection,
        HttpEmbeddingProvider(
            "http://127.0.0.1:11434/v1", "bge-m3:latest", dimension=1024, timeout=120
        ),
        dimension=1024,
    )
    database = SQLiteDatabase(directory / "state.db")
    rows = []
    try:
        data = DataPlatformService(SQLiteDataPlatformStore(database), publisher)
        executor = CapabilityExecutor(
            [register_rag_search(QdrantRetriever(data, publisher))]
        )
        agent = AgentService(
            executor,
            ModelConnection(
                "http://127.0.0.1:11434/v1",
                model,
                "local-no-secret",
                extra_body={"reasoning_effort": reasoning_effort}
                if reasoning_effort
                else {},
            ),
            max_iterations=3,
            max_tokens=1536,
            timeout_seconds=120,
        )
        for case_id in ("business-001", "business-002", "business-045", "business-048"):
            case = cases[case_id]
            principal = Principal(
                "public-financial-vector-development",
                "analyst" if case["access"] == "owner" else "unauthorized",
            )
            try:
                execution = await agent.ask(case["prompt"], principal)
                row = {
                    "case_id": case_id,
                    "access": case["access"],
                    "run_id": execution.run_id,
                    "status": execution.status,
                    "answer": execution.response.answer,
                    "evidence": [asdict(item) for item in execution.response.evidence],
                    "trace": [asdict(item) for item in execution.response.trace],
                    "prompt_tokens": execution.prompt_tokens,
                    "completion_tokens": execution.completion_tokens,
                    "warnings": execution.warnings,
                    "rag_search_called": any(
                        item.tool_name == "rag_search"
                        for item in execution.response.trace
                    ),
                    "claim_support": "NOT_INDEPENDENTLY_REVIEWED",
                }
            except CapabilityError as error:
                observation = getattr(error, "trace", None)
                row = {
                    "case_id": case_id,
                    "status": "error",
                    "error_type": type(error).__name__,
                    "code": error.code,
                    "run_id": getattr(error, "run_id", None),
                    "trace": [asdict(observation)] if observation else [],
                    "rag_search_called": None,
                }
            except Exception as error:  # noqa: BLE001 - retain bounded probe failures without provider bodies
                row = {
                    "case_id": case_id,
                    "status": "error",
                    "error_type": type(error).__name__,
                }
            rows.append(row)
            print(
                json.dumps(
                    {
                        key: row.get(key)
                        for key in (
                            "case_id",
                            "run_id",
                            "status",
                            "rag_search_called",
                            "prompt_tokens",
                            "completion_tokens",
                        )
                    }
                ),
                flush=True,
            )
            record = {
                "kind": "real_local_autonomous_agent_development_probe",
                "model": {"name": model, "digest": identity["digest"]},
                "reasoning_effort": reasoning_effort,
                "paid_calls": 0,
                "model_service_configuration_changed": False,
                "retrieval_candidate": source["candidate"]["sha256"],
                "agent_candidate": before,
                "script_sha256": hashlib.sha256(
                    Path(__file__).read_bytes()
                ).hexdigest(),
                "retrieval_limit": "actual model-chosen limits retained in each rag_search trace; not a K=10 quality comparison",
                "cases": rows,
                "browser": "NOT_RUN",
                "independent_human_review": False,
            }
            (directory / record_name).write_text(
                json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        if before["sha256"] != candidate_fingerprint()["sha256"]:
            raise RuntimeError("Agent source changed during the local probe")
    finally:
        database.close()
        publisher.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--record-name", default="agent-results.json")
    parser.add_argument(
        "--model", required=True, help="Exact already installed Ollama model name"
    )
    parser.add_argument("--reasoning-effort", choices=("none", "low", "medium", "high"))
    args = parser.parse_args()
    asyncio.run(
        run(
            args.directory.resolve(),
            args.record_name,
            args.model,
            args.reasoning_effort,
        )
    )
