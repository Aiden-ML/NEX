'use client';

import { useEffect, useRef, type ComponentProps, type CSSProperties, type ReactNode } from 'react';
import { uiMotion } from '@/lib/ui-motion';
import { useUiText } from '@/lib/ui-text';
import { cn } from '@/lib/utils';
import { Sheet, SheetContent, SheetHeader, SheetTitle } from './sheet';

export type AppSheetProps = {
  opened: boolean;
  onClose: () => void;
  title?: ReactNode;
  children: ReactNode;
  size?: number | string;
  position?: 'right' | 'left';
  closeButtonProps?: { 'aria-label'?: string };
  onExitTransitionEnd?: () => void;
  trapFocus?: boolean;
  lockScroll?: boolean;
  withOverlay?: boolean;
  closeOnClickOutside?: boolean;
  closeOnEscape?: boolean;
  classNames?: { content?: string; body?: string };
  onKeyDown?: ComponentProps<typeof SheetContent>['onKeyDown'];
};

/** Shadcn sheet retains modal focus by default; temporary discussions stay nonmodal and independently resizable. */
export function AppSheet({
  opened,
  onClose,
  title,
  children,
  size,
  position = 'right',
  closeButtonProps,
  onExitTransitionEnd,
  trapFocus = true,
  lockScroll: _lockScroll,
  withOverlay = true,
  closeOnClickOutside = true,
  closeOnEscape = true,
  classNames,
  onKeyDown,
}: AppSheetProps) {
  const t = useUiText();
  const exit = useRef(onExitTransitionEnd);
  exit.current = onExitTransitionEnd;
  const wasOpen = useRef(opened);
  useEffect(() => {
    if (opened) {
      wasOpen.current = true;
      return;
    }
    if (!wasOpen.current) {
      return;
    }
    const timer = window.setTimeout(() => {
      wasOpen.current = false;
      exit.current?.();
    }, uiMotion.exit);
    return () => window.clearTimeout(timer);
  }, [opened]);
  return (
    <Sheet
      open={opened}
      onOpenChange={(isOpen) => {
        if (!isOpen) {
          onClose();
        }
      }}
      modal={trapFocus}
    >
      <SheetContent
        side={position}
        showOverlay={withOverlay}
        closeLabel={closeButtonProps?.['aria-label'] ?? t('关闭面板')}
        aria-describedby={undefined}
        className={cn('nex-sheet', classNames?.content)}
        style={
          {
            '--nex-sheet-width': typeof size === 'number' ? `${size}px` : (size ?? '540px'),
          } as CSSProperties
        }
        onKeyDown={onKeyDown}
        onEscapeKeyDown={(event) => {
          if (!closeOnEscape) {
            event.preventDefault();
          }
        }}
        onInteractOutside={(event) => {
          if (!closeOnClickOutside) {
            event.preventDefault();
          }
        }}
        onOpenAutoFocus={(event) => {
          if (!trapFocus) {
            event.preventDefault();
          }
        }}
      >
        <SheetHeader className="nex-sheet-header">
          <SheetTitle>{title}</SheetTitle>
        </SheetHeader>
        <div className={cn('nex-sheet-body', classNames?.body)}>{children}</div>
      </SheetContent>
    </Sheet>
  );
}
