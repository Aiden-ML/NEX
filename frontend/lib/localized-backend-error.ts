/**
 * Translate a known interface error with its backend request identifier intact.
 * Returns undefined for unknown text so callers leave user content unchanged.
 */
export function translateKnownBackendError(
  text: string,
  translations: Readonly<Record<string, string>>
): string | undefined {
  const match = /^([\s\S]+)（请求编号 ([^（）\r\n]+)）$/u.exec(text);
  if (!match || !Object.hasOwn(translations, match[1])) {
    return undefined;
  }
  return `${translations[match[1]]} (Request ID: ${match[2]})`;
}
