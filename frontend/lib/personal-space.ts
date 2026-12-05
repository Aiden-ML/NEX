import type { PersonalEntry, PlatformState } from './platform';

/** Resolve a display path for @ references. Folder IDs, rather than typed paths, define hierarchy. */
export function personalFilePath(entries: PersonalEntry[], id: string): string {
  const parts: string[] = [];
  const visited = new Set<string>();
  let entry = entries.find((item) => item.id === id);
  while (entry && !visited.has(entry.id)) {
    visited.add(entry.id);
    parts.unshift(entry.name);
    entry = entries.find((item) => item.id === entry?.parentId);
  }
  return parts.join('/');
}

/** Reject ambiguous names within a folder. No filesystem path is accepted. */
export function checkPersonalName(
  entries: PersonalEntry[],
  name: string,
  parentId: string | null,
  excluding?: string
): string {
  const trimmed = name.trim();
  if (
    !trimmed ||
    /[/\\]/.test(trimmed) ||
    Array.from(trimmed).some((character) => character.charCodeAt(0) < 32) ||
    trimmed === '.' ||
    trimmed === '..'
  ) {
    throw new Error('请输入有效名称，名称不能包含斜杠');
  }
  if (
    entries.some(
      (entry) =>
        !entry.trashed &&
        entry.parentId === parentId &&
        entry.id !== excluding &&
        entry.name.toLocaleLowerCase() === trimmed.toLocaleLowerCase()
    )
  ) {
    throw new Error('此文件夹中已有同名内容');
  }
  return trimmed;
}

function descendantIds(entries: PersonalEntry[], roots: string[]): Set<string> {
  const ids = new Set(roots);
  let changed = true;
  while (changed) {
    changed = false;
    for (const entry of entries) {
      if (entry.parentId && ids.has(entry.parentId) && !ids.has(entry.id)) {
        ids.add(entry.id);
        changed = true;
      }
    }
  }
  return ids;
}

/** Move files/folders atomically; a folder cannot be moved into itself or its descendants. */
export function movePersonalEntries(
  state: PlatformState,
  ids: string[],
  parentId: string | null
): PlatformState {
  if (
    parentId &&
    !state.personalFiles.some(
      (entry) => entry.id === parentId && entry.kind === 'folder' && !entry.trashed
    )
  ) {
    throw new Error('目标文件夹不存在');
  }
  if (parentId && descendantIds(state.personalFiles, ids).has(parentId)) {
    throw new Error('不能移动到自身或其子文件夹中');
  }
  const moving = state.personalFiles.filter((entry) => ids.includes(entry.id) && !entry.trashed);
  const movingIds = new Set(moving.map((entry) => entry.id));
  const next = state.personalFiles.filter((entry) => !movingIds.has(entry.id));
  for (const entry of moving) {
    checkPersonalName(next, entry.name, parentId);
    next.push({ ...entry, parentId, updatedAt: new Date().toISOString() });
  }
  return { ...state, personalFiles: next };
}

/** Deletion uses a recoverable trash group; referenced blobs are retained for existing conversations. */
export function trashPersonalEntry(state: PlatformState, id: string): PlatformState {
  const ids = descendantIds(state.personalFiles, [id]);
  return {
    ...state,
    personalFiles: state.personalFiles.map((entry) =>
      ids.has(entry.id) && !entry.trashed ? { ...entry, trashed: true, trashRoot: id } : entry
    ),
  };
}

export function restorePersonalEntry(state: PlatformState, id: string): PlatformState {
  const root = state.personalFiles.find((entry) => entry.id === id);
  if (!root) {
    return state;
  }
  const parentId = state.personalFiles.some((entry) => entry.id === root.parentId && !entry.trashed)
    ? root.parentId
    : null;
  checkPersonalName(state.personalFiles, root.name, parentId, root.id);
  return {
    ...state,
    personalFiles: state.personalFiles.map((entry) =>
      entry.trashRoot === id
        ? {
            ...entry,
            parentId: entry.id === id ? parentId : entry.parentId,
            trashed: false,
            trashRoot: undefined,
          }
        : entry
    ),
  };
}
