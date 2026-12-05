import { fireEvent, screen } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { ConnectedEvaluationTasks } from '@/components/workspace/ConnectedEvaluationTasks';
import { render } from '@/tests/helpers';

const originalFetch = globalThis.fetch;
const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body }) as Response;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

it('retains interrupted progress and opens its persisted trace without implying a complete scored run', async () => {
  const requests = jest.fn(async (url: RequestInfo | URL) => {
    if (url === '/api/nex-session') {
      return json({
        configured: true,
        session: { tenant_id: 'org', user_id: 'admin', role: 'admin' },
      });
    }
    if (url === '/api/nex-backend/v1/evaluations/tasks') {
      return json([
        {
          id: 'task-proof',
          revision: 1,
          enabled: false,
          running: false,
          next_due: null,
          payload: {
            name: '恢复验收',
            dataset_id: 'dataset-proof',
            execution: {
              target_version: 'v2',
              model_connection_id: 'model-proof',
              prompt_preset_id: null,
              gate_preset_id: null,
            },
            schedule: null,
            enabled: false,
          },
        },
      ]);
    }
    if (url === '/api/nex-backend/v1/evaluations/tasks/task-proof/attempts') {
      return json([
        {
          id: 'attempt-proof',
          status: 'interrupted',
          created_at: 1796093520,
          finished_at: 1796093565,
          evaluation_run_id: null,
          error_code: 'lease_expired',
          trace_ids: ['trace-proof'],
        },
      ]);
    }
    if (url === '/api/nex-backend/v1/evaluations/traces/trace-proof') {
      return json({
        id: 'trace-proof',
        case_id: 'case-proof',
        status: 'success',
        target_version: 'v2',
        created_at: '2026-12-01T02:52:00Z',
        prompt: 'Retained question',
        answer: '42',
        steps: [],
        latency_ms: 500,
        prompt_tokens: 10,
        completion_tokens: 1,
        cost_usd: null,
        error: null,
      });
    }
    if (url === '/api/nex-backend/v1/evaluations/cases/case-proof') {
      return json({ expected_answer: '42', expected_evidence_ids: [] });
    }
    if (url === '/api/nex-backend/v1/workspace/models/selection') {
      return json({ selected_id: null, model: null, models: [] });
    }
    return json([]);
  });
  globalThis.fetch = requests;
  render(
    <BackendProvider>
      <ConnectedEvaluationTasks />
    </BackendProvider>
  );
  fireEvent.click(await screen.findByRole('button', { name: '记录 恢复验收' }));
  expect(
    await screen.findByText('本次未自动重试。已完成的用例记录保留，部分结果不代表整批评分。')
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '查看已完成用例 1' }));
  expect(await screen.findByText('Retained question')).toBeInTheDocument();
  expect(await screen.findByText('标准答案')).toBeInTheDocument();
  expect(requests).toHaveBeenCalledWith(
    '/api/nex-backend/v1/evaluations/cases/case-proof',
    expect.anything()
  );
  expect(screen.getByText('错误：lease_expired')).toBeInTheDocument();
});
