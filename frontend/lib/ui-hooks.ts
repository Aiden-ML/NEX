'use client';

import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

/** Match CSS breakpoints without touching window during server rendering. */
function useMediaQuery(query: string) {
  const subscribe = useCallback(
    (notify: () => void) => {
      const media = window.matchMedia(query);
      media.addEventListener('change', notify);
      return () => media.removeEventListener('change', notify);
    },
    [query]
  );
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(query).matches,
    () => false
  );
}
export function useReducedMotion() {
  return useMediaQuery('(prefers-reduced-motion: reduce)');
}
export function useDisclosure(
  initial = false
): [boolean, { open: () => void; close: () => void; toggle: () => void }] {
  const [opened, setOpened] = useState(initial);
  const actions = useMemo(
    () => ({
      open: () => setOpened(true),
      close: () => setOpened(false),
      toggle: () => setOpened((value) => !value),
    }),
    []
  );
  return [opened, actions];
}
const resizeSubscribe = (notify: () => void) => {
  window.addEventListener('resize', notify);
  return () => window.removeEventListener('resize', notify);
};
export function useViewportSize() {
  const width = useSyncExternalStore(
    resizeSubscribe,
    () => window.innerWidth,
    () => 0
  );
  const height = useSyncExternalStore(
    resizeSubscribe,
    () => window.innerHeight,
    () => 0
  );
  return { width, height };
}

/** Read shared local preferences; only explicit setters write, never hydration or a failed read. */
export function useLocalStorage<T>({
  key,
  defaultValue,
  deserialize = (raw) => JSON.parse(raw ?? 'null'),
}: {
  key: string;
  defaultValue: T;
  deserialize?: (raw: string | null) => T;
}): [T, (next: T | ((current: T) => T)) => void] {
  const parse = useRef(deserialize);
  parse.current = deserialize;
  const fallback = useRef(defaultValue);
  const subscribe = useCallback(
    (notify: () => void) => {
      window.addEventListener('storage', notify);
      window.addEventListener(`nex-preference:${key}`, notify);
      return () => {
        window.removeEventListener('storage', notify);
        window.removeEventListener(`nex-preference:${key}`, notify);
      };
    },
    [key]
  );
  const read = useCallback(() => {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  }, [key]);
  const raw = useSyncExternalStore(subscribe, read, () => null);
  const decode = useCallback((value: string | null) => {
    try {
      return value === null ? fallback.current : parse.current(value);
    } catch {
      return fallback.current;
    }
  }, []);
  const value = useMemo(() => decode(raw), [decode, raw]);
  const set = useCallback(
    (next: T | ((current: T) => T)) => {
      const updated =
        typeof next === 'function' ? (next as (current: T) => T)(decode(read())) : next;
      localStorage.setItem(key, JSON.stringify(updated));
      window.dispatchEvent(new Event(`nex-preference:${key}`));
    },
    [decode, key, read]
  );
  return [value, set];
}

/** Keep the latest handler without tearing down pointer/keyboard subscriptions on every frame. */
export function useWindowEvent<K extends keyof WindowEventMap>(
  type: K,
  listener: (event: WindowEventMap[K]) => void,
  options?: AddEventListenerOptions
) {
  const handler = useRef(listener);
  handler.current = listener;
  const capture = options?.capture ?? false;
  useEffect(() => {
    const callback = (event: WindowEventMap[K]) => handler.current(event);
    window.addEventListener(type, callback, { capture });
    return () => window.removeEventListener(type, callback, { capture });
  }, [type, capture]);
}
export function useHotkeys(bindings: [string, () => void][]) {
  const current = useRef(bindings);
  current.current = bindings;
  useWindowEvent('keydown', (event) => {
    if (
      event.isComposing ||
      event.defaultPrevented ||
      (event.target instanceof HTMLElement &&
        event.target.closest('input,textarea,select,[contenteditable="true"]'))
    ) {
      return;
    }
    for (const [shortcut, action] of current.current) {
      const keys = shortcut.toLowerCase().split('+');
      const key = keys.at(-1);
      if (
        event.key.toLowerCase() === key &&
        (keys.includes('mod')
          ? event.ctrlKey || event.metaKey
          : !event.ctrlKey && !event.metaKey) &&
        event.shiftKey === keys.includes('shift') &&
        !event.altKey
      ) {
        event.preventDefault();
        action();
        break;
      }
    }
  });
}
