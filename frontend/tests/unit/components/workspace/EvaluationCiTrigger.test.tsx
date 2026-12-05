import { fireEvent, screen } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { EvaluationCiTrigger } from '@/components/workspace/EvaluationCiTrigger';
import type { EvaluationCiReceipt } from '@/lib/evaluation-ci';
import { render } from '@/tests/helpers';

const originalFetch = globalThis.fetch;
const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body }) as Response;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

it('keeps acceptance separate from gate approval, polls the saved receipt and retries the original revision', async () => {
  const accepted: EvaluationCiReceipt = {
    request_key: 'fixture-build-0001',
    task_id: 'task-proof',
    task_revision: 3,
    external_run_id: 'pipeline/1',
    source_ref: 'refs/heads/dev',
    attempt_id: 'attempt-proof',
    status: 'running',
    evaluation_run_id: null,
    gate_passed: null,
    error_code: null,
    created_at: 1796093520,
    finished_at: null,
    trace_ids: [],
    deduplicated: false,
  };
  let finished = false;
  let posted = false;
  const requests = jest.fn(async (url: RequestInfo | URL, options?: RequestInit) => {
    if (url === '/api/nex-session') {
      return json({
        configured: true,
        session: { tenant_id: 'org', user_id: 'admin', role: 'admin' },
      });
    }
    if (options?.method === 'POST') {
      const duplicate = posted;
      posted = true;
      return json({ ...accepted, deduplicated: duplicate });
    }
    return json(
      finished
        ? {
            ...accepted,
            status: 'gate_failed',
            gate_passed: false,
            evaluation_run_id: 'run-proof',
            trace_ids: ['trace-proof'],
            finished_at: 1796093530,
          }
        : accepted
    );
  });
  globalThis.fetch = requests;
  const onInspect = jest.fn();
  const view = (revision: number, enabled = true, key = 'original') => (
    <BackendProvider>
      <EvaluationCiTrigger
        key={key}
        task={{ id: 'task-proof', revision, enabled }}
        onClose={jest.fn()}
        onInspect={onInspect}
      />
    </BackendProvider>
  );
  const { rerender } = render(view(3));
  fireEvent.change(await screen.findByLabelText('CI 请求键'), {
    target: { value: accepted.request_key },
  });
  fireEvent.change(screen.getByLabelText('外部构建标识'), {
    target: { value: accepted.external_run_id },
  });
  fireEvent.change(screen.getByLabelText('构建引用（可选）'), {
    target: { value: accepted.source_ref },
  });
  fireEvent.click(screen.getByRole('button', { name: '提交 CI 请求' }));
  expect(await screen.findByText(/受理不代表门禁通过/)).toBeVisible();
  expect(await screen.findByText('质量门禁：尚无判定')).toBeVisible();
  finished = true;
  fireEvent.click(screen.getByRole('button', { name: '刷新 CI 回执' }));
  expect(await screen.findByText('质量门禁：未通过')).toBeVisible();
  expect(screen.getByText(/状态 gate_failed/)).toBeVisible();
  rerender(view(4));
  expect(screen.getByText(/任务配置已经变化/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '提交 CI 请求' }));
  expect(await screen.findByText(/相同请求已去重/)).toBeVisible();
  const posts = requests.mock.calls.filter(([, options]) => options?.method === 'POST');
  expect(posts).toHaveLength(2);
  for (const [url, options] of posts) {
    expect(url).toBe('/api/nex-backend/v1/evaluations/tasks/task-proof/ci-trigger');
    expect(JSON.parse(options!.body as string)).toEqual({
      revision: 3,
      request_key: accepted.request_key,
      external_run_id: accepted.external_run_id,
      source_ref: accepted.source_ref,
    });
  }
  fireEvent.click(screen.getByRole('button', { name: '查看任务执行记录' }));
  expect(onInspect).toHaveBeenCalledTimes(1);
  rerender(view(4, false, 'reopened'));
  fireEvent.change(await screen.findByLabelText('CI 请求键'), {
    target: { value: accepted.request_key },
  });
  expect(screen.getByRole('button', { name: '提交 CI 请求' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: '查询已有 CI 请求' }));
  expect(await screen.findByText('已查询原请求回执，未触发模型执行。')).toBeVisible();
  expect(await screen.findByText('质量门禁：未通过')).toBeVisible();
  expect(requests.mock.calls.filter(([, options]) => options?.method === 'POST')).toHaveLength(2);
});
