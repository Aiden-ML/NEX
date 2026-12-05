import { fireEvent, screen, waitFor } from '@testing-library/react';
import { ChannelsPage } from '@/components/collaboration/ChannelsPage';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { readFile, saveFile } from '@/lib/files';
import { clearLocalSpaceBinding } from '@/lib/local-space';
import { notifications } from '@/lib/notifications';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

// Regression: QA-FILE-001 - a missing shared file was replaced with invented text and reported as saved.
// Found by /qa on 2026-11-30. Report: docs/full-functional-acceptance.md
jest.mock('@/lib/files', () => ({ readFile: jest.fn(), saveFile: jest.fn() }));
jest.mock('@/lib/notifications', () => ({ notifications: { show: jest.fn() } }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));

describe('saving actual shared file contents', () => {
  const update = jest.fn();
  let state: ReturnType<typeof createPreviewState>;

  beforeEach(() => {
    jest.clearAllMocks();
    clearLocalSpaceBinding();
    state = createPreviewState();
    state.personalFiles = [];
    state.channels = [
      {
        id: 'fixture-channel',
        name: '文件验收',
        kind: 'group',
        members: [],
        messages: [
          {
            id: 'message',
            author: 'Fixture',
            content: '共享文件',
            time: '12:00',
            references: [{ id: 'shared-file', name: 'fixture.txt', kind: '文件' }],
          },
        ],
      },
    ];
    update.mockResolvedValue(true);
    jest.mocked(usePlatform).mockReturnValue({ state, update, storageError: false });
    jest.mocked(saveFile).mockResolvedValue();
  });

  it('reports missing bytes without inventing or saving a replacement file', async () => {
    jest.mocked(readFile).mockRejectedValue(new Error('当前浏览器没有这份文件的内容'));
    render(<ChannelsPage />);
    fireEvent.click(screen.getByRole('button', { name: '存入空间' }));
    await waitFor(() =>
      expect(notifications.show).toHaveBeenCalledWith({
        color: 'red',
        message: '当前浏览器没有这份文件的内容',
      })
    );
    expect(saveFile).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });

  it('translates preview controls while retaining the original conversation and file names', async () => {
    state.channels[0].messages[0].references![0].name = '中文文件.txt';
    render(
      <UiLanguageProvider language="en">
        <ChannelsPage />
      </UiLanguageProvider>
    );
    expect(await screen.findByRole('textbox', { name: 'Conversation message' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Save to space' })).toBeVisible();
    expect(screen.getByText('文件验收')).toBeVisible();
    expect(screen.getByText('共享文件')).toBeVisible();
    expect(screen.getByText('中文文件.txt')).toBeVisible();
  });

  it('saves the real available content and updates the personal file catalog', async () => {
    const original = new Blob(['original-fixture-bytes'], { type: 'text/plain' });
    jest.mocked(readFile).mockResolvedValue(original);
    render(<ChannelsPage />);
    fireEvent.click(screen.getByRole('button', { name: '存入空间' }));
    await waitFor(() => expect(saveFile).toHaveBeenCalledTimes(1));
    const saved = jest.mocked(saveFile).mock.calls[0][1];
    expect(saved.name).toBe('fixture.txt');
    expect(saved.size).toBe(original.size);
    const reader = new FileReader();
    const content = new Promise((resolve) => {
      reader.onload = () => resolve(reader.result);
    });
    reader.readAsText(saved);
    expect(await content).toBe('original-fixture-bytes');
    expect(update).toHaveBeenCalledTimes(1);
  });

  it('requires a local binding instead of silently saving to cloud mode', async () => {
    state.preferences.personalSpaceMode = 'local';
    render(<ChannelsPage />);
    fireEvent.click(screen.getByRole('button', { name: '存入空间' }));
    await waitFor(() =>
      expect(notifications.show).toHaveBeenCalledWith({
        color: 'red',
        message: '尚未连接本地文件夹，请先在个人空间绑定或重新授权目录',
      })
    );
    expect(readFile).not.toHaveBeenCalled();
    expect(saveFile).not.toHaveBeenCalled();
    expect(update).not.toHaveBeenCalled();
  });
});
