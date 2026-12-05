import {
  bindLocalSpaceFolder,
  clearLocalSpaceBinding,
  createLocalSpaceWriter,
  getBoundLocalHandle,
  readLocalSpaceFile,
  refreshLocalSpace,
  writeFileToLocalSpace,
  type LocalDirectoryHandle,
} from '@/lib/local-space';

// Regression: QA-SPACE-001 - account changes could retain or restore another account's local folder.
// Found by /qa on 2026-11-30. Report: docs/full-functional-acceptance.md
type PickerWindow = Window & { showDirectoryPicker?: () => Promise<LocalDirectoryHandle> };
const pickerWindow = window as PickerWindow;

function deferred<Value>() {
  let resolve!: (value: Value) => void;
  const promise = new Promise<Value>((complete) => {
    resolve = complete;
  });
  return { promise, resolve };
}

function directory(name: string): LocalDirectoryHandle {
  return {
    kind: 'directory',
    name,
    entries: async function* () {},
    getDirectoryHandle: jest.fn(),
    getFileHandle: jest.fn(),
  };
}

describe('local folder operations and account boundaries', () => {
  const originalPicker = pickerWindow.showDirectoryPicker;
  beforeEach(() => {
    clearLocalSpaceBinding();
  });
  afterEach(() => {
    clearLocalSpaceBinding();
    pickerWindow.showDirectoryPicker = originalPicker;
  });

  it('does not restore a folder when its picker resolves after the account changes', async () => {
    const picked = deferred<LocalDirectoryHandle>();
    pickerWindow.showDirectoryPicker = jest.fn(() => picked.promise);
    const binding = bindLocalSpaceFolder();
    clearLocalSpaceBinding();
    picked.resolve(directory('previous-account'));
    await expect(binding).rejects.toThrow(/切换|重新/);
    expect(getBoundLocalHandle()).toBeNull();
  });

  it('discards an obsolete scan instead of restoring the previous folder', async () => {
    const handle = directory('original');
    pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(handle);
    await bindLocalSpaceFolder();
    const scanned = deferred<void>();
    handle.entries = async function* () {
      await scanned.promise;
      yield* [];
    };
    const refresh = refreshLocalSpace();
    clearLocalSpaceBinding();
    scanned.resolve();
    await expect(refresh).resolves.toMatchObject({ connected: false, folderName: '' });
    expect(getBoundLocalHandle()).toBeNull();
  });

  it('does not return a previous account file after a pending read completes', async () => {
    const handle = directory('original');
    pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(handle);
    await bindLocalSpaceFolder();
    const reading = deferred<File>();
    handle.getFileHandle = jest.fn().mockResolvedValue({ getFile: () => reading.promise });
    const result = readLocalSpaceFile('private.txt');
    await Promise.resolve();
    clearLocalSpaceBinding();
    reading.resolve(new File(['fixture'], 'private.txt'));
    await expect(result).rejects.toThrow(/切换|重新/);
  });

  it('aborts a stale writable before writing or committing to the old folder', async () => {
    const handle = directory('original');
    pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(handle);
    await bindLocalSpaceFolder();
    const writable = { write: jest.fn(), close: jest.fn(), abort: jest.fn() };
    const opening = deferred<typeof writable>();
    const createWritable = jest.fn(() => opening.promise);
    handle.getFileHandle = jest.fn().mockResolvedValue({ createWritable });
    const result = writeFileToLocalSpace('fixture.txt', new Blob(['fixture']));
    await Promise.resolve();
    expect(createWritable).toHaveBeenCalledTimes(1);
    clearLocalSpaceBinding();
    opening.resolve(writable);
    await expect(result).rejects.toThrow(/切换|重新/);
    expect(writable.write).not.toHaveBeenCalled();
    expect(writable.close).not.toHaveBeenCalled();
    expect(writable.abort).toHaveBeenCalledTimes(1);
  });

  it('writes and closes a file in the selected nested folder before reporting success', async () => {
    const root = directory('root');
    const child = directory('reports');
    const writable = { write: jest.fn(), close: jest.fn() };
    root.getDirectoryHandle = jest.fn().mockResolvedValue(child);
    child.getFileHandle = jest.fn().mockResolvedValue({
      createWritable: jest.fn().mockResolvedValue(writable),
    });
    pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(root);
    await bindLocalSpaceFolder();
    const content = new Blob(['fixture']);
    await writeFileToLocalSpace('fixture.txt', content, 'reports');
    expect(root.getDirectoryHandle).toHaveBeenCalledWith('reports', { create: true });
    expect(child.getFileHandle).toHaveBeenCalledWith('fixture.txt', { create: true });
    expect(writable.write).toHaveBeenCalledWith(content);
    expect(writable.close).toHaveBeenCalledTimes(1);
    expect(writable.write.mock.invocationCallOrder[0]).toBeLessThan(
      writable.close.mock.invocationCallOrder[0]
    );
  });

  it('keeps a batch writer tied to its authorization even when the same handle is rebound', async () => {
    const handle = directory('shared-device-folder');
    pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(handle);
    await bindLocalSpaceFolder();
    const writeForOriginalAccount = createLocalSpaceWriter();
    clearLocalSpaceBinding();
    await bindLocalSpaceFolder();
    await expect(writeForOriginalAccount('previous.txt', new Blob(['fixture']))).rejects.toThrow(
      /切换|重新/
    );
    expect(handle.getFileHandle).not.toHaveBeenCalled();
  });

  it.each([
    [200, false],
    [201, true],
  ] as const)('reports whether a %s-entry scan omitted files', async (count, truncated) => {
    const root = directory('bounded');
    root.entries = async function* () {
      for (let index = 0; index < count; index += 1) {
        const name = `file-${index}.txt`;
        yield [
          name,
          {
            kind: 'file',
            name,
            getFile: async () => new File(['fixture'], name),
            createWritable: jest.fn(),
          },
        ];
      }
    };
    pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(root);
    await bindLocalSpaceFolder();
    expect(await refreshLocalSpace()).toMatchObject({ connected: true, truncated });
    expect((await refreshLocalSpace()).entries).toHaveLength(Math.min(count, 200));
  });

  it('reports omitted deeper directories instead of declaring a complete scan', async () => {
    let child = directory('level-4');
    for (let depth = 3; depth >= 0; depth -= 1) {
      const nested = child;
      const parent = directory(`level-${depth}`);
      parent.entries = async function* () {
        yield [nested.name, nested];
      };
      child = parent;
    }
    pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(child);
    await bindLocalSpaceFolder();
    expect(await refreshLocalSpace()).toMatchObject({ connected: true, truncated: true });
  });
});
