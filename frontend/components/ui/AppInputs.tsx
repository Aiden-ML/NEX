'use client';

import { useState, type ComponentProps } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import { AppActionIcon } from './AppButton';
import { AppInput } from './AppField';
import { AppSelect } from './AppSelect';

/** Native number semantics keep bounds, decimal steps and an empty optional value visible to callers. */
export function NumberInput({
  onChange,
  allowDecimal = true,
  thousandSeparator: _separator,
  decimalScale: _scale,
  ...props
}: Omit<ComponentProps<typeof AppInput>, 'onChange' | 'type'> & {
  onChange: (value: number | string) => void;
  allowDecimal?: boolean;
  thousandSeparator?: boolean;
  decimalScale?: number;
}) {
  return (
    <AppInput
      {...props}
      type="number"
      step={props.step ?? (allowDecimal ? 'any' : 1)}
      onChange={(event) =>
        onChange(event.currentTarget.value === '' ? '' : Number(event.currentTarget.value))
      }
    />
  );
}
export function PasswordInput({
  visibilityToggleButtonProps,
  ...props
}: ComponentProps<typeof AppInput> & { visibilityToggleButtonProps?: { 'aria-label': string } }) {
  const [visible, setVisible] = useState(false);
  return (
    <AppInput
      {...props}
      type={visible ? 'text' : 'password'}
      rightSection={
        <AppActionIcon
          variant="subtle"
          size={28}
          aria-label={visibilityToggleButtonProps?.['aria-label'] ?? '显示或隐藏密钥'}
          aria-pressed={visible}
          onClick={() => setVisible((value) => !value)}
        >
          {visible ? <EyeOff size={16} /> : <Eye size={16} />}
        </AppActionIcon>
      }
    />
  );
}
export const NativeSelect = AppSelect;
