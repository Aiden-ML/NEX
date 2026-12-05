'use client';

import { useState } from 'react';
import { FolderPlus } from 'lucide-react';
import { AppActionIcon as ActionIcon } from '@/components/ui/AppButton';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { createLocalSpaceWriter } from '@/lib/local-space';
import { notifications } from '@/lib/notifications';
import type { PersonalEntry } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { useFiles } from '@/lib/use-files';
import { usePlatform } from '../platform/PlatformProvider';

/** A user click authorizes saving this output to their own space; no background assistant write permission is granted. */
export function SaveToSpaceButton({
  name,
  content,
  fileId,
}: {
  name: string;
  content?: string;
  fileId?: string;
}) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const { readFile, saveFile } = useFiles();
  const [busy, setBusy] = useState(false);
  const save = async () => {
    const storageMode = state.preferences.personalSpaceMode ?? 'cloud';
    if (
      storageMode === 'cloud' &&
      fileId &&
      state.personalFiles.some((entry) => entry.id === fileId && !entry.trashed)
    ) {
      notifications.show({ message: t('这份文件已在个人空间中') });
      return;
    }
    setBusy(true);
    try {
      // Capture local authorization before reading a server file; never fall back to cloud on failure.
      const writeToFolder = storageMode === 'local' ? createLocalSpaceWriter() : null;
      const original = state.personalFiles.find((entry) => entry.id === fileId);
      const blob = fileId
        ? await readFile(original?.storageId ?? fileId)
        : new Blob([content ?? ''], { type: 'text/markdown;charset=utf-8' });
      const safeName =
        Array.from(name)
          .map((character) => (character.charCodeAt(0) < 32 ? '-' : character))
          .join('')
          .replace(/[/\\]/g, '-')
          .slice(0, 120) || t('助手产物.md');
      if (writeToFolder) {
        await writeToFolder(safeName, blob);
        notifications.show({ message: t('已保存到绑定的本地文件夹：{name}', { name: safeName }) });
        return;
      }
      const id = crypto.randomUUID();
      await saveFile(id, new File([blob], safeName, { type: blob.type }));
      if (
        await update((current) => {
          let finalName = safeName;
          const extensionIndex = safeName.lastIndexOf('.');
          const base = extensionIndex > 0 ? safeName.slice(0, extensionIndex) : safeName;
          const extension = extensionIndex > 0 ? safeName.slice(extensionIndex) : '';
          let suffix = 2;
          while (
            current.personalFiles.some(
              (entry) => !entry.trashed && entry.parentId === null && entry.name === finalName
            )
          ) {
            finalName = `${base} (${suffix++})${extension}`;
          }
          const entry: PersonalEntry = {
            id,
            name: finalName,
            kind: 'file',
            parentId: null,
            size: blob.size,
            type: blob.type,
            updatedAt: new Date().toISOString(),
          };
          return { ...current, personalFiles: [...current.personalFiles, entry] };
        })
      ) {
        notifications.show({ message: t('已保存到个人空间，可在知识库中管理') });
      }
    } catch (error) {
      notifications.show({
        color: 'red',
        message: error instanceof Error ? t(error.message) : t('未能保存文件'),
      });
    } finally {
      setBusy(false);
    }
  };
  return (
    <Tooltip label={t('保存到个人空间')}>
      <ActionIcon
        variant="subtle"
        color="gray"
        aria-label={t('保存到个人空间')}
        loading={busy}
        onClick={save}
      >
        <FolderPlus size={15} />
      </ActionIcon>
    </Tooltip>
  );
}
