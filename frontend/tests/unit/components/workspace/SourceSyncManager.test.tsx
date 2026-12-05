import { fireEvent, screen, waitFor } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { SourceSyncManager } from '@/components/workspace/SourceSyncManager';
import { render } from '@/tests/helpers';

const originalFetch = globalThis.fetch;
const syncPath = '/api/nex-backend/v1/data/sources/source-fixture/sync';
const json = (body: unknown, status = 200) =>
  ({
    ok: status < 400,
    status,
    json: async () => body,
  }) as Response;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

it('saves a server policy, then reports a failed collection without claiming publication', async () => {
  let policy: null | {
    interval_seconds: number;
    enabled: boolean;
    revision: number;
    next_due: null;
    active_run: null;
  } = null;
  let attempts: unknown[] = [];
  const fetchMock = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    if (url === '/api/nex-session') {
      return json({
        configured: true,
        session: { tenant_id: 'org', user_id: 'admin', role: 'admin' },
      });
    }
    if (url === '/api/nex-backend/v1/data/sources') {
      return json([
        { id: 'source-fixture', name: '财务验收视图', kind: 'database', access_role: 'manager' },
        { id: 'hidden-reader', name: '只读源', kind: 'database', access_role: 'reader' },
      ]);
    }
    if (url === syncPath && init?.method === 'PUT') {
      policy = {
        ...JSON.parse(init.body as string),
        revision: 1,
        next_due: null,
        active_run: null,
      };
      return json({ policy, attempts });
    }
    if (url === `${syncPath}/run`) {
      attempts = [
        {
          id: 'sync-real',
          status: 'failed',
          trigger_kind: 'manual',
          started_at: 1796089000,
          document_key: null,
          version: null,
          job_id: null,
          error_code: 'collection_failed',
        },
      ];
      return json({ policy, attempts });
    }
    if (url === syncPath) {
      return json({ policy, attempts });
    }
    throw new Error(`Unexpected request ${String(url)}`);
  });
  globalThis.fetch = fetchMock;
  render(
    <BackendProvider>
      <SourceSyncManager />
    </BackendProvider>
  );
  fireEvent.click(await screen.findByRole('combobox', { name: '同步数据源' }));
  expect(screen.queryByRole('option', { name: '只读源' })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole('option', { name: '财务验收视图' }));
  const input = await screen.findByRole('spinbutton', { name: '同步间隔（秒）' });
  expect(screen.getByRole('button', { name: '立即同步' })).toBeDisabled();
  fireEvent.change(input, { target: { value: '60' } });
  fireEvent.click(screen.getByRole('button', { name: '保存同步策略' }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      syncPath,
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify({ interval_seconds: 60, enabled: false, revision: null }),
      })
    )
  );
  await waitFor(() => expect(screen.getByRole('button', { name: '立即同步' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: '立即同步' }));
  expect(await screen.findByText('采集失败')).toBeInTheDocument();
  expect(screen.getByText('collection_failed')).toBeInTheDocument();
  expect(
    screen.queryByText('已取得实际入库任务；处理与发布状态请查看入库任务与队列。')
  ).not.toBeInTheDocument();
});
