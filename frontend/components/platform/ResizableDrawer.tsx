'use client';

import { useId } from 'react';
import { AppSheet as Drawer, type AppSheetProps } from '@/components/ui/AppSheet';
import { useUiText } from '@/lib/ui-text';
import { usePaneLayout, usePaneWidth } from './PaneLayout';
import { ResizeHandle } from './ResizeHandle';

type ResizableDrawerProps = Omit<AppSheetProps, 'size' | 'position'> & {
  paneId: string;
  defaultWidth: number;
};

/** Shadcn sheet with a bounded, remembered left-edge divider and release-to-close on desktop. */
export function ResizableDrawer({
  paneId,
  defaultWidth,
  children,
  ...props
}: ResizableDrawerProps) {
  const t = useUiText();
  const id = useId();
  const { viewport } = usePaneLayout();
  const screen = viewport || 1280;
  const pane = usePaneWidth(paneId, defaultWidth, 360, Math.min(1280, screen - 64), 180);
  return (
    <Drawer
      {...props}
      position="right"
      size={screen <= 650 ? '100%' : pane.width}
      closeButtonProps={{ 'aria-label': t('关闭面板'), ...props.closeButtonProps }}
      onExitTransitionEnd={() => {
        pane.onCancel();
        props.onExitTransitionEnd?.();
      }}
    >
      {screen > 650 && (
        <ResizeHandle
          {...pane}
          edge="left"
          label={t('调整右侧面板宽度')}
          controls={id}
          collapseAt={260}
          onCollapse={props.onClose}
          snapWidth={defaultWidth}
        />
      )}
      <div id={id}>{children}</div>
    </Drawer>
  );
}
