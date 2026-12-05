'use client';

import { useCallback, useEffect, useState } from 'react';
import { useBackend } from '@/components/platform/BackendProvider';
import { describeBackendError } from './backend';

/** Load a connected view and discard results from superseded requests. */
export function useBackendQuery<T>(path: string | null) {
  const { api } = useBackend();
  const [result, setResult] = useState<{ path: string; data?: T; error?: string }>();
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    if (!api || !path) {
      return;
    }
    const controller = new AbortController();
    void api
      .request<T>(path, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) {
          setResult({ path, data });
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setResult({ path, error: describeBackendError(error) });
        }
      });
    return () => controller.abort();
  }, [api, path, revision]);

  const current = result?.path === path ? result : undefined;
  return {
    data: current?.data,
    error: current?.error,
    loading: !!path && !current,
    reload,
  };
}
