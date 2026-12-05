'use client';

import type { ComponentProps, ElementType, ReactNode } from 'react';
import { LoaderCircle } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button as ShadcnButton } from './button';

type Props = Omit<ComponentProps<'button'>, 'color'> & {
  variant?: 'default' | 'filled' | 'light' | 'subtle' | 'outline' | 'transparent';
  size?: string | number;
  color?: string;
  radius?: string | number;
  loading?: boolean;
  leftSection?: ReactNode;
  rightSection?: ReactNode;
  component?: ElementType;
  href?: string;
  mt?: string | number;
  mr?: string | number;
  hiddenFrom?: string;
  visibleFrom?: string;
};

/** Product button built on shadcn; retain existing event handlers while migrating feature forms. */
export function AppButton({
  children,
  variant,
  size,
  color,
  radius: _radius,
  loading,
  leftSection,
  rightSection,
  component: Component,
  href,
  className,
  disabled,
  mt,
  mr,
  style,
  hiddenFrom,
  visibleFrom,
  type = 'button',
  ...props
}: Props) {
  const mappedVariant =
    color === 'red'
      ? 'destructive'
      : variant === 'default' || variant === 'outline'
        ? 'outline'
        : variant === 'light'
          ? 'secondary'
          : ['subtle', 'transparent'].includes(variant ?? '')
            ? 'ghost'
            : 'default';
  const compact = typeof size === 'string' && size.includes('compact');
  const content = (
    <>
      {loading ? <LoaderCircle className="animate-spin" aria-hidden /> : leftSection}
      {children}
      {rightSection}
    </>
  );
  const styles = { marginTop: mt === 'lg' ? 24 : mt, marginRight: mr === 'sm' ? 8 : mr, ...style };
  const shared = {
    className: cn(
      'nex-button',
      compact && 'nex-button-compact',
      size === 'xs' && 'nex-button-small',
      hiddenFrom && 'nex-mobile-only',
      visibleFrom && 'nex-desktop-only',
      className
    ),
    variant: mappedVariant,
    style: styles,
    disabled: disabled || loading,
    'aria-busy': loading || undefined,
    ...props,
  } as const;
  return Component ? (
    <ShadcnButton {...shared} asChild>
      <Component href={href}>{content}</Component>
    </ShadcnButton>
  ) : (
    <ShadcnButton {...shared} type={type}>
      {content}
    </ShadcnButton>
  );
}

/** Square shadcn button for toolbars; the accessible name remains owned by the caller. */
export function AppActionIcon({ size, className, ...props }: Props) {
  const dimension =
    typeof size === 'number'
      ? size
      : ({ xs: 24, sm: 28, md: 32, lg: 36, xl: 40 }[size ?? 'md'] ?? 32);
  return (
    <AppButton
      {...props}
      className={cn('nex-icon-button', className)}
      style={{
        width: dimension,
        height: dimension,
        ...props.style,
      }}
    />
  );
}
