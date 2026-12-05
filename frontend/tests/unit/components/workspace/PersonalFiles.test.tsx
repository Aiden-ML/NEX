import { fireEvent, screen, waitFor } from '@testing-library/react';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { PersonalFiles } from '@/components/workspace/PersonalFiles';
import { createLocalSpaceWriter, getBoundLocalHandle, useLocalSpace } from '@/lib/local-space';
import { createPreviewState } from '@/lib/preview-data';
import { useFiles } from '@/lib/use-files';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));
jest.mock('@/lib/use-files', () => ({ useFiles: jest.fn() }));
jest.mock('@/lib/local-space', () => ({
  ...jest.requireActual('@/lib/local-space'),
  useLocalSpace: jest.fn(),
  getBoundLocalHandle: jest.fn(),
  createLocalSpaceWriter: jest.fn(),
}));
jest.mock('@/components/platform/ResizableDrawer', () => ({
  ResizableDrawer: ({ opened, children }: { opened: boolean; children: React.ReactNode }) =>
    opened ? <div role="dialog">{children}</div> : null,
}));
jest.mock('@/components/workspace/LocalFilePreview', () => ({
  LocalFilePreview: ({ file }: { file: { name: string } }) => <div>Preview: {file.name}</div>,
}));

/** Local mode must not expose cloud file controls or send local uploads to the cloud API. */
describe('personal space storage modes', () => {
  const update = jest.fn();
  const saveFile = jest.fn();
  const write = jest.fn();
  let state: ReturnType<typeof createPreviewState>;

  beforeEach(() => {
    jest.clearAllMocks();
    state = createPreviewState();
    state.personalFiles = [
      {
        id: 'cloud',
        name: 'Cloud-only.txt',
        kind: 'file',
        parentId: null,
        size: 5,
        type: 'text/plain',
        updatedAt: '',
      },
    ];
    state.preferences.personalSpaceMode = 'local';
    state.preferences.localFolderName = 'Previous-folder';
    jest.mocked(usePlatform).mockReturnValue({
      state,
      update,
      storageError: false,
      personalSpace: { loading: false, error: '', reload: jest.fn() },
    });
    jest
      .mocked(useFiles)
      .mockReturnValue({ readFile: jest.fn(), saveFile, downloadFile: jest.fn() });
    jest
      .mocked(useLocalSpace)
      .mockReturnValue({ folderName: '', connected: false, entries: [], truncated: false });
    jest.mocked(getBoundLocalHandle).mockReturnValue(null);
    jest.mocked(createLocalSpaceWriter).mockReturnValue(write);
    write.mockResolvedValue(undefined);
  });

  it.each(['admin', 'member'] as const)(
    'shows an authorization empty state for an unbound %s account',
    (role) => {
      state.profile.role = role;
      render(<PersonalFiles compact />);
      fireEvent.click(screen.getByRole('button', { name: '打开个人空间' }));
      expect(
        screen.getByText('请先选择并授权本地文件夹。云端文件不会显示在本地模式中。')
      ).toBeVisible();
      expect(screen.getByRole('button', { name: '重新授权目录（Previous-folder）' })).toBeVisible();
      expect(screen.queryByText('Cloud-only.txt')).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '新建' })).not.toBeInTheDocument();
      expect(screen.queryByRole('button', { name: '回收站' })).not.toBeInTheDocument();
      expect(
        screen.queryByText('文件与目录保存在服务器，容量包含回收站及历史文件。')
      ).not.toBeInTheDocument();
      expect(document.querySelector('input[type="file"]')).not.toBeInTheDocument();
      expect(update).not.toHaveBeenCalled();
    }
  );

  it('uploads and previews bound local files without exposing cloud records', async () => {
    jest.mocked(useLocalSpace).mockReturnValue({
      folderName: 'Actual-folder',
      connected: true,
      truncated: true,
      entries: [
        {
          path: 'local.txt',
          name: 'local.txt',
          parentPath: '',
          kind: 'file',
          size: 7,
          updatedAt: '',
        },
      ],
    });
    jest.mocked(getBoundLocalHandle).mockReturnValue({
      kind: 'directory',
      name: 'Actual-folder',
      getDirectoryHandle: jest.fn(),
      getFileHandle: jest.fn(),
    });
    render(<PersonalFiles compact />);
    fireEvent.click(screen.getByRole('button', { name: '打开个人空间' }));
    expect(
      screen.getByText(
        '目录扫描只显示前 200 项及前 4 层内容，部分文件可能未列出。请缩小绑定范围后重试。'
      )
    ).toBeVisible();
    expect(screen.queryByText('Cloud-only.txt')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'local.txt' }));
    expect(screen.getByText('Preview: local.txt')).toBeVisible();
    const file = new File(['new local bytes'], 'upload.txt');
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [file] } });
    await waitFor(() => expect(write).toHaveBeenCalledWith('upload.txt', file, ''));
    expect(saveFile).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it('continues showing server files and cloud controls in cloud mode', () => {
    state.preferences.personalSpaceMode = 'cloud';
    render(<PersonalFiles compact />);
    fireEvent.click(screen.getByRole('button', { name: '打开个人空间' }));
    expect(screen.getByText('Cloud-only.txt')).toBeVisible();
    expect(screen.getByRole('button', { name: '新建' })).toBeVisible();
    expect(screen.getByRole('button', { name: '回收站' })).toBeVisible();
    expect(screen.getByText('文件与目录保存在服务器，容量包含回收站及历史文件。')).toBeVisible();
  });
});
