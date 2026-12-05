'use client';

import {
  useEffect,
  useRef,
  useState,
  Children,
  Fragment,
  type ComponentProps,
  type ReactNode,
  type RefObject,
} from 'react';
import { LoaderCircle } from 'lucide-react';
import { createPortal } from 'react-dom';
import { useUiText } from '@/lib/ui-text';
import { cn } from '@/lib/utils';
import { Alert as AlertRoot, AlertDescription, AlertTitle } from './alert';
import { Box } from './AppLayout';
import { Avatar as AvatarRoot, AvatarFallback, AvatarImage } from './avatar';
import { Breadcrumb, BreadcrumbItem, BreadcrumbList, BreadcrumbSeparator } from './breadcrumb';
import { Card as ShadcnCard } from './card';
import { Collapsible, CollapsibleContent } from './collapsible';
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from './empty';
import { ScrollArea as ScrollAreaRoot } from './scroll-area';
import { Separator } from './separator';

type SurfaceProps = ComponentProps<typeof Box> & {
  withBorder?: boolean;
  radius?: string | number;
  padding?: string | number;
};

/** Shadcn card surfaces share the platform's padding, neutral outline and concentric radii. */
export function Paper({
  withBorder,
  radius = 12,
  padding,
  className,
  style,
  ...props
}: SurfaceProps) {
  return (
    <Box
      {...props}
      component={props.component ?? ShadcnCard}
      p={props.p ?? padding}
      className={cn('nex-surface-card', className)}
      style={{
        border: withBorder ? '1px solid var(--nex-border)' : undefined,
        borderRadius: typeof radius === 'number' ? radius : radius === 'md' ? 12 : undefined,
        ...style,
      }}
    />
  );
}
function CardRoot(props: SurfaceProps) {
  return <Paper {...props} />;
}
function CardSection({
  withBorder,
  inheritPadding,
  ...props
}: ComponentProps<typeof Box> & { withBorder?: boolean; inheritPadding?: boolean }) {
  return (
    <Box
      {...props}
      style={{
        borderTop: withBorder ? '1px solid var(--nex-border)' : undefined,
        paddingInline: inheritPadding ? 18 : undefined,
        ...props.style,
      }}
    />
  );
}
export const Card = Object.assign(CardRoot, { Section: CardSection });

export function Avatar({
  src,
  children,
  size = 32,
  radius,
  ...props
}: Omit<ComponentProps<typeof AvatarRoot>, 'size'> & {
  src?: string;
  size?: number;
  radius?: string;
  color?: string;
}) {
  const { color: _color, ...rest } = props;
  return (
    <AvatarRoot
      {...rest}
      className={cn('nex-avatar', props.className)}
      style={{
        width: size,
        height: size,
        borderRadius: radius === 'md' ? 10 : undefined,
        ...props.style,
      }}
    >
      {src && <AvatarImage src={src} alt="" />}
      <AvatarFallback>{children}</AvatarFallback>
    </AvatarRoot>
  );
}
export function ThemeIcon({
  children,
  size = 34,
  radius = 10,
  variant,
  color: _color,
  ...props
}: Omit<ComponentProps<typeof Box>, 'size'> & {
  size?: number;
  radius?: number;
  variant?: string;
  color?: string;
}) {
  return (
    <Box
      {...props}
      className={cn('nex-theme-icon', props.className)}
      style={{
        width: size,
        height: size,
        borderRadius: radius,
        background: variant === 'white' ? 'var(--nex-surface)' : 'var(--nex-subtle)',
        ...props.style,
      }}
    >
      {children}
    </Box>
  );
}
export function Alert({
  title,
  children,
  icon,
  color,
  variant: _variant,
  ...props
}: Omit<ComponentProps<typeof Box>, 'title' | 'color'> & {
  title?: ReactNode;
  icon?: ReactNode;
  color?: string;
  variant?: string;
}) {
  return (
    <Box
      {...props}
      component={AlertRoot}
      className={cn('nex-alert', props.className)}
      style={{ color: color === 'red' ? 'var(--destructive)' : undefined, ...props.style }}
    >
      {icon}
      {title && <AlertTitle>{title}</AlertTitle>}
      <AlertDescription>{children}</AlertDescription>
    </Box>
  );
}
export function EmptyState({
  title,
  description,
  icon,
  className,
}: {
  title: string;
  description: string;
  icon: ReactNode;
  className?: string;
  size?: string;
}) {
  return (
    <Empty className={className}>
      <EmptyHeader>
        <EmptyMedia>{icon}</EmptyMedia>
        <EmptyTitle>{title}</EmptyTitle>
        <EmptyDescription>{description}</EmptyDescription>
      </EmptyHeader>
    </Empty>
  );
}
export function Divider({
  label,
  labelPosition: _position,
  ...props
}: ComponentProps<typeof Box> & { label?: ReactNode; labelPosition?: string }) {
  return (
    <Box {...props} className={cn('nex-divider', props.className)}>
      {label ? (
        <>
          <span>{label}</span>
          <Separator />
        </>
      ) : (
        <Separator />
      )}
    </Box>
  );
}
export function Portal({ children, target }: { children: ReactNode; target?: string }) {
  const [container, setContainer] = useState<Element | null>(null);
  useEffect(() => {
    setContainer(target ? document.querySelector(target) : document.body);
  }, [target]);
  return container ? createPortal(children, container) : null;
}
export function Loader({ size = 24, color: _color }: { size?: number | string; color?: string }) {
  const t = useUiText();
  return (
    <LoaderCircle
      size={typeof size === 'number' ? size : 24}
      className="animate-spin"
      aria-label={t('正在加载')}
    />
  );
}
export function Kbd({ children, size: _size }: { children: ReactNode; size?: string }) {
  return <kbd className="nex-kbd">{children}</kbd>;
}
export function Image({
  h,
  radius: _radius,
  fit,
  ...props
}: ComponentProps<'img'> & { h?: number; radius?: string; fit?: 'cover' | 'contain' }) {
  return (
    <img
      {...props}
      alt={props.alt ?? ''}
      style={{ height: h, width: '100%', objectFit: fit, ...props.style }}
    />
  );
}

/** Native file chooser resets after each selection, allowing users to pick the same file again. */
export function FileButton({
  accept,
  multiple,
  onChange,
  children,
  resetRef,
}: {
  accept?: string;
  resetRef?: RefObject<(() => void) | null>;
  children: (props: { onClick: () => void }) => ReactNode;
} & (
  | { multiple: true; onChange: (files: File[]) => void }
  | { multiple?: false; onChange: (file: File | null) => void }
)) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (resetRef) {
      resetRef.current = () => {
        if (input.current) {
          input.current.value = '';
        }
      };
    }
    return () => {
      if (resetRef) {
        resetRef.current = null;
      }
    };
  }, [resetRef]);
  return (
    <>
      <input
        ref={input}
        type="file"
        accept={accept}
        multiple={multiple}
        hidden
        onChange={(event) => {
          const files = Array.from(event.currentTarget.files ?? []);
          if (multiple) {
            (onChange as (files: File[]) => void)(files);
          } else {
            (onChange as (file: File | null) => void)(files[0] ?? null);
          }
          event.currentTarget.value = '';
        }}
      />
      {children({ onClick: () => input.current?.click() })}
    </>
  );
}

/** Radix controls mount/unmount timing; grid rows provide interruptible expansion without measured heights. */
export function Collapse({
  expanded,
  children,
  transitionDuration: _duration,
  transitionTimingFunction: _easing,
  ...props
}: ComponentProps<'div'> & {
  expanded: boolean;
  transitionDuration?: number;
  transitionTimingFunction?: string;
}) {
  return (
    <Collapsible open={expanded}>
      <CollapsibleContent
        {...props}
        forceMount
        className={cn('nex-collapse', props.className)}
        inert={!expanded}
      >
        <div className="nex-collapse-inner">{children}</div>
      </CollapsibleContent>
    </Collapsible>
  );
}
function ScrollRoot({
  children,
  scrollbarSize: _size,
  offsetScrollbars: _offset,
  scrollbars: _axis,
  ...props
}: ComponentProps<typeof Box> & {
  scrollbarSize?: number;
  offsetScrollbars?: boolean;
  scrollbars?: string;
}) {
  return (
    <Box {...props} component={ScrollAreaRoot} className={cn('nex-scroll-area', props.className)}>
      {children}
    </Box>
  );
}
export const ScrollArea = Object.assign(ScrollRoot, { Autosize: ScrollRoot });
export function Breadcrumbs({
  children,
  separator,
}: {
  children: ReactNode;
  separator?: ReactNode;
}) {
  return (
    <Breadcrumb>
      <BreadcrumbList>
        {Children.toArray(children).map((child, index) => (
          <Fragment key={index}>
            {index > 0 && <BreadcrumbSeparator>{separator}</BreadcrumbSeparator>}
            <BreadcrumbItem>{child}</BreadcrumbItem>
          </Fragment>
        ))}
      </BreadcrumbList>
    </Breadcrumb>
  );
}
