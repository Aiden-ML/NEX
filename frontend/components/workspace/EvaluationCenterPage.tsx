'use client';

import { useBackend } from '../platform/BackendProvider';
import { ConnectedEvaluationCenter } from './ConnectedEvaluationCenter';
import { PreviewEvaluationCenter } from './PreviewEvaluationCenter';

/** Select persisted backend operations or the standalone local preview. */
export function EvaluationCenterPage() {
  const { api } = useBackend();
  return api ? <ConnectedEvaluationCenter /> : <PreviewEvaluationCenter />;
}
