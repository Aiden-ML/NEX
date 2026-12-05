/** Immutable server versions used by real evaluation runs. */
export const evaluationPresetsPath = '/v1/evaluations/presets';
export type AnswerRuleKind = 'contains_all' | 'excludes_all' | 'exact_text' | 'json_object';
export type EvaluationPreset = {
  id: string;
  name: string;
  version: number;
  kind: 'prompt' | 'gate' | 'evaluator';
  enabled: boolean;
  payload: {
    instruction?: string;
    minimums?: Record<string, number>;
    kind?: AnswerRuleKind;
    terms?: string[];
    case_sensitive?: boolean;
    evaluators?: { id: string; name: string; version: number }[];
  };
  created_at: number;
};
