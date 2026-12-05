import { screen } from '@testing-library/react';
import { LocalFilePreview } from '@/components/workspace/LocalFilePreview';
import { readLocalSpaceFile } from '@/lib/local-space';
import { render } from '@/tests/helpers';

jest.mock('@/lib/local-space', () => ({ readLocalSpaceFile: jest.fn() }));

describe('local file content preview', () => {
  beforeEach(() => jest.clearAllMocks());
  it('reads the bound path and displays real text without interpreting markup', async () => {
    const original = '<script>synthetic-only</script>\n住宿上限 480 元';
    jest.mocked(readLocalSpaceFile).mockResolvedValue(
      Object.assign(new File([original], 'policy.txt', { type: 'text/plain' }), {
        text: async () => original,
      })
    );
    const { container } = render(
      <LocalFilePreview
        file={{ path: 'Policies/policy.txt', name: 'policy.txt' }}
        onClose={() => {}}
      />
    );
    expect(await screen.findByText(/住宿上限 480 元/)).toHaveTextContent(
      '<script>synthetic-only</script>'
    );
    expect(readLocalSpaceFile).toHaveBeenCalledWith('Policies/policy.txt');
    expect(container.querySelector('script')).toBeNull();
  });
  it('shows a lost folder authorization as an error without fabricated file contents', async () => {
    jest
      .mocked(readLocalSpaceFile)
      .mockRejectedValue(new Error('请先在个人空间重新授权本地文件夹'));
    render(
      <LocalFilePreview file={{ path: 'policy.txt', name: 'policy.txt' }} onClose={() => {}} />
    );
    expect(await screen.findByText('请先在个人空间重新授权本地文件夹')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '下载本地原件' })).not.toBeInTheDocument();
  });
});
