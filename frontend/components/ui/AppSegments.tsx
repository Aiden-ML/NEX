'use client';

import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { useSelectionIndicator } from '../platform/useSelectionIndicator';
import { SelectionIndicator } from './SelectionIndicator';
import { Tabs, TabsList, TabsTrigger } from './tabs';

/** Shadcn segmented choices keep one moving selection surface and immediate content/keyboard updates. */
export function AppSegments({
  value,
  onChange,
  data,
  className,
  'aria-label': ariaLabel,
  activationMode = 'automatic',
}: {
  value: string;
  onChange: (value: string) => void;
  data: (string | { value: string; label: ReactNode; disabled?: boolean })[];
  className?: string;
  'aria-label'?: string;
  /** Use manual activation for choices that change permissions: restored focus must not select them. */
  activationMode?: 'automatic' | 'manual';
}) {
  const indicator = useSelectionIndicator(value);
  return (
    <Tabs
      value={value}
      onValueChange={onChange}
      activationMode={activationMode}
      className={cn('nex-segments', className)}
    >
      <TabsList ref={indicator.parentRef} aria-label={ariaLabel} className="nex-segments-list">
        <SelectionIndicator {...indicator} className="nex-segments-indicator" />
        {data.map((entry) => {
          const item = typeof entry === 'string' ? { value: entry, label: entry } : entry;
          return (
            <TabsTrigger
              key={item.value}
              ref={indicator.controlRef(item.value)}
              value={item.value}
              disabled={item.disabled}
            >
              {item.label}
            </TabsTrigger>
          );
        })}
      </TabsList>
    </Tabs>
  );
}
