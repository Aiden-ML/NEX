'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';

const useIsomorphicLayoutEffect = typeof window !== 'undefined' ? useLayoutEffect : useEffect;

type SidebarSlotContextValue = {
  host: HTMLDivElement | null;
  activeTitle: string | null;
  hasSlot: boolean;
  setHost: (node: HTMLDivElement | null) => void;
  claim: (id: string, title: string) => () => void;
};

const SidebarSlotContext = createContext<SidebarSlotContextValue | null>(null);

/** Allows each feature page to project its own navigation/list into the single expandable left sidebar. */
export function SidebarSlotProvider({ children }: { children: ReactNode }) {
  const [host, setHost] = useState<HTMLDivElement | null>(null);
  const [claims, setClaims] = useState<{ id: string; title: string }[]>([]);

  const claim = useCallback((id: string, title: string) => {
    setClaims((current) => {
      const last = current.at(-1);
      if (last?.id === id && last.title === title) {
        return current;
      }
      return [...current.filter((item) => item.id !== id), { id, title }];
    });
    return () => {
      setClaims((current) => {
        if (!current.some((item) => item.id === id)) {
          return current;
        }
        return current.filter((item) => item.id !== id);
      });
    };
  }, []);

  const activeTitle = claims.at(-1)?.title ?? null;
  const hasSlot = claims.length > 0;

  const value = useMemo<SidebarSlotContextValue>(
    () => ({
      host,
      activeTitle,
      hasSlot,
      setHost,
      claim,
    }),
    [activeTitle, claim, hasSlot, host]
  );

  return <SidebarSlotContext.Provider value={value}>{children}</SidebarSlotContext.Provider>;
}

export function useSidebarSlot() {
  return useContext(SidebarSlotContext);
}

/** Render page-specific content inside PlatformShell's single contextual left sidebar. */
export function SidebarSlot({ title, children }: { title: string; children: ReactNode }) {
  const slot = useSidebarSlot();
  const claim = slot?.claim;
  const host = slot?.host ?? null;
  const slotId = useId();

  useIsomorphicLayoutEffect(() => {
    if (!claim) {
      return;
    }
    return claim(slotId, title);
  }, [claim, slotId, title]);

  if (!host) {
    return null;
  }

  return createPortal(children, host);
}
