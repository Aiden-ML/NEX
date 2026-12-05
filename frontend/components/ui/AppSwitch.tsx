'use client';

import { useId, type ReactNode } from 'react';
import { Label } from './label';
import { Switch } from './switch';

/** Shadcn switch exposes boolean changes directly; labels and descriptions remain clickable/readable. */
export function AppSwitch({
  label,
  description,
  'aria-label': ariaLabel,
  ...props
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
  label?: ReactNode;
  description?: ReactNode;
  'aria-label'?: string;
}) {
  const id = useId();
  return (
    <div className="nex-switch-row">
      <Switch
        {...props}
        id={id}
        aria-label={ariaLabel}
        aria-describedby={description ? `${id}-description` : undefined}
      />
      {(label || description) && (
        <div>
          <Label htmlFor={id}>{label}</Label>
          {description && (
            <div id={`${id}-description`} className="nex-field-description">
              {description}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
