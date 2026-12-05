import type { ComponentProps, CSSProperties, ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { Badge } from './badge';

/** Compact semantic labels share the shadcn palette across cards and account state. */
export function AppBadge({
  variant = 'light',
  color = 'gray',
  size,
  fw,
  radius,
  leftSection,
  rightSection,
  ml,
  className,
  style,
  children,
  ...props
}: Omit<ComponentProps<'span'>, 'color'> & {
  variant?: string;
  color?: string;
  size?: string;
  fw?: number;
  radius?: number | string;
  leftSection?: ReactNode;
  rightSection?: ReactNode;
  ml?: string;
}) {
  return (
    <Badge
      {...props}
      variant={variant === 'outline' ? 'outline' : 'secondary'}
      className={cn('nex-badge', className)}
      data-color={color}
      style={
        {
          fontSize: size === 'xs' ? 10 : 11,
          fontWeight: fw ?? 500,
          borderRadius: radius,
          marginLeft: ml,
          ...style,
        } as CSSProperties
      }
    >
      {leftSection}
      {children}
      {rightSection}
    </Badge>
  );
}
