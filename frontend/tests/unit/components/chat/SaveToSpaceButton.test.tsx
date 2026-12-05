import { fireEvent, screen, waitFor } from '@testing-library/react';
import { SaveToSpaceButton } from '@/components/chat/SaveToSpaceButton';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { createLocalSpaceWriter } from '@/lib/local-space';
import { notifications } from '@/lib/notifications';
import { createPreviewState } from '@/lib/preview-data';
import { useFiles } from '@/lib/use-files';
import { render } from '@/tests/helpers';

jest.mock('@/lib/local-space', () => ({ createLocalSpaceWriter: jest.fn() }));
jest.mock('@/lib/notifications', () => ({ notifications: { show: jest.fn() } }));
jest.mock('@/lib/use-files', () => ({ useFiles: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));

/** Saving an output must honor the selected storage destination without silently falling back. */
describe('output storage destination', () => {
  const readFile = jest.fn();
  const saveFile = jest.fn();
  const update = jest.fn();
  const write = jest.fn();
  let state: ReturnType<typeof createPreviewState>;

  beforeEach(() => {
    jest.clearAllMocks();
    state = createPreviewState();
    state.personalFiles = [];
    state.preferences.personalSpaceMode = 'local';
    jest.mocked(usePlatform).mockReturnValue({ state, update, storageError: false });
    jest.mocked(useFiles).mockReturnValue({ readFile, saveFile, downloadFile: jest.fn() });
    jest.mocked(createLocalSpaceWriter).mockReturnValue(write);
    write.mockResolvedValue(undefined);
    update.mockResolvedValue(true);
  });

  it('rejects an unauthorized local destination before reading or uploading any bytes', async () => {
    jest.mocked(createLocalSpaceWriter).mockImplementation(() => {
      throw new Error('尚未连接本地文件夹，请先在个人空间绑定或重新授权目录');
    });
    render(<SaveToSpaceButton name="result.md" fileId="cloud-file" />);
    fireEvent.click(screen.getByRole('button', { name: '保存到个人空间' }));
    await waitFor(() =>
      expect(notifications.show).toHaveBeenCalledWith(expect.objectContaining({ color: 'red' }))
    );
    expect(readFile).not.toHaveBeenCalled();
    expect(saveFile).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it('writes generated contents directly to the authorized folder without cloud changes', async () => {
    render(<SaveToSpaceButton name="report.md" content="local result" />);
    fireEvent.click(screen.getByRole('button', { name: '保存到个人空间' }));
    await waitFor(() => expect(write).toHaveBeenCalledWith('report.md', expect.any(Blob)));
    expect(write.mock.calls[0][1].size).toBe(new Blob(['local result']).size);
    expect(saveFile).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it('can copy an existing cloud original to local storage without the cloud duplicate shortcut', async () => {
    state.personalFiles = [
      {
        id: 'cloud-file',
        name: '原件.md',
        kind: 'file',
        parentId: null,
        size: 5,
        type: 'text/plain',
        updatedAt: '',
      },
    ];
    const original = new Blob(['bytes']);
    readFile.mockResolvedValue(original);
    render(<SaveToSpaceButton name="原件.md" fileId="cloud-file" />);
    fireEvent.click(screen.getByRole('button', { name: '保存到个人空间' }));
    await waitFor(() => expect(write).toHaveBeenCalledWith('原件.md', original));
    expect(readFile).toHaveBeenCalledWith('cloud-file');
    expect(saveFile).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it('retains the existing server upload and catalogue update in cloud mode', async () => {
    state.preferences.personalSpaceMode = 'cloud';
    render(<SaveToSpaceButton name="cloud.md" content="server result" />);
    fireEvent.click(screen.getByRole('button', { name: '保存到个人空间' }));
    await waitFor(() => expect(update).toHaveBeenCalledTimes(1));
    expect(saveFile).toHaveBeenCalledWith(
      expect.any(String),
      expect.objectContaining({ name: 'cloud.md' })
    );
    expect(createLocalSpaceWriter).not.toHaveBeenCalled();
    expect(write).not.toHaveBeenCalled();
  });
});
