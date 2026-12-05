import { fireEvent, screen, within } from '@testing-library/react';
import type { Dataset, Run } from '@/components/workspace/ConnectedEvaluation';
import { EvaluationComparison } from '@/components/workspace/EvaluationComparison';
import { useBackendQuery } from '@/lib/use-backend-query';
import { render } from '@/tests/helpers';

jest.mock('@/lib/use-backend-query', () => ({ useBackendQuery: jest.fn() }));

it('allows dataset versions in one series but exposes unmatched cohorts and historical score provenance', () => {
  const dataset = { id: 'old', name: 'Financial fixture', version: 1 } as Dataset;
  const datasets = [
    dataset,
    { ...dataset, id: 'new', version: 2 },
    { ...dataset, id: 'foreign', name: 'Other questions' },
  ];
  const baseline = { id: 'baseline', dataset_id: 'old', target_version: 'baseline-target' } as Run;
  const candidate = {
    ...baseline,
    id: 'candidate',
    dataset_id: 'new',
    target_version: 'candidate-target',
  };
  const unrelated = { ...baseline, id: 'unrelated', dataset_id: 'foreign' };
  const onTrace = jest.fn();
  const reference = {
    id: 'new-case',
    prompt: 'Unchanged question',
    expected_answer: '42',
    expected_evidence_ids: [],
    expected_status: 'success',
  };
  jest.mocked(useBackendQuery).mockImplementation((path) => ({
    data: path
      ? {
          cohort_comparable: false,
          score_snapshots_complete: false,
          same_gate: false,
          baseline: { dataset_version: 1, case_count: 1, result_count: 1 },
          candidate: { dataset_version: 2, case_count: 2, result_count: 2 },
          matched_cases: 1,
          unpaired_rows: 1,
          metrics: [],
          excluded_metrics: [],
          rows: [
            {
              id: 'old-case:new-case',
              alignment: 'exact_reference',
              baseline_case: { ...reference, id: 'old-case' },
              candidate_case: reference,
              baseline_result: { trace_id: 'old-trace', status: 'success' },
              candidate_result: { trace_id: 'new-trace', status: 'success' },
              changes: [],
              regressed: false,
            },
          ],
        }
      : undefined,
    loading: false,
    error: '',
    reload: jest.fn(),
  }));
  render(
    <EvaluationComparison
      runs={[baseline, candidate, unrelated]}
      datasets={datasets}
      onTrace={onTrace}
    />
  );
  fireEvent.change(screen.getByRole('combobox', { name: '基线运行' }), {
    target: { value: 'baseline' },
  });
  expect(
    within(screen.getByRole('combobox', { name: '候选运行' })).queryByRole('option', {
      name: /unrelated/,
    })
  ).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox', { name: '候选运行' }), {
    target: { value: 'candidate' },
  });
  expect(screen.getByText('整批指标不可直接比较')).toBeVisible();
  expect(screen.getByText('历史逐例分数未固化')).toBeVisible();
  expect(screen.getByText('门禁策略不同')).toBeVisible();
  expect(screen.getByText('参考内容完全一致')).toBeVisible();
  expect(screen.queryByText('变化量')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '候选 Trace' }));
  expect(onTrace).toHaveBeenCalledWith(candidate, 'new-trace');
});
