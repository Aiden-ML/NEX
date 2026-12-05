"""Measure published-chunk retrieval on frozen public financial development cases.

This command uses the actual parser, cleaner, SQLite publication and ACL service.
It never calls a model or a paid embedding endpoint. Cached originals are immutable:
download once with --download, inspect them, then reuse the snapshot without network.
The overlap arm is a diagnostic baseline, not a production vector retriever.
"""

import argparse
import asyncio
import hashlib
import json
import math
import platform
import re
import statistics
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from time import perf_counter

import httpx

from agentic_rag.contracts import Evidence, Principal, RetrievalRequest, RetrievalResult
from agentic_rag.data_platform.catalog_contracts import CatalogQuery
from agentic_rag.data_platform.contracts import DocumentStatus, SourceKind
from agentic_rag.data_platform.service import DataPlatformService
from agentic_rag.persistence.sqlite import (
    SQLiteDatabase,
    SQLiteDataPlatformStore,
    SQLiteIndexPublisher,
)
from agentic_rag.retrieval.published import PublishedRetriever, _terms

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    """Return the SHA256 of the exact bytes consumed by this run."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize(text):
    """Ignore source layout whitespace, but preserve every number and word."""
    return re.sub(r"\s+", "", text).casefold()


def percentile(values, quantile):
    """Use nearest-rank percentiles; callers must supply a nonempty sample."""
    return sorted(values)[max(0, math.ceil(len(values) * quantile) - 1)]


def candidate_fingerprint():
    """Hash local source bytes because HEAD alone cannot identify dirty candidates."""
    files = sorted(
        [
            *ROOT.joinpath("src").rglob("*.py"),
            *ROOT.joinpath("evals/business").glob("*"),
        ]
        + [Path(__file__), ROOT / "pyproject.toml"]
    )
    hashes = {
        path.relative_to(ROOT).as_posix(): digest(path)
        for path in files
        if path.is_file()
    }
    return {
        "head": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "sha256": hashlib.sha256(
            json.dumps(hashes, sort_keys=True).encode()
        ).hexdigest(),
        "files": hashes,
    }


def load_inputs(directory, cache, *, download=False):
    """Validate cases and pin downloads by SHA256; fail on snapshot drift.

    Original files and download metadata stay in the ignored cache. A normal run
    performs no network calls. Delete nothing on a failed or changed download.
    """
    sources = json.loads((directory / "sources-v1.json").read_text(encoding="utf-8"))[
        "sources"
    ]
    cases = [
        json.loads(line)
        for line in (directory / "cases-v1.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    identifiers = [case["id"] for case in cases]
    if len(set(identifiers)) != len(identifiers) or not cases:
        raise ValueError("Cases require nonempty unique IDs")
    source_ids = {source["id"] for source in sources}
    for case in cases:
        if case["access"] not in {"owner", "denied", "foreign"}:
            raise ValueError("Invalid access scenario")
        if case["answerable"] and not case["evidence"]:
            raise ValueError("Answerable cases require reference evidence")
        for reference in case["evidence"]:
            if (
                reference["source_id"] not in source_ids
                or not reference["anchor"].strip()
            ):
                raise ValueError("Invalid reference anchor")
    cache.mkdir(parents=True, exist_ok=True)
    manifest_path = cache / "snapshot.json"
    manifest = (
        json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest_path.exists()
        else {}
    )
    for source in sources:
        name = source["filename"]
        if Path(name).name != name:
            raise ValueError("Snapshot filenames must be basenames")
        path = cache / name
        if not path.exists():
            if not download:
                raise ValueError(
                    "Snapshot missing; explicitly download public sources first"
                )
            if not source["url"].startswith("https://"):
                raise ValueError("Public sources require HTTPS")
            response = httpx.get(source["url"], follow_redirects=True, timeout=45)
            response.raise_for_status()
            path.write_bytes(response.content)
        checksum = digest(path)
        previous = manifest.get(source["id"])
        if previous and (
            previous["sha256"] != checksum or previous["url"] != source["url"]
        ):
            raise ValueError(
                "Source snapshot changed; create a separate snapshot directory"
            )
        manifest[source["id"]] = {
            "url": source["url"],
            "sha256": checksum,
            "size": path.stat().st_size,
        }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return sources, cases, manifest


def publish_sources(data, owner, sources, cache):
    """Parse and publish original PDF/HTML bytes through the real data service."""
    source = data.register_source(
        owner, name="Public company statements", kind=SourceKind.FILE
    )
    versions = {}
    for item in sources:
        version, job = data.ingest_file(
            owner,
            source_id=source.id,
            document_key=item["id"],
            name=item["title"],
            content=(cache / item["filename"]).read_bytes(),
            content_type="application/pdf" if item["format"] == "pdf" else "text/html",
            metadata={
                "source_url": item["url"],
                "snapshot_sha256": digest(cache / item["filename"]),
            },
        )
        version = data.process_document(owner, version.id, job)
        if version.status != DocumentStatus.PUBLISHED:
            raise RuntimeError("Source did not reach published status")
        versions[item["id"]] = version
        print(json.dumps({"published": item["id"]}), flush=True)
    return versions


def validate_anchors(data, owner, versions, cases):
    """Reject broken labels before scoring; do not repair labels from rankings."""
    chunks = {
        key: data.published_chunks(owner, version.id)
        for key, version in versions.items()
    }
    for case in cases:
        for reference in case["evidence"]:
            anchor = normalize(reference["anchor"])
            if not any(
                anchor in normalize(chunk.text)
                for chunk in chunks[reference["source_id"]]
            ):
                raise ValueError(
                    f"Unresolved anchor: {case['id']} / {reference['source_id']} / {reference['anchor']}"
                )
    return chunks


class OverlapBaseline:
    """Rank identical published chunks by unique token overlap under current ACLs."""

    def __init__(self, data):
        self.data = data

    async def search(self, request, principal):
        return await asyncio.to_thread(self._search, request, principal)

    def _search(self, request, principal):
        terms = set(_terms(request.query)[:128])
        candidates = []
        for entry in self.data.catalog.documents(
            principal, CatalogQuery(status=DocumentStatus.PUBLISHED, limit=100)
        ).items:
            version = self.data.get_chat_reference(principal, entry.id)
            for chunk in self.data.published_chunks(principal, version.id):
                score = len(
                    terms.intersection(_terms(version.name + "\n" + chunk.text))
                )
                if score:
                    candidates.append((score, version, chunk))
        candidates.sort(key=lambda row: (-row[0], row[1].document_key, row[2].ordinal))
        evidence = []
        for score, version, chunk in candidates[: request.limit]:
            try:
                self.data.get_chat_reference(principal, version.id)
            except (KeyError, PermissionError):
                continue
            evidence.append(
                Evidence(
                    chunk.id,
                    version.name,
                    chunk.text[:8000],
                    score=score,
                    metadata={
                        **dict(chunk.metadata),
                        "document_version_id": version.id,
                    },
                )
            )
        return RetrievalResult(request.query, tuple(evidence))


def score_evidence(case, evidence, version_keys):
    """Measure required reference spans, not citation-ID validity or answer truth.

    No-answer cases have no retrieval correctness score: returning nearby content
    does not demonstrate whether a generator will refuse an unsupported claim.
    """
    references = case["evidence"]
    hits, ranks = [], []
    for reference in references:
        matched = [
            index + 1
            for index, item in enumerate(evidence)
            if version_keys.get(item.metadata.get("document_version_id"))
            == reference["source_id"]
            and normalize(reference["anchor"]) in normalize(item.content)
        ]
        hits.append(bool(matched))
        ranks.extend(matched)
    return {
        "reference_span_recall_at_10": sum(hits) / len(hits) if hits else None,
        "all_reference_spans_at_10": all(hits) if hits else None,
        "reciprocal_first_reference_rank": 1 / min(ranks)
        if ranks
        else (0.0 if references else None),
        "acl_leak": bool(evidence) if case["access"] != "owner" else None,
        "matched_references": hits,
    }


def summarize(rows):
    """Keep absence of answer-level quality visible in every aggregate."""
    positive = [
        row for row in rows if row["score"]["reference_span_recall_at_10"] is not None
    ]
    denied = [row for row in rows if row["access"] != "owner"]
    return {
        "cases": len(rows),
        "answerable_cases": len(positive),
        "mean_reference_span_recall_at_10": statistics.mean(
            row["score"]["reference_span_recall_at_10"] for row in positive
        )
        if positive
        else None,
        "all_reference_spans_at_10_rate": statistics.mean(
            row["score"]["all_reference_spans_at_10"] for row in positive
        )
        if positive
        else None,
        "mean_reciprocal_first_reference_rank": statistics.mean(
            row["score"]["reciprocal_first_reference_rank"] for row in positive
        )
        if positive
        else None,
        "acl_scenarios": len(denied),
        "acl_leaks": sum(row["score"]["acl_leak"] for row in denied),
        "latency_p50_ms": percentile([row["latency_ms"] for row in rows], 0.5),
        "latency_p95_ms": percentile([row["latency_ms"] for row in rows], 0.95),
        "missed_case_ids": [
            row["id"]
            for row in positive
            if not row["score"]["all_reference_spans_at_10"]
        ],
        "answer_correctness": "NOT_RUN",
        "claim_support": "NOT_RUN",
        "refusal_accuracy": "NOT_RUN",
    }


async def measure_capacity(retriever, owner, cases, *, count):
    """Measure bounded in-process concurrency, never label it HTTP/load/soak evidence."""
    prompts = [case["prompt"] for case in cases if case["answerable"]]
    groups = []
    for workers in (1, 5, 10):
        semaphore = asyncio.Semaphore(workers)

        async def one(index, limiter=semaphore):
            async with limiter:
                started = perf_counter()
                try:
                    result = await retriever.search(
                        RetrievalRequest(prompts[index % len(prompts)], limit=10), owner
                    )
                    return (perf_counter() - started) * 1000, result.status
                except (OSError, ValueError, KeyError, RuntimeError) as error:
                    return (perf_counter() - started) * 1000, type(error).__name__

        started = perf_counter()
        results = await asyncio.gather(*(one(index) for index in range(count)))
        elapsed = perf_counter() - started
        groups.append(
            {
                "workers": workers,
                "requests": count,
                "wall_seconds": elapsed,
                "requests_per_second": count / elapsed,
                "p50_ms": percentile([row[0] for row in results], 0.5),
                "p95_ms": percentile([row[0] for row in results], 0.95),
                "statuses": dict(Counter(row[1] for row in results)),
            }
        )
        print(json.dumps({"capacity": groups[-1]}), flush=True)
    return groups


async def run(args):
    """Run all cases with isolated state; save raw passages only in ignored output."""
    sources, cases, manifest = load_inputs(
        args.inputs, args.cache, download=args.download
    )
    before = candidate_fingerprint()
    with tempfile.TemporaryDirectory(prefix="nex-business-") as folder:
        database = SQLiteDatabase(Path(folder) / "public-statements.db")
        try:
            data = DataPlatformService(
                SQLiteDataPlatformStore(database), SQLiteIndexPublisher(database)
            )
            owner = Principal("public-statements", "analyst")
            principals = {
                "owner": owner,
                "denied": Principal(owner.tenant_id, "unauthorized"),
                "foreign": Principal("other-company", owner.user_id),
            }
            versions = publish_sources(data, owner, sources, args.cache)
            chunks = validate_anchors(data, owner, versions, cases)
            version_keys = {version.id: key for key, version in versions.items()}
            arms, traces = {}, []
            for name, retriever in (
                ("bm25_published_chunks", PublishedRetriever(data)),
                ("token_overlap", OverlapBaseline(data)),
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
                                "ordinal": item.metadata.get(
                                    "chunk_ordinal", item.metadata.get("ordinal")
                                ),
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
                    json.dumps({"arm": name, "summary": arms[name]["overall"]}),
                    flush=True,
                )
            capacity = (
                await measure_capacity(
                    PublishedRetriever(data), owner, cases, count=args.capacity_requests
                )
                if args.capacity_requests
                else []
            )
            report = {
                "kind": "public_financial_development_retrieval",
                "candidate": before,
                "dataset_sha256": digest(args.inputs / "cases-v1.jsonl"),
                "snapshot": manifest,
                "environment": {
                    "python": platform.python_version(),
                    "platform": platform.platform(),
                    "processor": platform.processor(),
                },
                "scope": {
                    "k": 10,
                    "chunking": "production defaults: max_chars=1200 overlap_chars=120; parser sections retained",
                    "source_count": len(sources),
                    "chunk_counts": {key: len(value) for key, value in chunks.items()},
                    "paid_calls": 0,
                    "held_out": False,
                    "independent_human_review": False,
                    "vector_comparison": "NOT_RUN",
                    "performance_boundary": "in-process SQLite service calls; no HTTP, embedding, LLM, production scale or soak",
                },
                "arms": arms,
                "capacity": capacity,
            }
        finally:
            database.close()
    after = candidate_fingerprint()
    if before["sha256"] != after["sha256"]:
        raise RuntimeError(
            "Candidate changed during benchmark; rerun on stable content"
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    args.cache.joinpath("retrieval-traces.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in traces) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "report": str(args.output),
                "candidate_sha256": before["sha256"],
                "arms": {key: value["overall"] for key, value in arms.items()},
                "capacity": capacity,
            },
            ensure_ascii=False,
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=ROOT / "evals/business")
    parser.add_argument(
        "--cache", type=Path, default=ROOT / "data/business-statements-v1"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "data/business-statements-v1/retrieval-results.json",
    )
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--capacity-requests", type=int, default=0)
    args = parser.parse_args()
    if not 0 <= args.capacity_requests <= 1000:
        parser.error("capacity requests must be between 0 and 1000 per group")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
