/** CI receipts pin a saved task revision; build references are caller-supplied audit labels. */
export type EvaluationCiReceipt = {
  request_key: string;
  task_id: string;
  task_revision: number;
  external_run_id: string;
  source_ref: string | null;
  attempt_id: string;
  status: string;
  evaluation_run_id: string | null;
  gate_passed: boolean | null;
  error_code: string | null;
  created_at: number;
  finished_at: number | null;
  trace_ids: string[];
  deduplicated: boolean;
};

export const evaluationCiPath = (taskId: string) =>
  `/v1/evaluations/tasks/${encodeURIComponent(taskId)}/ci-trigger`;
export const evaluationCiReceiptPath = (taskId: string, key: string) =>
  `/v1/evaluations/tasks/${encodeURIComponent(taskId)}/ci-requests/${encodeURIComponent(key)}`;
