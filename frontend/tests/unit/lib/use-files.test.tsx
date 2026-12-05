import { act, renderHook } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { backendApi } from '@/lib/backend';
import * as browserFiles from '@/lib/files';
import { useFiles } from '@/lib/use-files';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/lib/files', () => ({ saveFile: jest.fn(), readFile: jest.fn() }));

describe('personal file content transport', () => {
  const request = jest.fn();
  const download = jest.fn();
  const api = { ...backendApi, request, download };
  beforeEach(() => {
    jest.clearAllMocks();
    jest.mocked(useBackend).mockReturnValue({ api, session: null, signOut: jest.fn() });
  });

  it('uploads raw file bytes through the authenticated API instead of IndexedDB', async () => {
    request.mockResolvedValue({ id: 'blob' });
    const file = new File(['bytes'], '文件.txt', { type: 'text/plain' });
    const hook = renderHook(useFiles);
    await act(async () => hook.result.current.saveFile('blob', file));
    expect(request).toHaveBeenCalledWith(
      expect.stringContaining('/files/blob?name='),
      expect.objectContaining({ method: 'PUT', body: file })
    );
    expect(browserFiles.saveFile).not.toHaveBeenCalled();
  });

  it('returns the actual server blob and never falls back to local bytes after a server error', async () => {
    const blob = new Blob(['server'], { type: 'text/plain' });
    download.mockResolvedValueOnce(blob).mockRejectedValueOnce(new Error('forbidden'));
    const hook = renderHook(useFiles);
    expect(await hook.result.current.readFile('blob')).toBe(blob);
    await expect(hook.result.current.readFile('blob')).rejects.toThrow('forbidden');
    expect(browserFiles.readFile).not.toHaveBeenCalled();
  });

  it('cannot start another file request after the owning component has unmounted', async () => {
    const hook = renderHook(useFiles);
    const read = hook.result.current.readFile;
    hook.unmount();
    await expect(read('blob')).rejects.toThrow('账号已切换');
    expect(download).not.toHaveBeenCalled();
  });
});
