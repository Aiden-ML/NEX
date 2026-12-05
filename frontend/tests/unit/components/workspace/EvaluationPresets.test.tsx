import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { EvaluationPresets } from '@/components/workspace/EvaluationPresets';
import { backendApi, type BackendSession } from '@/lib/backend';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

describe('persisted evaluation definitions', () => {
  const request = jest.fn();
  const post = jest.fn();
  beforeEach(() => {
    jest.clearAllMocks();
    request.mockImplementation(async (path: string) =>
      path.endsWith('/metrics') ? { quality_metrics: ['correctness', 'case_coverage'] } : []
    );
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, request, post },
      session: { role: 'admin' } as BackendSession,
      signOut: jest.fn(),
    });
  });
  it('keeps a prompt draft on server rejection and never reports it as saved', async () => {
    post.mockRejectedValue(new Error('offline'));
    render(<EvaluationPresets kind="prompt" />);
    fireEvent.change(screen.getByRole('textbox', { name: 'Prompt 名称' }), {
      target: { value: 'Prompt fixture' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: '评测指令' }), {
      target: { value: 'Preserve this unsaved instruction' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存新版本' }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeVisible();
    expect(screen.getByRole('textbox', { name: '评测指令' })).toHaveValue(
      'Preserve this unsaved instruction'
    );
    expect(
      screen.queryByText('新版本已保存，可以在数据集评测中选择使用。')
    ).not.toBeInTheDocument();
  });
  it('rejects malformed gate thresholds without submitting them', async () => {
    render(<EvaluationPresets kind="gate" />);
    fireEvent.change(screen.getByRole('textbox', { name: '门禁预设名称' }), {
      target: { value: 'Gate fixture' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: '门禁指标下限' }), {
      target: { value: 'correctness=NaN' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存新版本' }));
    expect(
      await screen.findByText('每行填写一个有效指标下限，例如 correctness=1，不要重复指标。')
    ).toBeVisible();
    expect(post).not.toHaveBeenCalled();
  });
  it('adds the exact saved answer rule version to a gate instead of substituting its display name', async () => {
    const id = `evalpreset_${'a'.repeat(32)}`;
    request.mockImplementation(async (path: string) =>
      path.endsWith('/metrics')
        ? { quality_metrics: ['correctness'] }
        : path.endsWith('/evaluator')
          ? [
              {
                id,
                name: '禁止标记',
                version: 2,
                enabled: true,
                payload: { kind: 'excludes_all', terms: ['MARK'], case_sensitive: true },
              },
            ]
          : []
    );
    post.mockResolvedValue({});
    render(<EvaluationPresets kind="gate" />);
    fireEvent.click(await screen.findByRole('button', { name: '加入门禁 禁止标记 v2' }));
    expect(screen.getByRole('textbox', { name: '门禁指标下限' })).toHaveValue(`custom:${id}=1`);
    fireEvent.change(screen.getByRole('textbox', { name: '门禁预设名称' }), {
      target: { value: '规则门禁' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存新版本' }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/v1/evaluations/presets/gate', {
        name: '规则门禁',
        version: 1,
        minimums: { [`custom:${id}`]: 1 },
      })
    );
  });
});
