import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedEvaluation } from '@/components/workspace/ConnectedEvaluation';
import { backendApi } from '@/lib/backend';
import { UiLanguageProvider } from '@/lib/ui-text';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

const base = '/v1/evaluations';
const casePath = `${base}/datasets/dataset-1/cases`;
const executePath = `${base}/datasets/dataset-1/execute`;
const tracePath = `${base}/traces/trace-1`;
const reviewPath = `${tracePath}/reviews`;
const createdAt = '2026-11-29T00:00:00Z';
const dataset = { id: 'dataset-1', name: '报销评测', version: 2, description: '报销制度回归集' };
const evaluationCase = {
  id: 'case-1',
  prompt: '报销上限是多少？',
  expected_answer: '100 元',
  expected_evidence_ids: ['policy-1', 'policy-2'],
};
const metric = { name: 'correctness', value: 0.9, method: 'deterministic' };
const gate = { name: '发布门禁', minimums: { correctness: 0.8, citation_precision: 1 } };
const run = {
  id: 'run-1',
  dataset_id: dataset.id,
  target_version: 'fixture-v2',
  gate,
  passed: true,
  metrics: [metric, { ...metric, name: 'citation_precision', value: 1 }],
};
const request = jest.fn();
const post = jest.fn();

function fill(label: string, value: string, role: 'textbox' | 'spinbutton' = 'textbox') {
  fireEvent.change(screen.getByRole(role, { name: label }), { target: { value } });
}

async function renderEvaluation() {
  await act(async () => {
    render(<ConnectedEvaluation />);
  });
}

async function selectView(name: string) {
  await act(async () => {
    fireEvent.mouseDown(screen.getByRole('tab', { name }), { button: 0, ctrlKey: false });
  });
}

beforeEach(() => {
  request.mockReset().mockResolvedValue(undefined);
  post.mockReset().mockResolvedValue(undefined);
  jest.mocked(useBackend).mockReturnValue({
    api: { ...backendApi, request, post },
    session: {
      tenant_id: 'tenant',
      user_id: 'alice',
      role: 'admin',
      model_id: 'fixture-v2',
      agent_available: true,
      long_horizon_available: false,
      capabilities: [],
    },
    signOut: async () => {},
  });
});

it('creates a versioned dataset, saves evidence IDs, and executes with a validated gate', async () => {
  const datasets: (typeof dataset)[] = [];
  const cases: (typeof evaluationCase)[] = [];
  const runs: (typeof run)[] = [];
  request.mockImplementation(async (path: string) => {
    return {
      [`${base}/datasets`]: datasets.slice(),
      [casePath]: cases.slice(),
      [`${base}/runs`]: runs.slice(),
    }[path];
  });
  post.mockImplementation(async (path: string) => {
    if (path === `${base}/datasets`) {
      datasets.push(dataset);
      return dataset;
    }
    if (path === casePath) {
      cases.push(evaluationCase);
      return evaluationCase;
    }
    runs.push(run);
    return run;
  });
  await renderEvaluation();

  await selectView('数据集');
  fill('数据集名称', dataset.name);
  fill('数据集版本', '2', 'spinbutton');
  fill('数据集描述', dataset.description);
  fireEvent.click(screen.getByRole('button', { name: '创建评测数据集' }));
  expect(post).toHaveBeenCalledWith(`${base}/datasets`, {
    name: dataset.name,
    version: 2,
    description: dataset.description,
  });
  expect(await screen.findByText(dataset.description)).toBeVisible();

  fill('评测问题', evaluationCase.prompt);
  fill('标准答案', evaluationCase.expected_answer);
  fill('预期证据 ID', ' policy-1\n\npolicy-2\npolicy-1 ');
  fireEvent.click(screen.getByRole('button', { name: '添加评测用例' }));
  const { id: _caseId, ...casePayload } = evaluationCase;
  expect(post).toHaveBeenCalledWith(casePath, casePayload);
  expect(await screen.findByText('policy-1、policy-2')).toBeVisible();

  fireEvent.click(screen.getByText('质量门禁（可选）'));
  fill('门禁名称', gate.name);
  fill('指标下限', 'correctness=not-a-number');
  const execute = screen.getByRole('button', { name: '运行数据集评测' });
  fireEvent.click(execute);
  expect(screen.getByText('质量门禁设置无效')).toBeVisible();
  expect(post).not.toHaveBeenCalledWith(executePath, expect.anything());
  fill('指标下限', 'correctness=0.8\ncitation_precision=1');
  fireEvent.click(execute);
  expect(post).toHaveBeenCalledWith(executePath, { target_version: run.target_version, gate });
  expect(await screen.findByText('质量门禁 · 发布门禁 · 通过')).toBeVisible();
  expect(screen.getByText('correctness ≥ 0.8 · 实际 0.9')).toBeVisible();
});

it('shows Trace details and reloads persisted reviews after submission and reopening', async () => {
  const observation = {
    status: 'success',
    latency_ms: 0,
    prompt_tokens: 10,
    completion_tokens: 5,
    cost_usd: 0,
    error: null,
  };
  const trace = {
    ...observation,
    id: 'trace-1',
    case_id: 'case-1',
    target_version: run.target_version,
    prompt: evaluationCase.prompt,
    answer: '每次 100 元。',
    created_at: createdAt,
    steps: [
      {
        ...observation,
        id: 'step-1',
        kind: 'retrieval',
        name: 'rag_search',
        input: { query: evaluationCase.prompt },
        output: { found: 1 },
        retrieved_evidence_ids: ['policy-1'],
        cited_evidence_ids: ['policy-2'],
        metadata: { result_count: 1 },
      },
    ],
  };
  const storedReview = {
    id: 'review-1',
    trace_id: trace.id,
    reviewer_id: 'alice',
    label: '通过',
    comment: '证据和结论一致',
    created_at: createdAt,
  };
  const reviews: (typeof storedReview)[] = [];
  request.mockImplementation(async (path: string) => {
    return {
      [`${base}/datasets`]: [dataset],
      [`${base}/runs`]: [run],
      [`${base}/runs/run-1/results`]: [
        {
          case_id: trace.case_id,
          trace_id: trace.id,
          status: trace.status,
          error: null,
          metrics: [metric],
        },
      ],
      [tracePath]: trace,
      [reviewPath]: reviews.slice(),
    }[path];
  });
  post.mockImplementation(async () => {
    reviews.push(storedReview);
    return storedReview;
  });

  async function openTrace() {
    fireEvent.click(await screen.findByRole('button', { name: '查看结果' }));
    fireEvent.click(await screen.findByRole('button', { name: '查看 Trace' }));
  }

  await renderEvaluation();
  await openTrace();
  expect(await screen.findByText('暂无复核记录。')).toBeVisible();
  expect(screen.getByText('每次 100 元。')).toBeVisible();
  fireEvent.click(screen.getByText('retrieval · rag_search · success'));
  expect(screen.getByText('policy-1')).toBeVisible();
  expect(screen.getByText('policy-2')).toBeVisible();
  expect(screen.getByText(/"found": 1/)).toBeVisible();

  fill('复核标签', ' 通过 ');
  fill('复核意见', storedReview.comment);
  fireEvent.click(screen.getByRole('button', { name: '提交人工复核' }));
  expect(post).toHaveBeenCalledWith(reviewPath, {
    label: storedReview.label,
    comment: storedReview.comment,
  });
  expect(await screen.findByText(/通过 · alice/)).toBeVisible();
  expect(screen.getByText(storedReview.comment)).toBeVisible();
  expect(request.mock.calls.filter(([path]) => path === reviewPath)).toHaveLength(2);

  cleanup();
  await renderEvaluation();
  await openTrace();
  expect(await screen.findByText(storedReview.comment)).toBeVisible();
  expect(request.mock.calls.filter(([path]) => path === reviewPath)).toHaveLength(3);
  expect(post).toHaveBeenCalledTimes(1);
});

it('uses server cohort alignment and opens the correct regressed sample', async () => {
  const candidate = {
    ...run,
    id: 'run-2',
    target_version: 'fixture-v3',
    metrics: [{ ...metric, value: 0.6 }],
  };
  const other = { ...run, id: 'run-3', dataset_id: 'another-dataset' };
  const baselineSample = {
    case_id: 'case-1',
    trace_id: 'baseline-trace',
    status: 'success',
    metrics: [metric],
  };
  const candidateSample = {
    ...baselineSample,
    trace_id: 'candidate-trace',
    metrics: candidate.metrics,
  };
  request.mockImplementation(
    async (path: string) =>
      ({
        [`${base}/datasets`]: [dataset],
        [casePath]: [evaluationCase],
        [`${base}/runs`]: [run, candidate, other],
        [`${base}/comparisons?baseline_run_id=run-1&candidate_run_id=run-2`]: {
          alignment_method: 'exact_reference_v1',
          cohort_comparable: true,
          score_snapshots_complete: true,
          same_gate: true,
          baseline: { dataset_version: 2, case_count: 1, result_count: 1 },
          candidate: { dataset_version: 2, case_count: 1, result_count: 1 },
          matched_cases: 1,
          unpaired_rows: 0,
          metrics: [],
          excluded_metrics: [],
          rows: [
            {
              id: 'case-1:case-1',
              alignment: 'same_case_id',
              baseline_case: { ...evaluationCase, expected_status: 'success' },
              candidate_case: { ...evaluationCase, expected_status: 'success' },
              baseline_result: baselineSample,
              candidate_result: candidateSample,
              regressed: true,
              changes: [
                {
                  name: 'correctness',
                  method: 'deterministic',
                  k: null,
                  baseline: 0.9,
                  candidate: 0.6,
                  delta: -0.3,
                },
              ],
            },
          ],
        },
      })[path]
  );
  await renderEvaluation();
  await selectView('版本对比');
  fireEvent.change(screen.getByRole('combobox', { name: '基线运行' }), {
    target: { value: run.id },
  });
  const select = screen.getByRole('combobox', { name: '候选运行' });
  expect(select.querySelector('option[value="run-3"]')).toBeNull();
  fireEvent.change(select, { target: { value: candidate.id } });
  expect(await screen.findByText('correctness -0.3')).toBeVisible();
  fireEvent.click(screen.getByRole('checkbox', { name: '仅看退化' }));
  fireEvent.click(screen.getByRole('button', { name: '候选 Trace' }));
  expect(request).toHaveBeenCalledWith(`${base}/traces/candidate-trace`, expect.anything());
});

it('uses English controls while preserving Chinese dataset and case payloads', async () => {
  request.mockImplementation(
    async (path: string) =>
      ({
        [`${base}/datasets`]: [dataset],
        [casePath]: [evaluationCase],
        [`${base}/runs`]: [],
      })[path]
  );
  await act(async () => {
    render(
      <UiLanguageProvider language="en">
        <ConnectedEvaluation initialView="datasets" />
      </UiLanguageProvider>
    );
  });
  expect(screen.getByRole('textbox', { name: 'Dataset name' })).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: 'Current dataset' }), {
    target: { value: dataset.id },
  });
  expect(await screen.findByText(dataset.description)).toBeVisible();
  expect(
    screen.getByRole('option', { name: `${dataset.name} · v${dataset.version}` })
  ).toBeInTheDocument();
  fill('Evaluation question', evaluationCase.prompt);
  fill('Reference answer', evaluationCase.expected_answer);
  fill('Expected evidence IDs', evaluationCase.expected_evidence_ids.join('\n'));
  fireEvent.click(screen.getByRole('button', { name: 'Add evaluation case' }));
  expect(post).toHaveBeenCalledWith(casePath, {
    prompt: evaluationCase.prompt,
    expected_answer: evaluationCase.expected_answer,
    expected_evidence_ids: evaluationCase.expected_evidence_ids,
  });
  expect(await screen.findByText('Evaluation case saved.')).toBeVisible();
});
