'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { usePathname } from 'next/navigation';
import {
  CONVERSATION_PANE,
  getSidebarRoutePolicy,
  navigationOccupiedWidth,
} from '@/lib/navigation-layout';
import { useLocalStorage, useViewportSize } from '@/lib/ui-hooks';

type Widths = Record<string, number>;
type PaneLayout = {
  widths: Widths;
  resizing: string[];
  viewport: number;
  navigationWidth: number;
  collapsed: boolean;
  setCollapsed: (collapsed: boolean) => void;
  preview: (id: string, width: number) => void;
  commit: (id: string, width: number) => void;
  cancel: (id: string) => void;
};
const PaneLayoutContext = createContext<PaneLayout | null>(null);

/** Share live pane sizes and per-route sidebar expansion policies. */
export function PaneLayoutProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const policy = getSidebarRoutePolicy(pathname);
  const [saved, setSaved] = useLocalStorage<Widths>({
    key: 'nex-platform.layout.v1',
    defaultValue: {},
    deserialize: (value) => {
      try {
        const parsed: unknown = JSON.parse(value ?? '{}');
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          return {};
        }
        return Object.fromEntries(
          Object.entries(parsed).filter(
            ([, width]) => typeof width === 'number' && Number.isFinite(width)
          )
        );
      } catch {
        return {};
      }
    },
  });
  const [chatCollapsed, setChatCollapsed] = useLocalStorage<boolean>({
    key: 'nex-platform.chat-sidebar-collapsed.v1',
    defaultValue: false,
    deserialize: (value) => value === 'true',
  });
  const [draft, setDraft] = useState<Widths>({});
  const [collapsed, setCollapsedState] = useState<boolean>(() => !policy.defaultOpen);
  const previousGroup = useRef(policy.group);
  const hydratedChat = useRef(false);

  // Sync persisted chat collapsed state once after client storage loads on initial chat route.
  useEffect(() => {
    if (!hydratedChat.current) {
      hydratedChat.current = true;
      if (policy.remember) {
        setCollapsedState(chatCollapsed);
      }
    }
  }, [chatCollapsed, policy.remember]);

  // Apply route expansion policy whenever navigating across route groups.
  useEffect(() => {
    if (previousGroup.current === policy.group) {
      return;
    }
    previousGroup.current = policy.group;
    setCollapsedState(policy.remember ? chatCollapsed : !policy.defaultOpen);
  }, [chatCollapsed, policy.defaultOpen, policy.group, policy.remember]);

  const setCollapsed = useCallback(
    (next: boolean) => {
      setCollapsedState(next);
      if (policy.remember) {
        setChatCollapsed(next);
      }
    },
    [policy.remember, setChatCollapsed]
  );

  const { width: viewport } = useViewportSize();
  const widths = { ...saved, ...draft };
  const screen = viewport || 1280;
  const isNavigationResizing = CONVERSATION_PANE.id in draft;
  const conversationWidth = widths[CONVERSATION_PANE.id] ?? CONVERSATION_PANE.defaultWidth;
  const navigationWidth = navigationOccupiedWidth(
    screen,
    collapsed,
    isNavigationResizing ? conversationWidth : Math.max(CONVERSATION_PANE.min, conversationWidth),
    isNavigationResizing
  );
  const clearDraft = (id: string) =>
    setDraft((current) => {
      const next = { ...current };
      delete next[id];
      return next;
    });
  return (
    <PaneLayoutContext.Provider
      value={{
        widths,
        resizing: Object.keys(draft),
        viewport,
        navigationWidth,
        collapsed,
        setCollapsed,
        preview: (id, width) => setDraft((current) => ({ ...current, [id]: width })),
        cancel: clearDraft,
        commit: (id, width) => {
          setSaved((current) => ({ ...current, [id]: width }));
          clearDraft(id);
        },
      }}
    >
      {children}
    </PaneLayoutContext.Provider>
  );
}

/** Read the shared viewport and occupied navigation width, including its collapsed state. */
export function usePaneLayout() {
  const layout = useContext(PaneLayoutContext);
  if (!layout) {
    throw new Error('PaneLayoutProvider is required');
  }
  return layout;
}

/** Clamp persisted preferences to the available space without overwriting a larger-screen preference. */
export function usePaneWidth(
  id: string,
  defaultWidth: number,
  minWidth: number,
  maxWidth: number,
  previewMin = minWidth
) {
  const layout = usePaneLayout();
  const max = Math.max(0, maxWidth);
  const min = Math.min(minWidth, max);
  const clamp = (width: number) => Math.round(Math.min(max, Math.max(min, width)));
  const isResizing = layout.resizing.includes(id);
  return {
    width: isResizing
      ? Math.round(Math.min(max, Math.max(previewMin, layout.widths[id] ?? defaultWidth)))
      : clamp(layout.widths[id] ?? defaultWidth),
    isResizing,
    min,
    max,
    onChange: (width: number) =>
      layout.preview(id, Math.round(Math.min(max, Math.max(previewMin, width)))),
    onCommit: (width: number) => layout.commit(id, clamp(width)),
    onReset: () => layout.commit(id, defaultWidth),
    onCancel: () => layout.cancel(id),
  };
}
