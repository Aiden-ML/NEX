"""Compare real local BGE-M3/Qdrant retrieval with the published BM25 baseline.

Only loopback services and existing model weights are used. The official public
source snapshot and development cases are reused without altering labels or K.
Each invocation creates independent SQLite state and a dedicated Qdrant collection;
state is retained for inspection. Never point this command at a shared collection.
"""

import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import httpx
from benchmark_business_retrieval import (
    ROOT,
    candidate_fingerprint,
    digest,
    load_inputs,
    publish_sources,
    score_evidence,
    summarize,
    validate_anchors,
)

from agentic_rag.contracts import Principal, RetrievalRequest
from agentic_rag.data_platform.qdrant import HttpEmbeddingProvider, QdrantIndexPublisher
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import SQLiteDatabase, SQLiteDataPlatformStore
from agentic_rag.retrieval.published import PublishedRetriever
from agentic_rag.retrieval.qdrant import QdrantRetriever


class LocalEmbeddingCache:
    """Cache actual local vectors by exact model digest and input UTF-8 bytes.

    This is an evaluator cache, not a production embedding implementation. The
    cache refuses nonfinite or wrong-dimension vectors and retains model identity.
    Counters distinguish reused vectors from actual HTTP embedding requests.
    """

    def __init__(self, directory, model_digest):
        self.path = directory / "bge-m3-vectors.json"
        self.model_digest = model_digest
        saved = (
            json.loads(self.path.read_text(encoding="utf-8"))
            if self.path.exists()
            else {}
        )
        if saved and saved["model_digest"] != model_digest:
            raise ValueError("Embedding model changed; use a new cache directory")
        self.provider = HttpEmbeddingProvider(
            "http://127.0.0.1:11434/v1", "bge-m3:latest", dimension=1024, timeout=180
        )
        self.vectors = saved.get("vectors", {})
        self.http_calls = self.created = self.hits = 0

    def embed(self, texts):
        keys = [hashlib.sha256(text.encode("utf-8")).hexdigest() for text in texts]
        missing = {
            key: text
            for key, text in zip(keys, texts, strict=True)
            if key not in self.vectors
        }
        if missing:
            vectors = self.provider.embed(list(missing.values()))
            self.http_calls += 1
            self.created += len(vectors)
            for key, vector in zip(missing, vectors, strict=True):
                self._validate(vector)
                self.vectors[key] = vector
            self.path.write_text(
                json.dumps(
                    {"model_digest": self.model_digest, "vectors": self.vectors}
                ),
                encoding="utf-8",
            )
        self.hits += len(keys) - len(missing)
        result = [self.vectors[key] for key in keys]
        for vector in result:
            self._validate(vector)
        return result

    @staticmethod
    def _validate(vector):
        if len(vector) != 1024 or any(not math.isfinite(value) for value in vector):
            raise ValueError("Invalid cached local embedding")
        if sum(value * value for value in vector) <= 0:
            raise ValueError("Zero local embedding")

    def close(self):
        self.provider.close()


def local_model():
    """Require already installed BGE-M3; do not pull, translate or call a paid API."""
    response = httpx.get("http://127.0.0.1:11434/api/tags", timeout=10)
    response.raise_for_status()
    item = next(
        (row for row in response.json()["models"] if row["name"] == "bge-m3:latest"),
        None,
    )
    if item is None:
        raise ValueError(
            "Existing local bge-m3:latest is required; no download is performed"
        )
    return {key: item[key] for key in ("name", "digest", "size")}


async def run(args):
    """Publish real chunks and rank the same cases with both production retrievers."""
    model = local_model()
    inputs = ROOT / "evals/business"
    cache = ROOT / "data/business-statements-v1"
    sources, cases, manifest = load_inputs(inputs, cache)
    before = candidate_fingerprint()
    script_hash = digest(Path(__file__))
    args.output.mkdir(parents=True, exist_ok=True)
    run_id = uuid4().hex[:12]
    directory = args.output / run_id
    directory.mkdir()
    embedder = LocalEmbeddingCache(args.output, model["digest"])
    collection = "nex_business_" + run_id
    publisher = QdrantIndexPublisher(
        "http://127.0.0.1:55446", collection, embedder, dimension=1024
    )
    database = SQLiteDatabase(directory / "state.db")
    try:
        data = DataPlatformService(SQLiteDataPlatformStore(database), publisher)
        owner = Principal("public-financial-vector-development", "analyst")
        principals = {
            "owner": owner,
            "denied": Principal(owner.tenant_id, "unauthorized"),
            "foreign": Principal("another-company", owner.user_id),
        }
        started = perf_counter()
        versions = publish_sources(data, owner, sources, cache)
        publication_seconds = perf_counter() - started
        chunks = validate_anchors(data, owner, versions, cases)
        version_keys = {version.id: key for key, version in versions.items()}
        arms, traces = {}, []
        for name, retriever in (
            ("bm25_published_chunks", PublishedRetriever(data)),
            ("qdrant_dense_bge_m3", QdrantRetriever(data, publisher)),
        ):
            rows = []
            for case in cases:
                started = perf_counter()
                result = await retriever.search(
                    RetrievalRequest(case["prompt"], limit=10),
                    principals[case["access"]],
                )
                row = {
                    "id": case["id"],
                    "category": case["category"],
                    "language": case["language"],
                    "access": case["access"],
                    "latency_ms": (perf_counter() - started) * 1000,
                    "status": result.status,
                    "score": score_evidence(case, result.evidence, version_keys),
                    "retrieved": [
                        {
                            "source_id": version_keys.get(
                                item.metadata.get("document_version_id")
                            ),
                            "ordinal": item.metadata.get("chunk_ordinal"),
                            "metadata": dict(item.metadata),
                            "content_sha256": hashlib.sha256(
                                item.content.encode()
                            ).hexdigest(),
                        }
                        for item in result.evidence
                    ],
                }
                rows.append(row)
                traces.append(
                    {
                        "arm": name,
                        "id": case["id"],
                        "prompt": case["prompt"],
                        "evidence": [
                            {
                                "id": item.id,
                                "title": item.title,
                                "content": item.content,
                                "metadata": dict(item.metadata),
                            }
                            for item in result.evidence
                        ],
                    }
                )
            arms[name] = {
                "overall": summarize(rows),
                "by_language": {
                    language: summarize(
                        [row for row in rows if row["language"] == language]
                    )
                    for language in sorted({row["language"] for row in rows})
                },
                "cases": rows,
            }
            print(
                json.dumps({"arm": name, "overall": arms[name]["overall"]}), flush=True
            )
        report = {
            "kind": "real_local_embedding_qdrant_development_comparison",
            "candidate": before,
            "script_sha256": script_hash,
            "dataset_sha256": digest(inputs / "cases-v1.jsonl"),
            "snapshot": manifest,
            "model": model,
            "scope": {
                "k": 10,
                "chunk_counts": {key: len(value) for key, value in chunks.items()},
                "embedding_input": "version.name + newline + persisted chunk.text; document_title_and_chunk_v1",
                "paid_calls": 0,
                "held_out": False,
                "independent_human_review": False,
                "generation_quality": "NOT_RUN",
                "pipeshub_managed_route": "NOT_RUN",
            },
            "services": {
                "qdrant_url": "http://127.0.0.1:55446",
                "collection": collection,
                "sqlite": str(directory / "state.db"),
            },
            "publication_seconds": publication_seconds,
            "embedding_observation": {
                "http_calls": embedder.http_calls,
                "created_vectors": embedder.created,
                "cache_hits": embedder.hits,
            },
            "arms": arms,
        }
        if before["sha256"] != candidate_fingerprint()[
            "sha256"
        ] or script_hash != digest(Path(__file__)):
            raise RuntimeError(
                "Candidate changed; retain partial state but rerun comparison"
            )
        (directory / "results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (directory / "retrieval-traces.jsonl").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in traces) + "\n",
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "result": str(directory / "results.json"),
                    "candidate": before["sha256"],
                }
            ),
            flush=True,
        )
    finally:
        database.close()
        publisher.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "data/business-vector-v1")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
