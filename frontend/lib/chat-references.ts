export type ChatReference = { id: string; name: string; kind: string };
export type ChatDraft = { input: string; references: ChatReference[] };

/** Append a confirmed handoff without replacing any existing draft text or references. */
export function appendChatDraft(current: ChatDraft, incoming: ChatDraft): ChatDraft {
  const input = [current.input, incoming.input].filter(Boolean).join('\n\n');
  const references = new Map(current.references.map((item) => [`${item.kind}:${item.id}`, item]));
  for (const item of incoming.references) {
    const key = `${item.kind}:${item.id}`;
    if (!references.has(key)) {
      references.set(key, item);
    }
  }
  return { input, references: [...references.values()] };
}

export type ComposerToken = { symbol: '@' | '/'; start: number; end: number; query: string };

/** Find the completion token immediately before the cursor, outside ordinary words and URLs. */
export function composerToken(input: string, end: number): ComposerToken | null {
  const match = input.slice(0, end).match(/(?:^|\s)(@[^@\s]*|\/[^/@\s]*)$/);
  if (!match) {
    return null;
  }
  const token = match[1];
  return {
    symbol: token.startsWith('@') ? '@' : '/',
    start: end - token.length,
    end,
    query: token.slice(1),
  };
}

/** Remove only the selected token and preserve the text on both sides of the cursor. */
export function removeComposerToken(input: string, token?: ComposerToken): string {
  if (!token || input.slice(token.start, token.end) !== token.symbol + token.query) {
    return input;
  }
  return input.slice(0, token.start) + input.slice(token.end);
}

/** Accept a public-facing link format for saving or opening a reference. No network fetch runs here. */
export function referenceUrl(value: string): URL | null {
  try {
    const url = new URL(value.trim());
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password
      ? url
      : null;
  } catch {
    return null;
  }
}
