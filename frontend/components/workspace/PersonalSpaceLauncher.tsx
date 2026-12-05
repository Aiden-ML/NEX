'use client';

import { ArrowUpRight, Folder } from 'lucide-react';
import { useUiText } from '@/lib/ui-text';
import styles from './knowledgeWorkspace.module.css';

/** Compact entry keeps the file manager available without dominating the library list. */
export function PersonalSpaceLauncher({
  onOpen,
  files,
  folders,
}: {
  onOpen: () => void;
  files: number;
  folders: number;
}) {
  const t = useUiText();
  return (
    <button
      type="button"
      onClick={onOpen}
      className={styles.personalSpace}
      aria-label={t('打开个人空间')}
    >
      <Folder size={20} strokeWidth={1.6} aria-hidden />
      <span>
        <strong>{t('个人空间')}</strong>
        <small>
          {t('{files} 个文件 · {folders} 个文件夹 · 上传、预览与本地目录', { files, folders })}
        </small>
      </span>
      <ArrowUpRight size={17} aria-hidden />
    </button>
  );
}
