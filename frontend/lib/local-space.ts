'use client';

/** Keep a browser-authorized local folder in memory and invalidate pending work on account changes. */
import { useSyncExternalStore } from 'react';

type LocalFileHandle = {
  kind: 'file';
  name: string;
  getFile: () => Promise<File>;
  createWritable: () => Promise<{
    write: (data: Blob) => Promise<void>;
    close: () => Promise<void>;
    abort?: () => Promise<void>;
  }>;
};

export type LocalDirectoryHandle = {
  kind: 'directory';
  name: string;
  entries?: () => AsyncIterableIterator<[string, LocalDirectoryHandle | LocalFileHandle]>;
  getDirectoryHandle: (
    name: string,
    options?: { create?: boolean }
  ) => Promise<LocalDirectoryHandle>;
  getFileHandle: (name: string, options?: { create?: boolean }) => Promise<LocalFileHandle>;
};

type DirectoryPickerWindow = Window & {
  showDirectoryPicker?: (options?: {
    mode?: 'read' | 'readwrite';
  }) => Promise<LocalDirectoryHandle>;
};

type LocalSpaceEntry = {
  path: string;
  name: string;
  parentPath: string;
  kind: 'file' | 'folder';
  size: number;
  updatedAt: string;
};

type LocalSpaceSnapshot = {
  folderName: string;
  connected: boolean;
  entries: LocalSpaceEntry[];
  truncated: boolean;
};

let boundHandle: LocalDirectoryHandle | null = null;
let bindingRevision = 0;
const disconnected: LocalSpaceSnapshot = {
  folderName: '',
  connected: false,
  entries: [],
  truncated: false,
};
let snapshot: LocalSpaceSnapshot = disconnected;
const listeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) {
    listener();
  }
}

function requireCurrentBinding(handle: LocalDirectoryHandle, revision: number) {
  if (boundHandle !== handle || bindingRevision !== revision) {
    throw new Error('账号或本地文件夹已切换，请重新连接本地文件夹。');
  }
}

async function scanDirectory(
  dir: LocalDirectoryHandle,
  prefix = '',
  depth = 0,
  acc: LocalSpaceEntry[] = [],
  scan = { truncated: false }
): Promise<LocalSpaceEntry[]> {
  if (!dir.entries) {
    return acc;
  }
  if (depth > 3) {
    scan.truncated = true;
    return acc;
  }
  for await (const [name, handle] of dir.entries()) {
    if (name.startsWith('.')) {
      continue;
    }
    if (acc.length >= 200) {
      scan.truncated = true;
      break;
    }
    const relPath = prefix ? `${prefix}/${name}` : name;
    if (handle.kind === 'directory') {
      acc.push({
        path: relPath,
        name,
        parentPath: prefix,
        kind: 'folder',
        size: 0,
        updatedAt: '',
      });
      await scanDirectory(handle, relPath, depth + 1, acc, scan);
    } else {
      let size = 0;
      let updatedAt = '';
      try {
        const file = await handle.getFile();
        size = file.size;
        updatedAt = new Date(file.lastModified).toISOString();
      } catch {
        /* Metadata remains optional if a local file is temporarily locked. */
      }
      acc.push({
        path: relPath,
        name,
        parentPath: prefix,
        kind: 'file',
        size,
        updatedAt,
      });
    }
  }
  return acc;
}

/** Rescan the current folder; an obsolete scan cannot replace the current account's snapshot. */
export async function refreshLocalSpace(): Promise<LocalSpaceSnapshot> {
  const handle = boundHandle;
  const revision = bindingRevision;
  if (!handle) {
    snapshot = disconnected;
    emit();
    return snapshot;
  }
  const scan = { truncated: false };
  const entries = await scanDirectory(handle, '', 0, [], scan);
  if (boundHandle !== handle || bindingRevision !== revision) {
    return snapshot;
  }
  snapshot = { folderName: handle.name, connected: true, entries, truncated: scan.truncated };
  emit();
  return snapshot;
}

/** Ask the browser for read/write access; reject a picker completed after an account or folder change. */
export async function bindLocalSpaceFolder(): Promise<LocalDirectoryHandle | null> {
  const picker = (window as DirectoryPickerWindow).showDirectoryPicker;
  if (!picker) {
    throw new Error('当前浏览器不支持绑定本地文件夹，请使用 Chrome 或 Edge 浏览器。');
  }
  const revision = ++bindingRevision;
  const handle = await picker({ mode: 'readwrite' });
  if (bindingRevision !== revision) {
    throw new Error('账号或本地文件夹已切换，请重新连接本地文件夹。');
  }
  boundHandle = handle;
  await refreshLocalSpace();
  requireCurrentBinding(handle, revision);
  return handle;
}

/** Release the in-memory handle and invalidate pending work; do not delete files or revoke OS permissions. */
export function clearLocalSpaceBinding() {
  bindingRevision += 1;
  boundHandle = null;
  snapshot = disconnected;
  emit();
}

/** Return only the currently bound handle, or null when this account must reauthorize a folder. */
export function getBoundLocalHandle() {
  return boundHandle;
}

export type LocalSpaceWriter = (
  fileName: string,
  blob: Blob,
  subFolderPath?: string
) => Promise<void>;

/** Capture the current folder authorization for a batch or an operation that reads data before writing. */
export function createLocalSpaceWriter(): LocalSpaceWriter {
  const handle = boundHandle;
  const revision = bindingRevision;
  if (!handle) {
    throw new Error('尚未连接本地文件夹，请先在个人空间绑定或重新授权目录');
  }
  return async (fileName, blob, subFolderPath = '') => {
    requireCurrentBinding(handle, revision);
    await writeFileToLocalSpace(fileName, blob, subFolderPath);
  };
}

/** Read a relative file path; discard the result if the account or selected folder changes while reading. */
export async function readLocalSpaceFile(relPath: string): Promise<File> {
  const root = boundHandle;
  const revision = bindingRevision;
  if (!root) {
    throw new Error('请先在个人空间重新授权本地文件夹');
  }
  const parts = relPath.split('/').filter(Boolean);
  let dir = root;
  for (const seg of parts.slice(0, -1)) {
    dir = await dir.getDirectoryHandle(seg);
    requireCurrentBinding(root, revision);
  }
  const fileHandle = await dir.getFileHandle(parts.at(-1)!);
  requireCurrentBinding(root, revision);
  const file = await fileHandle.getFile();
  requireCurrentBinding(root, revision);
  return file;
}

/** Save a file beneath the current folder and close its stream; abort an obsolete write before commit. */
export async function writeFileToLocalSpace(
  fileName: string,
  blob: Blob,
  subFolderPath = ''
): Promise<void> {
  const root = boundHandle;
  const revision = bindingRevision;
  if (!root) {
    throw new Error('尚未连接本地文件夹，请先在个人空间绑定或重新授权目录');
  }
  let dir = root;
  for (const seg of subFolderPath.split('/').filter(Boolean)) {
    dir = await dir.getDirectoryHandle(seg, { create: true });
    requireCurrentBinding(root, revision);
  }
  const handle = await dir.getFileHandle(fileName, { create: true });
  requireCurrentBinding(root, revision);
  const writable = await handle.createWritable();
  try {
    requireCurrentBinding(root, revision);
    await writable.write(blob);
    requireCurrentBinding(root, revision);
    await writable.close();
  } catch (error) {
    try {
      await writable.abort?.();
    } catch {
      /* Preserve the original write error when stream cleanup also fails. */
    }
    throw error;
  }
  await refreshLocalSpace();
}

/** Subscribe to the stable folder snapshot; server rendering always starts disconnected. */
export function useLocalSpace(): LocalSpaceSnapshot {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => snapshot,
    () => disconnected
  );
}
