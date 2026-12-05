'use client';

import type { ReactNode } from 'react';
import { Tooltip, TooltipContent, TooltipTrigger } from './tooltip';

/** Shadcn tooltip shares its initial delay with neighboring toolbar controls through TooltipProvider. */
export function AppTooltip({
  label,
  children,
  disabled,
  position = 'top',
}: {
  label: ReactNode;
  children: ReactNode;
  disabled?: boolean;
  position?: string;
}) {
  if (disabled) {
    return children;
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent side={position as 'top'} sideOffset={8}>
        {label}
      </TooltipContent>
    </Tooltip>
  );
}
