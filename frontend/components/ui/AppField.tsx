'use client';

import {
  useId,
  useLayoutEffect,
  type ComponentProps,
  type CSSProperties,
  type ReactNode,
  type Ref,
} from 'react';
import { cn } from '@/lib/utils';
import { Input } from './input';
import { Label } from './label';
import { Textarea as ShadcnTextarea } from './textarea';

type FieldProps = {
  label?: ReactNode;
  description?: ReactNode;
  error?: ReactNode;
  leftSection?: ReactNode;
  rightSection?: ReactNode;
  variant?: string;
  size?: string;
  w?: number | string | { base: string | number; sm?: number };
  maw?: number | string;
  flex?: number;
  mb?: number;
  my?: string;
  styles?: { input?: CSSProperties };
};

function Field({
  id,
  label,
  description,
  error,
  required,
  children,
  style,
}: FieldProps & {
  id: string;
  required?: boolean;
  children: ReactNode;
  style?: CSSProperties;
}) {
  return (
    <div className="nex-field" style={style}>
      {label && (
        <Label htmlFor={id} className="nex-field-label">
          {label}
          {required && (
            <span aria-hidden className="text-destructive">
              {' '}
              *
            </span>
          )}
        </Label>
      )}
      {description && (
        <div id={`${id}-description`} className="nex-field-description">
          {description}
        </div>
      )}
      {children}
      {error && (
        <div id={`${id}-error`} role="alert" className="nex-field-error">
          {error}
        </div>
      )}
    </div>
  );
}

/** Labeled shadcn input with stable error/description relationships and optional leading tools. */
export function AppInput({
  label,
  description,
  error,
  leftSection,
  rightSection,
  variant,
  size: _size,
  w,
  maw,
  flex,
  mb,
  my,
  styles,
  className,
  style,
  ref,
  id: suppliedId,
  ...props
}: Omit<ComponentProps<'input'>, 'size'> & FieldProps) {
  const generatedId = useId();
  const id = suppliedId ?? generatedId;
  const ariaDescription =
    [description && `${id}-description`, error && `${id}-error`, props['aria-describedby']]
      .filter(Boolean)
      .join(' ') || undefined;
  return (
    <Field
      {...{ id, label, description, error, required: props.required }}
      style={{
        width: typeof w === 'object' ? w.base : w,
        maxWidth: maw,
        flex,
        marginBottom: mb,
        marginBlock: my === 'lg' ? 24 : undefined,
        ...style,
      }}
    >
      <div className="nex-field-control" data-unstyled={variant === 'unstyled' || undefined}>
        {leftSection && <span className="nex-field-leading">{leftSection}</span>}
        <Input
          {...props}
          ref={ref}
          id={id}
          style={styles?.input}
          aria-invalid={!!error || undefined}
          aria-describedby={ariaDescription}
          className={cn(
            'nex-input',
            leftSection && 'nex-input-leading',
            rightSection && 'nex-input-trailing',
            className
          )}
        />
        {rightSection && <span className="nex-field-trailing">{rightSection}</span>}
      </div>
    </Field>
  );
}

/** Autosizing shadcn textarea: editing resizes in place, without animating each keystroke. */
export function AppTextarea({
  label,
  description,
  error,
  variant,
  size: _size,
  w,
  maw,
  flex,
  mb,
  my: _my,
  styles,
  leftSection: _leading,
  rightSection: _trailing,
  minRows,
  maxRows,
  autosize,
  resize,
  className,
  style,
  ref,
  id: suppliedId,
  ...props
}: ComponentProps<'textarea'> &
  FieldProps & {
    minRows?: number;
    maxRows?: number;
    autosize?: boolean;
    resize?: CSSProperties['resize'];
  }) {
  const generatedId = useId();
  const id = suppliedId ?? generatedId;
  useLayoutEffect(() => {
    if (!autosize) {
      return;
    }
    const field = document.getElementById(id) as HTMLTextAreaElement | null;
    if (!field) {
      return;
    }
    const { lineHeight, paddingTop, paddingBottom } = getComputedStyle(field);
    const rowHeight = parseFloat(lineHeight) || 24;
    const padding = parseFloat(paddingTop) + parseFloat(paddingBottom);
    field.style.height = 'auto';
    field.style.height = `${Math.min(Math.max(field.scrollHeight, (minRows ?? 2) * rowHeight + padding), (maxRows ?? 20) * rowHeight + padding)}px`;
  }, [id, props.value, autosize, minRows, maxRows]);
  return (
    <Field
      {...{ id, label, description, error, required: props.required }}
      style={{
        width: typeof w === 'object' ? w.base : w,
        maxWidth: maw,
        flex,
        marginBottom: mb,
        ...style,
      }}
    >
      <ShadcnTextarea
        {...props}
        ref={ref as Ref<HTMLTextAreaElement>}
        id={id}
        rows={minRows ?? props.rows}
        aria-invalid={!!error || undefined}
        aria-describedby={
          [description && `${id}-description`, error && `${id}-error`].filter(Boolean).join(' ') ||
          undefined
        }
        data-unstyled={variant === 'unstyled' || undefined}
        className={cn('nex-textarea', className)}
        style={{ resize: resize ?? (autosize ? 'none' : 'vertical'), ...styles?.input }}
      />
    </Field>
  );
}
