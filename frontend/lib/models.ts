/** Public model configuration excludes credentials; tests are actual provider observations. */
export type WorkspaceModel = {
  id: string;
  name: string;
  model: string;
  scope: 'personal' | 'enterprise' | 'deployment';
  enabled: boolean;
  can_manage: boolean;
  can_use: boolean;
  revision: number;
  recipients: string[];
  base_url?: string;
  extra_body?: Record<string, unknown>;
  max_tokens?: number;
  has_api_key?: boolean;
  test_result: { status: 'success' | 'failed'; latency_ms?: number; error?: string } | null;
};
export type ModelSelection = {
  selected_id: string | null;
  model: string | null;
  unavailable_default: boolean;
  models: WorkspaceModel[];
};
export type ModelRequest = {
  id: string;
  model_id: string;
  model_name: string;
  applicant_id: string;
  applicant_name?: string;
  status: 'pending' | 'approved' | 'rejected';
  reason: string;
  note: string;
};
export const modelsPath = '/v1/workspace/models';
