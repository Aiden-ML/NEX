import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedSkills } from '@/components/workspace/ConnectedSkills';
import { backendApi } from '@/lib/backend';
import type { WorkspaceSkill } from '@/lib/skills';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

describe('server skill editor', () => {
  const request = jest.fn();
  const post = jest.fn();
  const put = jest.fn();
  const api = { ...backendApi, request, post, put };
  beforeEach(() => {
    jest.clearAllMocks();
    jest.mocked(useBackend).mockReturnValue({ api, session: null, signOut: jest.fn() });
    request.mockResolvedValue([]);
  });
  it('keeps an unsaved skill open and avoids a success notification when the server rejects it', async () => {
    post.mockRejectedValue(new Error('server unavailable'));
    render(<ConnectedSkills />);
    fireEvent.click(screen.getByRole('button', { name: '新建技能' }));
    const manifest = screen.getByRole('textbox', { name: 'SKILL.md' });
    fireEvent.change(manifest, {
      target: { value: '---\nname: test\ndescription: test\n---\nDo this' },
    });
    fireEvent.click(screen.getByRole('button', { name: '保存技能' }));
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeInTheDocument();
    expect(manifest).toHaveValue('---\nname: test\ndescription: test\n---\nDo this');
    expect(screen.queryByText(/技能已保存到服务器/)).not.toBeInTheDocument();
  });
  it('shows an assigned server skill as read-only instead of offering a local editable copy', async () => {
    request.mockResolvedValue([
      {
        id: 'skill',
        name: 'assigned',
        description: 'Assigned instructions',
        scope: 'enterprise',
        enabled: true,
        can_manage: false,
        recipients: [],
        revision: 1,
        manifest: 'Server instructions',
        updated_at: 0,
      } satisfies WorkspaceSkill,
    ]);
    render(<ConnectedSkills />);
    fireEvent.click(await screen.findByRole('button', { name: '查看技能' }));
    expect(screen.getByRole('textbox', { name: 'SKILL.md' })).toHaveAttribute('readonly');
    expect(screen.getByRole('textbox', { name: 'SKILL.md' })).toHaveValue('Server instructions');
    expect(screen.queryByRole('button', { name: '保存技能' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('启用技能')).not.toBeInTheDocument();
  });
});
