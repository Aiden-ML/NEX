import type { CSSProperties } from 'react';

/** One timing table for shadcn surfaces and live-canvas navigation; values are milliseconds. */
export const uiMotion = {
  press: 75,
  hover: 90,
  control: 150,
  view: 190,
  panel: 240,
  exit: 130,
  ease: 'cubic-bezier(0.22, 1, 0.36, 1)',
  panelEase: 'cubic-bezier(0.32, 0.72, 0, 1)',
  exitEase: 'cubic-bezier(0.4, 0, 1, 1)',
} as const;

export const uiMotionStyle = Object.fromEntries(
  Object.entries(uiMotion).map(([key, value]) => [
    `--motion-${key}`,
    typeof value === 'number' ? `${value}ms` : value,
  ])
) as CSSProperties;
