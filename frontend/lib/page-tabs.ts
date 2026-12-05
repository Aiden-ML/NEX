/** Return true only for home new-chat and individual conversation routes. */
export function isConversationTabPath(path: string): boolean {
  return path === '/' || path.startsWith('/chat/');
}

/** Identify the active conversation tab key, or empty string when viewing non-chat feature routes. */
export function pageTabKey(path: string): string {
  return isConversationTabPath(path) ? path : '';
}

/** Keep the home new-conversation tab first and track only opened conversations in the top bar. */
export function rememberTabPath(paths: string[], path: string): string[] {
  const tabs = new Map([['/', '/']]);
  for (const location of paths) {
    if (isConversationTabPath(location)) {
      tabs.set(location, location);
    }
  }
  if (isConversationTabPath(path)) {
    tabs.set(path, path);
  }
  return [...tabs.values()];
}
