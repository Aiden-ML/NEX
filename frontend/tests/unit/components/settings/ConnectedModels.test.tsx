import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedModels } from '@/components/settings/ConnectedModels';
import { backendApi, type BackendSession } from '@/lib/backend';
import type { WorkspaceModel } from '@/lib/models';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

describe('connected model settings', () => {
  const request = jest.fn();
  const get = jest.fn();
  const post = jest.fn();
  const put = jest.fn();
  const api = { ...backendApi, request, get, post, put };
  let models: WorkspaceModel[];
  let role: 'admin' | 'member';
  beforeEach(() => {
    jest.clearAllMocks();
    role = 'admin';
    models = [
      {
        id: 'model-test',
        name: 'Actual provider',
        model: 'configured-id',
        scope: 'enterprise',
        enabled: true,
        revision: 1,
        recipients: [],
        can_manage: true,
        can_use: true,
        base_url: 'https://provider.example/v1',
        has_api_key: true,
        test_result: null,
      },
    ];
    get.mockResolvedValue([]);
    request.mockImplementation(async (path) => {
      if (path.endsWith('/policy')) {
        return { allow_personal_models: false };
      }
      if (path.endsWith('/selection')) {
        return { selected_id: null, models: [] };
      }
      if (path.endsWith('/requests')) {
        return [];
      }
      return models;
    });
  });
  function show(enterprise = false, language = 'zh-CN') {
    jest
      .mocked(useBackend)
      .mockReturnValue({ api, session: { role } as BackendSession, signOut: jest.fn() });
    render(
      <UiLanguageProvider language={language}>
        <ConnectedModels enterprise={enterprise} />
      </UiLanguageProvider>
    );
  }
  it('reports a provider test failure without a fixed successful latency', async () => {
    post.mockRejectedValue(new Error('network unavailable'));
    show(true);
    fireEvent.click(await screen.findByRole('button', { name: '测试连接 Actual provider' }));
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith('/v1/workspace/models/model-test/test', {});
    expect(screen.queryByText(/真实连接测试通过|118 ms/)).not.toBeInTheDocument();
  });
  it('retains an existing server key on edit and does not present save as a connection test', async () => {
    put.mockResolvedValue({});
    show(true);
    fireEvent.click(await screen.findByRole('button', { name: '配置 Actual provider' }));
    expect(screen.getByLabelText('API 密钥')).toHaveValue('');
    fireEvent.click(screen.getByRole('button', { name: '保存模型' }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith(
        '/v1/workspace/models/model-test',
        expect.objectContaining({ api_key: null, revision: 1 })
      )
    );
    expect(await screen.findByText(/模型配置已保存到服务器/)).toBeInTheDocument();
    expect(screen.queryByText('连接测试通过')).not.toBeInTheDocument();
  });
  it('lets an unassigned employee request the offering without granting a default model locally', async () => {
    role = 'member';
    models[0] = { ...models[0], can_manage: false, can_use: false, base_url: undefined };
    post.mockResolvedValue({ status: 'pending' });
    show();
    fireEvent.click(await screen.findByRole('button', { name: '申请使用 Actual provider' }));
    fireEvent.change(screen.getByRole('textbox', { name: '申请理由' }), {
      target: { value: 'Need authorized service' },
    });
    fireEvent.click(screen.getByRole('button', { name: '提交模型申请' }));
    expect(await screen.findByText('模型使用申请已提交。')).toBeInTheDocument();
    expect(put).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '添加模型' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '配置 Actual provider' })).not.toBeInTheDocument();
  });
  it('translates the service request flow without changing a Chinese model name or submitted data', async () => {
    role = 'member';
    models[0] = { ...models[0], name: '企业财务模型', can_manage: false, can_use: false };
    post.mockResolvedValue({ status: 'pending' });
    show(false, 'en');
    expect(await screen.findByRole('heading', { name: 'Models and services' })).toBeVisible();
    fireEvent.click(await screen.findByRole('button', { name: 'Request access 企业财务模型' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Reason for request' }), {
      target: { value: '保留原文 EN1201' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Submit model request' }));
    expect(await screen.findByText('Model access request submitted.')).toBeVisible();
    expect(post).toHaveBeenCalledWith('/v1/workspace/models/model-test/requests', {
      reason: '保留原文 EN1201',
    });
    expect(put).not.toHaveBeenCalled();
    expect(
      screen.getByRole('link', { name: 'Manage tools and subagents in Workspace' })
    ).toHaveAttribute('href', '/workspace/tools');
  });
  it('shows public member details but assigns the persisted account ID when saving a model', async () => {
    const fallback = request.getMockImplementation()!;
    request.mockImplementation(async (path: string) =>
      path.endsWith('/member-profiles')
        ? [
            {
              id: 'member-id',
              username: 'engineer',
              role: 'member',
              name: '测试工程师',
              position: '财务分析岗',
              bio: '只分析合成数据',
            },
          ]
        : fallback(path)
    );
    get.mockResolvedValue([{ id: 'member-id', username: 'engineer', role: 'member' }]);
    put.mockResolvedValue({});
    show(true);
    fireEvent.click(await screen.findByRole('button', { name: '配置 Actual provider' }));
    const recipient = await screen.findByRole('checkbox', {
      name: /测试工程师.*engineer.*财务分析岗.*只分析合成数据/,
    });
    fireEvent.click(recipient);
    fireEvent.click(screen.getByRole('button', { name: '保存模型' }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith(
        '/v1/workspace/models/model-test',
        expect.objectContaining({ recipients: ['member-id'] })
      )
    );
  });
});
