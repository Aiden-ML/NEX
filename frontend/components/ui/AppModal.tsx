'use client';

import { useRef, type CSSProperties, type ReactNode } from 'react';
import { useUiText } from '@/lib/ui-text';
import { cn } from '@/lib/utils';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from './dialog';

/** Shadcn dialog with a fixed heading and independently scrolling body, including short viewports. */
export function AppModal({
  opened,
  onClose,
  title,
  children,
  size = 'md',
  centered: _centered,
  yOffset: _yOffset,
  className,
  classNames,
  closeButtonProps,
}: {
  opened: boolean;
  onClose: () => void;
  title?: ReactNode;
  children: ReactNode;
  size?: string | number;
  centered?: boolean;
  yOffset?: string | number;
  className?: string;
  classNames?: { body?: string; content?: string };
  closeButtonProps?: { 'aria-label'?: string };
}) {
  const t = useUiText();
  const opener = useRef<HTMLElement | null>(null);
  const width =
    typeof size === 'number'
      ? size
      : ({ xs: 360, sm: 440, md: 520, lg: 720, xl: 960 }[size] ?? size);
  return (
    <Dialog
      open={opened}
      onOpenChange={(isOpen) => {
        if (!isOpen) {
          onClose();
        }
      }}
    >
      <DialogContent
        aria-describedby={undefined}
        className={cn('nex-dialog', classNames?.content, className)}
        style={
          {
            '--nex-dialog-width': typeof width === 'number' ? `${width}px` : width,
          } as CSSProperties
        }
        onOpenAutoFocus={() => {
          opener.current = document.activeElement as HTMLElement;
        }}
        onCloseAutoFocus={(event) => {
          if (opener.current?.isConnected) {
            event.preventDefault();
            opener.current.focus();
          }
        }}
        closeLabel={closeButtonProps?.['aria-label'] ?? t('关闭弹窗')}
      >
        <DialogHeader className="nex-dialog-header">
          <DialogTitle>{title ?? t('详情')}</DialogTitle>
        </DialogHeader>
        <div className={cn('nex-dialog-body', classNames?.body)}>{children}</div>
      </DialogContent>
    </Dialog>
  );
}
