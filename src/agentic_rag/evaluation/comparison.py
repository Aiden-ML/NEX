"""Compare owned immutable evaluation runs using explicit reference cohorts."""

import json
from collections import defaultdict
from dataclasses import asdict
from hashlib import sha256

QUALITY_METRICS = frozenset(
    {
        "recall_at_k",
        "precision_at_k",
        "context_relevance",
        "citation_precision",
        "citation_recall",
        "groundedness",
        "answer_relevance",
        "correctness",
        "expected_status_match",
    }
)
MAX_CASES = 200


def _reference_key(case):
    """Require identical question, answer, evidence order and all scoring metadata."""
    reference = [
        case.prompt,
        case.expected_answer,
        case.expected_evidence_ids,
        dict(case.metadata),
    ]
    return sha256(
        json.dumps(
            reference, sort_keys=True, ensure_ascii=False, allow_nan=False
        ).encode()
    ).hexdigest()


def _metric_key(metric):
    # Current scorers version their protocol in method; k is their explicit parameter.
    # Other metadata contains observed counts, which must be allowed to change.
    return metric.name, metric.method, metric.metadata.get("k")


def _expected_status(case):
    status = case.metadata.get("expected_status", "success")
    return (
        status
        if status in {"success", "partial", "error", "timeout", "cancelled"}
        else "success"
    )


def _case_view(case):
    if case is None:
        return None
    return {
        "id": case.id,
        "prompt": case.prompt,
        "expected_answer": case.expected_answer,
        "expected_evidence_ids": list(case.expected_evidence_ids),
        "expected_status": _expected_status(case),
    }


def compare_runs(service, principal, baseline_id, candidate_id):
    """Read two authorized runs and compare exact references without rescoring.

    Runs must be distinct and belong to the same named dataset series. Up to 200
    cases per side are supported. Across dataset versions, duplicate reference
    content is ambiguous and never paired arbitrarily. Aggregate differences are
    returned only for a complete, identical reference cohort; each metric must
    also have the same contributing cases, method and k on both sides. Reading
    does not create runs, alter gates or modify historical scores.
    """
    if baseline_id == candidate_id:
        raise ValueError("Choose two distinct evaluation runs")
    baseline = service.get_run(principal, baseline_id)
    candidate = service.get_run(principal, candidate_id)
    datasets = {item.id: item for item in service.list_datasets(principal)}
    previous_dataset, next_dataset = (
        datasets[baseline.dataset_id],
        datasets[candidate.dataset_id],
    )
    if previous_dataset.name != next_dataset.name:
        raise ValueError("Comparison requires versions of the same named dataset")
    previous_cases = service.list_cases(principal, dataset_id=baseline.dataset_id)
    next_cases = service.list_cases(principal, dataset_id=candidate.dataset_id)
    if max(len(previous_cases), len(next_cases)) > MAX_CASES:
        raise ValueError("Comparison supports up to 200 cases per dataset")
    if max(len(baseline.trace_ids), len(candidate.trace_ids)) > MAX_CASES:
        raise ValueError("Comparison supports up to 200 results per run")
    previous_snapshot = service.result_snapshot(principal, baseline_id)
    next_snapshot = service.result_snapshot(principal, candidate_id)
    previous_results = {
        item.case_id: item
        for item in service.list_results(
            principal, baseline_id, offset=0, limit=MAX_CASES
        )
    }
    next_results = {
        item.case_id: item
        for item in service.list_results(
            principal, candidate_id, offset=0, limit=MAX_CASES
        )
    }
    same_dataset = baseline.dataset_id == candidate.dataset_id
    previous_groups, next_groups = defaultdict(list), defaultdict(list)
    for case in previous_cases:
        previous_groups[case.id if same_dataset else _reference_key(case)].append(case)
    for case in next_cases:
        next_groups[case.id if same_dataset else _reference_key(case)].append(case)
    rows = []
    for key in dict.fromkeys([*previous_groups, *next_groups]):
        previous_group, next_group = previous_groups[key], next_groups[key]
        if len(previous_group) == len(next_group) == 1:
            pairs = [
                (
                    previous_group[0],
                    next_group[0],
                    "same_case_id" if same_dataset else "exact_reference",
                )
            ]
        else:
            ambiguous = max(len(previous_group), len(next_group)) > 1
            pairs = [
                (case, None, "ambiguous_reference" if ambiguous else "baseline_only")
                for case in previous_group
            ]
            pairs += [
                (None, case, "ambiguous_reference" if ambiguous else "candidate_only")
                for case in next_group
            ]
        for previous_case, next_case, alignment in pairs:
            previous = previous_results.get(previous_case.id) if previous_case else None
            next_result = next_results.get(next_case.id) if next_case else None
            changes = []
            if (
                previous
                and next_result
                and previous_snapshot is not None
                and next_snapshot is not None
            ):
                previous_metrics = {
                    _metric_key(item): item for item in previous.metrics
                }
                for metric in next_result.metrics:
                    prior = previous_metrics.get(_metric_key(metric))
                    if prior is not None:
                        changes.append(
                            {
                                "name": metric.name,
                                "method": metric.method,
                                "k": metric.metadata.get("k"),
                                "baseline": prior.value,
                                "candidate": metric.value,
                                "delta": metric.value - prior.value,
                            }
                        )
            status_regressed = bool(
                previous
                and next_case
                and previous.status == _expected_status(previous_case)
                and (
                    next_result is None
                    or next_result.status != _expected_status(next_case)
                )
            )
            rows.append(
                {
                    "id": f"{previous_case.id if previous_case else ''}:{next_case.id if next_case else ''}",
                    "alignment": alignment,
                    "baseline_case": _case_view(previous_case),
                    "candidate_case": _case_view(next_case),
                    "baseline_result": asdict(previous) if previous else None,
                    "candidate_result": asdict(next_result) if next_result else None,
                    "changes": changes,
                    "status_regressed": status_regressed,
                    "regressed": status_regressed
                    or any(
                        (
                            item["name"] in QUALITY_METRICS
                            or item["name"].startswith("custom:")
                        )
                        and item["delta"] < 0
                        for item in changes
                    ),
                }
            )
    comparable = bool(rows) and all(
        row["baseline_case"]
        and row["candidate_case"]
        and row["baseline_result"]
        and row["candidate_result"]
        for row in rows
    )
    metrics, excluded = [], []
    if comparable and previous_snapshot is not None and next_snapshot is not None:
        grouped_previous, grouped_next = defaultdict(dict), defaultdict(dict)
        for row in rows:
            for side, grouped in (
                ("baseline", grouped_previous),
                ("candidate", grouped_next),
            ):
                for metric in row[f"{side}_result"]["metrics"]:
                    identity = (
                        metric["name"],
                        metric["method"],
                        metric["metadata"].get("k"),
                    )
                    grouped[identity][row["id"]] = metric["value"]
        for identity in dict.fromkeys([*grouped_previous, *grouped_next]):
            previous, next_values = grouped_previous[identity], grouped_next[identity]
            descriptor = {"name": identity[0], "method": identity[1], "k": identity[2]}
            if not previous or previous.keys() != next_values.keys():
                excluded.append(
                    {**descriptor, "reason": "different_contributing_cases"}
                )
                continue
            previous_mean = sum(previous.values()) / len(previous)
            next_mean = sum(next_values.values()) / len(next_values)
            metrics.append(
                {
                    **descriptor,
                    "baseline": previous_mean,
                    "candidate": next_mean,
                    "delta": next_mean - previous_mean,
                    "sample_count": len(previous),
                }
            )

    def describe(run, dataset, cases, results, snapshot):
        return {
            "run_id": run.id,
            "dataset_id": dataset.id,
            "dataset_name": dataset.name,
            "dataset_version": dataset.version,
            "target_version": run.target_version,
            "gate": asdict(run.gate) if run.gate else None,
            "passed": run.passed,
            "case_count": len(cases),
            "result_count": len(results),
            "score_source": "stored_snapshot"
            if snapshot is not None
            else "current_scorer_reconstruction",
        }

    return {
        "alignment_method": "exact_reference_v1",
        "cohort_comparable": comparable,
        "baseline": describe(
            baseline,
            previous_dataset,
            previous_cases,
            previous_results,
            previous_snapshot,
        ),
        "candidate": describe(
            candidate, next_dataset, next_cases, next_results, next_snapshot
        ),
        "score_snapshots_complete": previous_snapshot is not None
        and next_snapshot is not None,
        "same_gate": baseline.gate == candidate.gate,
        "matched_cases": sum(
            bool(row["baseline_case"] and row["candidate_case"]) for row in rows
        ),
        "unpaired_rows": sum(
            not row["baseline_case"] or not row["candidate_case"] for row in rows
        ),
        "metrics": metrics,
        "excluded_metrics": excluded,
        "rows": rows,
    }
