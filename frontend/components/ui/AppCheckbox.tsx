'use client';

import { createContext, useContext, useId, type ReactNode } from 'react';
import { Checkbox } from './checkbox';
import { Label } from './label';

const CheckboxGroup = createContext<{
  value: string[];
  onChange: (value: string[]) => void;
} | null>(null);

/** A labeled shadcn checkbox with optional grouped values for permission review. */
function Item({
  label,
  value = '',
  disabled,
}: {
  label: ReactNode;
  value?: string;
  disabled?: boolean;
}) {
  const id = useId();
  const group = useContext(CheckboxGroup);
  return (
    <div className="nex-checkbox-row">
      <Checkbox
        id={id}
        disabled={disabled}
        checked={group?.value.includes(value)}
        onCheckedChange={(checked) => {
          if (group) {
            group.onChange(
              checked ? [...group.value, value] : group.value.filter((item) => item !== value)
            );
          }
        }}
      />
      <Label htmlFor={id}>{label}</Label>
    </div>
  );
}
function Group({
  label,
  required,
  value,
  onChange,
  children,
}: {
  label: ReactNode;
  required?: boolean;
  value: string[];
  onChange: (value: string[]) => void;
  children: ReactNode;
}) {
  return (
    <fieldset className="nex-checkbox-group">
      <legend>
        {label}
        {required && (
          <span aria-hidden className="text-destructive">
            {' '}
            *
          </span>
        )}
      </legend>
      <CheckboxGroup.Provider value={{ value, onChange }}>{children}</CheckboxGroup.Provider>
    </fieldset>
  );
}
export const AppCheckbox = Object.assign(Item, { Group });
