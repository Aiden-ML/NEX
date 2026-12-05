/** The app rail is permanent; only the adjacent conversation pane participates in resizing. */
export const NAVIGATION_RAIL_WIDTH = 64;
export const CONVERSATION_PANE = {
  id: 'conversation-sidebar',
  defaultWidth: 248,
  min: 216,
  max: 368,
  collapseAt: 152,
} as const;

type SidebarRouteGroup =
  | 'chat'
  | 'workspace'
  | 'channels'
  | 'settings'
  | 'data-center'
  | 'evaluations'
  | 'automations'
  | 'tasks'
  | 'calendar';

export type SidebarRoutePolicy = {
  group: SidebarRouteGroup;
  defaultOpen: boolean;
  remember: boolean;
};

/** Per-route sidebar expansion policy: chat remembers user state; workspace/channels/settings/centres always open; automations/tasks/calendar always start collapsed. */
export function getSidebarRoutePolicy(pathname: string | null | undefined): SidebarRoutePolicy {
  const path = pathname ?? '/';
  if (path === '/' || path.startsWith('/chat/')) {
    return { group: 'chat', defaultOpen: true, remember: true };
  }
  if (path.startsWith('/workspace')) {
    return { group: 'workspace', defaultOpen: true, remember: false };
  }
  if (path.startsWith('/channels')) {
    return { group: 'channels', defaultOpen: true, remember: false };
  }
  if (path.startsWith('/settings')) {
    return { group: 'settings', defaultOpen: true, remember: false };
  }
  if (path.startsWith('/data-center')) {
    return { group: 'data-center', defaultOpen: true, remember: false };
  }
  if (path.startsWith('/evaluations')) {
    return { group: 'evaluations', defaultOpen: true, remember: false };
  }
  if (path.startsWith('/automations')) {
    return { group: 'automations', defaultOpen: false, remember: false };
  }
  if (path.startsWith('/tasks')) {
    return { group: 'tasks', defaultOpen: false, remember: false };
  }
  if (path.startsWith('/calendar')) {
    return { group: 'calendar', defaultOpen: false, remember: false };
  }
  return { group: 'chat', defaultOpen: true, remember: true };
}

/** Return occupied desktop width. Only narrow phones (<640px) overlay conversations beside the rail. */
export function navigationOccupiedWidth(
  viewport: number,
  collapsed: boolean,
  width: number,
  isResizing: boolean
) {
  if (viewport < 640 || (collapsed && !isResizing)) {
    return NAVIGATION_RAIL_WIDTH;
  }
  return NAVIGATION_RAIL_WIDTH + Math.round(Math.min(CONVERSATION_PANE.max, Math.max(0, width)));
}
