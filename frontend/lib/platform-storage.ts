import { parsePlatformState, STORAGE_KEY, type PlatformState } from './platform';
import { createPreviewState } from './preview-data';

/**
 * Commit one synchronous mutation under a shared, origin-wide exclusive lock.
 * Read inside the lock so queued tabs see the preceding commit. Reject storage,
 * validation and lock failures without replacing the existing snapshot.
 * Browsers without Web Locks remain read-only; there is no unsafe write fallback.
 * Coordination applies only to writers using this lock, not older open previews.
 */
export async function commitPlatformState(
  mutator: (current: PlatformState) => PlatformState,
  key = STORAGE_KEY,
  initialState = createPreviewState
): Promise<void> {
  if (!navigator.locks?.request) {
    throw new Error(
      '此浏览器不支持安全的跨标签页保存，请使用支持 Web Locks 的浏览器。已有内容仍可查看。'
    );
  }
  await navigator.locks.request(key, { mode: 'exclusive' }, () => {
    const stored = localStorage.getItem(key);
    const next = mutator(stored ? parsePlatformState(stored) : initialState());
    const sanitized = parsePlatformState(JSON.stringify(next));
    localStorage.setItem(key, JSON.stringify(sanitized));
  });
}
