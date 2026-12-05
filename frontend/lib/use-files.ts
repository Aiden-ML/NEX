'use client';

import { useEffect, useRef } from 'react';
import { useBackend } from '@/components/platform/BackendProvider';
import * as browserFiles from './files';
import { personalSpacePath } from './workspace-api';

/** Use authenticated originals when connected; preview files stay in IndexedDB. */
export function useFiles() {
  const { api } = useBackend();
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, [api]);
  function requireActive() {
    if (!active.current) {
      throw new Error('账号已切换，请在当前账号重新操作。');
    }
  }
  async function saveFile(id: string, file: File): Promise<void> {
    requireActive();
    if (!api) {
      return browserFiles.saveFile(id, file);
    }
    await api.request(
      `${personalSpacePath}/files/${encodeURIComponent(id)}?name=${encodeURIComponent(file.name)}`,
      {
        method: 'PUT',
        headers: { 'Content-Type': file.type || 'application/octet-stream' },
        body: file,
      }
    );
    requireActive();
  }
  async function readFile(id: string): Promise<Blob> {
    requireActive();
    const blob = api
      ? await api.download(`${personalSpacePath}/files/${encodeURIComponent(id)}`)
      : await browserFiles.readFile(id);
    requireActive();
    return blob;
  }
  async function downloadFile(id: string, name: string): Promise<void> {
    const blob = await readFile(id);
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = name;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return { saveFile, readFile, downloadFile };
}
