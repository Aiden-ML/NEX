"""Decode the shared SQLite and PostgreSQL evaluation row format."""

from collections.abc import Mapping
from datetime import datetime
from json import loads
from sqlite3 import Row
from typing import Any

from agentic_rag.evaluation.contracts import (
    EvaluationCase,
    EvaluationRun,
    MetricResult,
    QualityGate,
    TraceRun,
    TraceStep,
    TraceStepKind,
)


def evaluation_case(row: Row | Mapping[str, Any]) -> EvaluationCase:
    """Restore one case and its structured reference data."""
    return EvaluationCase(
        row["id"],
        row["dataset_id"],
        row["tenant_id"],
        row["prompt"],
        row["expected_answer"],
        tuple(loads(row["expected_evidence_ids_json"])),
        loads(row["metadata_json"]),
    )


def trace_run(row: Row | Mapping[str, Any]) -> TraceRun:
    """Restore one execution trace, including its ordered steps and owner."""
    steps = []
    for step in loads(row["steps_json"]):
        step["kind"] = TraceStepKind(step["kind"])
        step["retrieved_evidence_ids"] = tuple(step.get("retrieved_evidence_ids", ()))
        step["cited_evidence_ids"] = tuple(step.get("cited_evidence_ids", ()))
        steps.append(TraceStep(**step))
    return TraceRun(
        row["id"],
        row["tenant_id"],
        row["case_id"],
        row["target_version"],
        row["prompt"],
        row["answer"],
        tuple(steps),
        row["status"],
        row["latency_ms"],
        row["prompt_tokens"],
        row["completion_tokens"],
        row["cost_usd"],
        row["error"],
        datetime.fromisoformat(row["created_at"]),
        row["owner_id"],
    )


def evaluation_run(row: Row | Mapping[str, Any]) -> EvaluationRun:
    """Restore a scored summary and its original trace identifiers."""
    metrics = tuple(MetricResult(**metric) for metric in loads(row["metrics_json"]))
    gate_payload = loads(row["gate_json"]) if row["gate_json"] else None
    gate = QualityGate(**gate_payload) if gate_payload else None
    passed = None if row["passed"] is None else bool(row["passed"])
    return EvaluationRun(
        row["id"],
        row["tenant_id"],
        row["dataset_id"],
        row["target_version"],
        tuple(loads(row["trace_ids_json"])),
        metrics,
        gate,
        passed,
        datetime.fromisoformat(row["created_at"]),
        row["owner_id"],
    )
