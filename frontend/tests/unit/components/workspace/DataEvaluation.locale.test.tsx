import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedEvaluation } from '@/components/workspace/ConnectedEvaluation';
import { EvaluationAnswerRules } from '@/components/workspace/EvaluationAnswerRules';
import { backendApi } from '@/lib/backend';
import { UiLanguageProvider } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/lib/use-backend-query', () => ({ useBackendQuery: jest.fn() }));

beforeEach(() => {
  jest.mocked(useBackend).mockReturnValue({ api: backendApi, session: null, signOut: jest.fn() });
  jest.mocked(useBackendQuery).mockImplementation((path) => ({
    data:
      path === '/v1/evaluations/runs'
        ? [
            {
              id: 'passed',
              dataset_id: 'dataset',
              target_version: '原始通过版本',
              passed: true,
              gate: null,
              metrics: [],
            },
            {
              id: 'failed',
              dataset_id: 'dataset',
              target_version: '原始失败版本',
              passed: false,
              gate: null,
              metrics: [],
            },
          ]
        : path === '/v1/evaluations/datasets'
          ? [{ id: 'dataset', name: '中文数据集', version: 1 }]
          : path === '/v1/evaluations/presets/evaluator'
            ? [
                {
                  id: 'rule-proof',
                  name: '中文规则名称',
                  version: 2,
                  enabled: true,
                  payload: { kind: 'excludes_all', terms: ['不要翻译词句'], case_sensitive: true },
                },
              ]
            : path
              ? []
              : undefined,
    error: undefined,
    loading: false,
    reload: jest.fn(),
  }));
});

it('translates evaluation filters while preserving their behavior and original dataset/target names', () => {
  render(
    <UiLanguageProvider language="en">
      <ConnectedEvaluation />
    </UiLanguageProvider>
  );
  expect(screen.getByRole('heading', { name: 'Evaluations' })).toBeVisible();
  expect(screen.getAllByRole('cell', { name: '中文数据集 · v1' })).toHaveLength(2);
  fireEvent.change(screen.getByRole('combobox', { name: 'Gate result' }), {
    target: { value: '失败' },
  });
  expect(screen.getByText('原始失败版本')).toBeVisible();
  expect(screen.queryByText('原始通过版本')).not.toBeInTheDocument();
});

it('translates answer-rule controls without translating saved names or matching terms', () => {
  const onSelect = jest.fn();
  render(
    <UiLanguageProvider language="en">
      <EvaluationAnswerRules onSelect={onSelect} />
    </UiLanguageProvider>
  );
  expect(screen.getByRole('heading', { name: 'Custom answer checks' })).toBeVisible();
  expect(screen.getByRole('combobox', { name: 'Answer check type' })).toHaveTextContent(
    'Must contain all terms'
  );
  expect(screen.getByText('不要翻译词句')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Add to gate 中文规则名称 v2' }));
  expect(onSelect).toHaveBeenCalledWith('custom:rule-proof');
});
