'use client';

import {
  createElement,
  type CSSProperties,
  type ElementType,
  type HTMLAttributes,
  type ReactNode,
  type Ref,
} from 'react';
import { cn } from '@/lib/utils';
import styles from './AppLayout.module.css';

type Dimension = string | number;
type Responsive =
  | Dimension
  | {
      base?: Dimension;
      xs?: Dimension;
      sm?: Dimension;
      md?: Dimension;
      lg?: Dimension;
      xl?: Dimension;
    };
type Space =
  | 'p'
  | 'px'
  | 'py'
  | 'pt'
  | 'pb'
  | 'pl'
  | 'pr'
  | 'm'
  | 'mx'
  | 'my'
  | 'mt'
  | 'mb'
  | 'ml'
  | 'mr';
type LayoutProps = HTMLAttributes<HTMLDivElement> &
  Partial<Record<Space, Responsive>> & {
    component?: ElementType;
    ref?: Ref<HTMLDivElement>;
    children?: ReactNode;
    w?: Responsive;
    h?: Responsive;
    miw?: Dimension;
    maw?: Dimension;
    mih?: Dimension;
    mah?: Dimension;
    flex?: CSSProperties['flex'];
    bg?: string;
    c?: string;
    fz?: Dimension;
    fw?: CSSProperties['fontWeight'];
    lh?: CSSProperties['lineHeight'];
    ta?: CSSProperties['textAlign'];
    gap?: Responsive;
    align?: CSSProperties['alignItems'];
    justify?: CSSProperties['justifyContent'];
    wrap?: CSSProperties['flexWrap'];
    size?: string;
    truncate?: boolean;
    lineClamp?: number;
    inherit?: boolean;
    hiddenFrom?: string;
    visibleFrom?: string;
    href?: string;
    type?: 'button' | 'submit' | 'reset';
    disabled?: boolean;
  };
const spacing: Record<string, number> = { xs: 8, sm: 12, md: 16, lg: 24, xl: 32 };
const fontSizes: Record<string, number> = { xs: 12, sm: 13, md: 14, lg: 16, xl: 20 };
const spaces = [
  'p',
  'px',
  'py',
  'pt',
  'pb',
  'pl',
  'pr',
  'm',
  'mx',
  'my',
  'mt',
  'mb',
  'ml',
  'mr',
] as const;
const length = (value: Dimension) =>
  typeof value === 'number' ? `${value}px` : spacing[value] ? `${spacing[value]}px` : value;

/** Product layout primitives render semantic HTML; responsive sizes follow the shared CSS breakpoints. */
export function Box({
  component = 'div',
  children,
  className,
  style,
  w,
  h,
  miw,
  maw,
  mih,
  mah,
  flex,
  bg,
  c,
  fz,
  fw,
  lh,
  ta,
  gap,
  align,
  justify,
  wrap,
  size,
  truncate,
  lineClamp,
  inherit,
  hiddenFrom,
  visibleFrom,
  ...props
}: LayoutProps) {
  const css: Record<string, string | number | undefined> = {};
  const responsive = (property: string, value: Responsive | undefined) => {
    if (value === undefined) {
      return;
    }
    if (typeof value !== 'object') {
      css[`--layout-${property}`] = length(value);
      return;
    }
    for (const [breakpoint, entry] of Object.entries(value)) {
      css[`--layout-${property}${breakpoint === 'base' ? '' : `-${breakpoint}`}`] = length(entry);
    }
  };
  for (const key of spaces) {
    responsive(key, props[key]);
    delete props[key];
  }
  responsive('w', w);
  responsive('h', h);
  responsive('gap', gap);
  const foreground =
    c === 'dimmed'
      ? 'var(--nex-muted)'
      : c === 'indigo'
        ? 'var(--nex-accent)'
        : c === 'red'
          ? 'var(--destructive)'
          : c;
  return createElement(
    component,
    {
      ...props,
      className: cn(
        styles.root,
        hiddenFrom && styles.hiddenResponsive,
        visibleFrom && styles.visibleResponsive,
        className
      ),
      'data-hidden-from': hiddenFrom,
      'data-visible-from': visibleFrom,
      style: {
        ...css,
        minWidth: miw,
        maxWidth: maw,
        minHeight: mih,
        maxHeight: mah,
        flex,
        background: bg,
        color: foreground,
        fontSize: fz ?? (size ? fontSizes[size] : undefined),
        fontWeight: fw,
        lineHeight: lh,
        textAlign: ta,
        alignItems: align,
        justifyContent: justify,
        flexWrap: wrap,
        ...(inherit ? { font: 'inherit' } : {}),
        ...(truncate
          ? { minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }
          : {}),
        ...(lineClamp
          ? {
              display: '-webkit-box',
              WebkitLineClamp: lineClamp,
              WebkitBoxOrient: 'vertical',
              overflow: 'hidden',
            }
          : {}),
        ...style,
      } as CSSProperties,
    },
    children
  );
}

export function Group({
  className,
  gap = 'md',
  align = 'center',
  wrap = 'wrap',
  ...props
}: LayoutProps) {
  return (
    <Box {...props} gap={gap} align={align} wrap={wrap} className={cn(styles.group, className)} />
  );
}
export function Stack({ className, gap = 'md', ...props }: LayoutProps) {
  return <Box {...props} gap={gap} className={cn(styles.stack, className)} />;
}
export function Text({ component = 'p', className, ...props }: LayoutProps) {
  return <Box {...props} component={component} className={cn(styles.text, className)} />;
}
export function Center({ className, ...props }: LayoutProps) {
  return <Box {...props} className={cn(styles.center, className)} />;
}
export function SimpleGrid({
  cols = 1,
  spacing: gap = 'md',
  className,
  style,
  ...props
}: LayoutProps & { cols?: Responsive; spacing?: Responsive }) {
  const columns =
    typeof cols === 'object'
      ? Object.fromEntries(
          Object.entries(cols).map(([key, value]) => [
            `--cols${key === 'base' ? '' : `-${key}`}`,
            value,
          ])
        )
      : { '--cols': cols };
  return (
    <Box
      {...props}
      gap={gap}
      className={cn(styles.grid, className)}
      style={{ ...columns, ...style } as CSSProperties}
    />
  );
}
export function UnstyledButton({
  className,
  component = 'button',
  ...props
}: Omit<LayoutProps, 'onClick'> & {
  type?: 'button' | 'submit' | 'reset';
  disabled?: boolean;
  onClick?: React.MouseEventHandler<HTMLButtonElement>;
}) {
  return (
    <Box
      {...(props as LayoutProps)}
      component={component}
      className={cn(styles.unstyled, className)}
      {...(component === 'button' ? { type: props.type ?? 'button' } : {})}
    />
  );
}
