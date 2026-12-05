import type { Case, Result } from '@/components/workspace/ConnectedEvaluation';

/** Server alignment is authoritative; matching reference cohorts never depend on UI labels. */
export const comparisonQualityMetrics = new Set([
  'recall_at_k',
  'precision_at_k',
  'context_relevance',
  'citation_precision',
  'citation_recall',
  'groundedness',
  'answer_relevance',
  'correctness',
  'expected_status_match',
]);

type MetricDelta = {
  name: string;
  method: string;
  k: number | null;
  baseline: number;
  candidate: number;
  delta: number;
  sample_count?: number;
};
type ComparedRun = {
  run_id: string;
  dataset_id: string;
  dataset_name: string;
  dataset_version: number;
  target_version: string;
  case_count: number;
  result_count: number;
  passed: boolean | null;
  score_source: 'stored_snapshot' | 'current_scorer_reconstruction';
};
export type ComparisonRow = {
  id: string;
  alignment:
    | 'same_case_id'
    | 'exact_reference'
    | 'baseline_only'
    | 'candidate_only'
    | 'ambiguous_reference';
  baseline_case: (Case & { expected_status: string }) | null;
  candidate_case: (Case & { expected_status: string }) | null;
  baseline_result: Result | null;
  candidate_result: Result | null;
  changes: MetricDelta[];
  regressed: boolean;
  status_regressed: boolean;
};
export type EvaluationRunComparison = {
  alignment_method: string;
  cohort_comparable: boolean;
  same_gate: boolean;
  score_snapshots_complete: boolean;
  baseline: ComparedRun;
  candidate: ComparedRun;
  matched_cases: number;
  unpaired_rows: number;
  metrics: MetricDelta[];
  excluded_metrics: { name: string; method: string; k: number | null; reason: string }[];
  rows: ComparisonRow[];
};

export function evaluationComparisonPath(baselineId: string, candidateId: string) {
  return `/v1/evaluations/comparisons?${new URLSearchParams({ baseline_run_id: baselineId, candidate_run_id: candidateId })}`;
}
