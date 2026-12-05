'use client';

import { useCallback, useEffect, useState } from 'react';
import { describeBackendError } from '@/lib/backend';
import { workspacePage, workspacePageSize } from '@/lib/workspace-api';

type Reader = { get<T>(path: string): Promise<T> };

/** Read server pages in order and ignore obsolete responses after a route or account change. */
export function useWorkspaceList<RecordType extends { id: string }>(
  api: Reader | null,
  path: string | null
) {
  const [items, setItems] = useState<RecordType[]>([]);
  const [offset, setOffset] = useState(0);
  const [generation, setGeneration] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(Boolean(api && path));
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!api || !path) {
      return;
    }
    let active = true;
    setLoading(true);
    setError(null);
    void api
      .get<RecordType[]>(workspacePage(path, offset))
      .then((page) => {
        if (active) {
          setItems((current) => {
            if (!offset) {
              return page;
            }
            const knownIds = new Set(current.map((item) => item.id));
            return [...current, ...page.filter((item) => !knownIds.has(item.id))];
          });
          setHasMore(page.length === workspacePageSize);
        }
      })
      .catch((failure: unknown) => {
        if (active) {
          setError(describeBackendError(failure));
        }
      })
      .finally(() => {
        if (active) {
          setLoading(false);
        }
      });
    return () => {
      active = false;
    };
  }, [api, generation, offset, path]);

  const reload = useCallback(() => {
    setOffset(0);
    setGeneration((current) => current + 1);
  }, []);
  return {
    items,
    setItems,
    loading,
    error,
    hasMore,
    reload,
    retry: () => setGeneration((current) => current + 1),
    loadMore: () => setOffset((current) => current + workspacePageSize),
  };
}
