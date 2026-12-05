'use client';

import { useBackend } from '../platform/BackendProvider';
import { ConnectedDataCenter } from './ConnectedDataCenter';
import { PreviewDataCenter } from './PreviewDataCenter';

/** Select persisted backend operations or the standalone local preview. */
export function DataCenterPage() {
  const { api } = useBackend();
  return api ? <ConnectedDataCenter /> : <PreviewDataCenter />;
}
