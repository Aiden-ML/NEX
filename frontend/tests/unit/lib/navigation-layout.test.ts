import { getSidebarRoutePolicy, navigationOccupiedWidth } from '@/lib/navigation-layout';

describe('Permanent navigation rail', () => {
  it('keeps app destinations visible when desktop conversations close', () => {
    expect(navigationOccupiedWidth(1280, false, 248, false)).toBe(312);
    expect(navigationOccupiedWidth(1280, true, 248, false)).toBe(64);
  });

  it('overlays mobile conversations instead of squeezing page content', () => {
    expect(navigationOccupiedWidth(390, false, 248, false)).toBe(64);
    expect(navigationOccupiedWidth(390, false, 120, true)).toBe(64);
  });

  it('follows the live edge below the collapse threshold without hiding the rail', () => {
    expect(navigationOccupiedWidth(1280, false, 120, true)).toBe(184);
    expect(navigationOccupiedWidth(1280, true, 120, true)).toBe(184);
    expect(navigationOccupiedWidth(1280, false, -10, true)).toBe(64);
    expect(navigationOccupiedWidth(1280, false, 1000, true)).toBe(432);
  });

  it('enforces per-route sidebar expansion and persistence policies', () => {
    expect(getSidebarRoutePolicy('/')).toEqual({
      group: 'chat',
      defaultOpen: true,
      remember: true,
    });
    expect(getSidebarRoutePolicy('/chat/c-1')).toEqual({
      group: 'chat',
      defaultOpen: true,
      remember: true,
    });
    expect(getSidebarRoutePolicy('/workspace/knowledge')).toEqual({
      group: 'workspace',
      defaultOpen: true,
      remember: false,
    });
    expect(getSidebarRoutePolicy('/channels')).toEqual({
      group: 'channels',
      defaultOpen: true,
      remember: false,
    });
    expect(getSidebarRoutePolicy('/settings/general')).toEqual({
      group: 'settings',
      defaultOpen: true,
      remember: false,
    });
    expect(getSidebarRoutePolicy('/automations')).toEqual({
      group: 'automations',
      defaultOpen: false,
      remember: false,
    });
    expect(getSidebarRoutePolicy('/tasks')).toEqual({
      group: 'tasks',
      defaultOpen: false,
      remember: false,
    });
    expect(getSidebarRoutePolicy('/calendar')).toEqual({
      group: 'calendar',
      defaultOpen: false,
      remember: false,
    });
  });
});
