import { fireEvent, screen, waitFor } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { DataGovernanceManager } from '@/components/workspace/DataGovernanceManager';
import { render } from '@/tests/helpers';

const originalFetch = globalThis.fetch;
const path = '/api/nex-backend/v1/workspace/admin/data/governance';
const json = (body: unknown, status = 200) =>
  ({ ok: status < 400, status, json: async () => body }) as Response;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

it('saves strict additive controls with the server revision and displays genuine audit identities', async () => {
  let policy = { revision: 3, mask_credentials: false, mask_bank: false };
  const fetchMock = jest.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    if (url === '/api/nex-session') {
      return json({
        configured: true,
        session: { tenant_id: 'org', user_id: 'admin', role: 'admin' },
      });
    }
    if (url === '/api/nex-backend/v1/workspace/member-profiles') {
      return json([
        { id: 'admin', name: '验收管理员', username: 'admin' },
        { id: 'employee', name: '验收员工', username: 'employee' },
      ]);
    }
    if (url === '/api/nex-backend/v1/data/sources') {
      return json([{ id: 'source-proof', name: '实际财务视图' }]);
    }
    if (url === `${path}/access-events`) {
      return json({
        items: [
          {
            id: 'access-proof',
            kind: 'source',
            resource_id: 'source-proof',
            actor_id: 'admin',
            action: 'grant',
            subject_id: 'employee',
            role: 'reader',
            inherit_from_source: null,
            created_at: '2026-12-01T00:00:00+00:00',
          },
        ],
        next_cursor: null,
      });
    }
    if (url === path) {
      if (init?.method === 'PUT') {
        policy = { ...JSON.parse(init.body as string), revision: 4 };
      }
      return json({ policy, audit: [] });
    }
    if (url === '/api/nex-backend/v1/workspace/admin/data/clean') {
      return json({
        text: 'REDACTED-CURRENT-POLICY',
        report: { policy_version: 'standard+governance-4', redacted_chars: 20, findings: [] },
      });
    }
    throw new Error(`Unexpected request ${String(url)}`);
  });
  globalThis.fetch = fetchMock;
  render(
    <BackendProvider>
      <DataGovernanceManager />
    </BackendProvider>
  );
  expect(await screen.findByText('实际财务视图')).toBeInTheDocument();
  expect(screen.getByText('验收员工')).toBeInTheDocument();
  expect(screen.getByText('授予权限')).toBeInTheDocument();
  fireEvent.click(
    await screen.findByRole('checkbox', { name: '遮蔽 API Key、Bearer 与 PostgreSQL 连接串' })
  );
  fireEvent.click(screen.getByRole('button', { name: '保存脱敏策略' }));
  await waitFor(() =>
    expect(fetchMock).toHaveBeenCalledWith(
      path,
      expect.objectContaining({
        method: 'PUT',
        body: JSON.stringify({ revision: 3, mask_credentials: true, mask_bank: false }),
      })
    )
  );
  expect(await screen.findByText('附加脱敏策略 · 版本 4')).toBeInTheDocument();
  fireEvent.change(screen.getByRole('textbox', { name: '脱敏样本文本' }), {
    target: { value: 'synthetic-only' },
  });
  fireEvent.click(screen.getByRole('button', { name: '执行脱敏预览' }));
  expect(await screen.findByText('REDACTED-CURRENT-POLICY')).toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledWith(
    '/api/nex-backend/v1/workspace/admin/data/clean',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ text: 'synthetic-only' }) })
  );
});
