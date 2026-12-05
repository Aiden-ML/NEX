"""Immutable per-case score snapshots, separate from legacy summary rows."""

import json
from dataclasses import asdict
from hashlib import sha256

from agentic_rag.evaluation.contracts import EvaluationResult, MetricResult


def result_signature(run):
    """Bind snapshots to the exact run definition, excluding timestamp round trips."""
    fields = asdict(run)
    fields.pop("created_at")
    return sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()


def initialize_results(database):
    """Add the snapshot table without rewriting legacy run rows or scoring history."""
    database.execute("""CREATE TABLE IF NOT EXISTS evaluation_result_snapshots (
        run_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,signature TEXT NOT NULL,
        results_json TEXT NOT NULL)""")


def save_results(database, run, results, save_run):
    """Commit a new summary and case scores atomically; never replace a snapshot."""
    with database.document_transaction(run.tenant_id, "evaluation-run:" + run.id):
        if database.fetch_all(
            "SELECT run_id FROM evaluation_result_snapshots WHERE run_id=?", (run.id,)
        ):
            raise ValueError("Scored evaluation runs are immutable")
        save_run(run)
        database.execute(
            "INSERT INTO evaluation_result_snapshots VALUES (?,?,?,?)",
            (
                run.id,
                run.tenant_id,
                result_signature(run),
                json.dumps([asdict(item) for item in results]),
            ),
        )


def load_results(database, run):
    """Return original scores, or None for legacy runs; mismatched summaries fail closed."""
    rows = database.fetch_all(
        "SELECT signature,results_json FROM evaluation_result_snapshots WHERE run_id=? AND tenant_id=?",
        (run.id, run.tenant_id),
    )
    if not rows:
        return None
    row = rows[0]
    if row["signature"] != result_signature(run):
        raise ValueError("Evaluation summary no longer matches its score snapshot")
    return tuple(
        EvaluationResult(
            **{
                **item,
                "metrics": tuple(MetricResult(**metric) for metric in item["metrics"]),
            }
        )
        for item in json.loads(row["results_json"])
    )
