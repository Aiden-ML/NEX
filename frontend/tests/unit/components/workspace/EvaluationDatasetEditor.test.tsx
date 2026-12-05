import { fireEvent, screen, waitFor } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { EvaluationDatasetEditor } from '@/components/workspace/EvaluationDatasetEditor';
import { render } from '@/tests/helpers';

const originalFetch = globalThis.fetch;
const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body }) as Response;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

it('keeps frozen versions immutable and copies a new server version without changing source cases', async () => {
  const fork = jest.fn(),
    refresh = jest.fn();
  const requests = jest.fn(async (url: RequestInfo | URL, _options?: RequestInit) =>
    url === '/api/nex-session'
      ? json({ configured: true, session: { tenant_id: 'org', user_id: 'admin', role: 'admin' } })
      : json({ id: 'new-version' })
  );
  globalThis.fetch = requests;
  const dataset = {
    id: 'old-version',
    name: 'Fixture',
    version: 1,
    description: 'Frozen',
    revision: 3,
    frozen: true,
  };
  render(
    <BackendProvider>
      <EvaluationDatasetEditor
        dataset={dataset}
        datasets={[dataset]}
        cases={[
          {
            id: 'old-case',
            prompt: 'Old question',
            expected_answer: '42',
            expected_evidence_ids: [],
          },
        ]}
        onSaved={refresh}
        onFork={fork}
      />
    </BackendProvider>
  );
  await screen.findByText('已冻结 · 历史用例不可修改 · 修订 3');
  expect(screen.queryByRole('combobox', { name: '编辑已有用例' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '复制为新版本' }));
  await waitFor(() => expect(fork).toHaveBeenCalledWith('new-version'));
  expect(requests).toHaveBeenCalledWith(
    '/api/nex-backend/v1/evaluations/datasets/old-version/versions',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ version: 2 }) })
  );
  expect(
    requests.mock.calls.some(
      ([, options]) => (options as RequestInit | undefined)?.method === 'PUT'
    )
  ).toBe(false);
});
