'use client';

import { useEffect, useId, useRef, useState } from 'react';
import { Portal } from '@/components/ui/AppSurface';
import { useWindowEvent } from '@/lib/ui-hooks';
import { useUiText } from '@/lib/ui-text';
import classes from './resizable.module.css';

type ResizeHandleProps = {
  label: string;
  controls?: string;
  edge: 'left' | 'right';
  width: number;
  min: number;
  max: number;
  onChange: (width: number) => void;
  onCommit: (width: number) => void;
  onReset: () => void;
  onCancel?: () => void;
  onCollapse?: () => void;
  collapseAt?: number;
  collapseLabel?: string;
  snapWidth?: number;
};

/** Accessible vertical divider. Arrow keys move its edge; Shift accelerates; Home/End bound it; Enter resets. */
export function ResizeHandle({
  label,
  controls,
  edge,
  width,
  min,
  max,
  onChange,
  onCommit,
  onReset,
  onCancel,
  onCollapse,
  collapseAt,
  collapseLabel = '松开关闭面板',
  snapWidth,
}: ResizeHandleProps) {
  const t = useUiText();
  const hintId = useId();
  const frame = useRef<number | null>(null);
  const drag = useRef<{ pointerId: number; x: number; width: number; latest: number } | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [feedback, setFeedback] = useState<{
    x: number;
    y: number;
    value: number;
    ready: boolean;
    snapped: boolean;
  } | null>(null);
  const direction = edge === 'right' ? 1 : -1;
  const clamp = (value: number) => Math.min(max, Math.max(min, value));
  const finish = (cancelled = false) => {
    const current = drag.current;
    if (!current) {
      return;
    }
    drag.current = null;
    if (frame.current !== null) {
      cancelAnimationFrame(frame.current);
      frame.current = null;
    }
    if (cancelled && onCancel) {
      onCancel();
    } else if (
      !cancelled &&
      onCollapse &&
      collapseAt !== undefined &&
      current.latest <= collapseAt
    ) {
      onCollapse();
    } else {
      onCommit(clamp(cancelled ? current.width : current.latest));
    }
    setIsDragging(false);
    setFeedback(null);
  };
  useWindowEvent('blur', () => finish());
  useWindowEvent(
    'keydown',
    (event) => {
      if (event.key === 'Escape' && drag.current) {
        event.preventDefault();
        event.stopPropagation();
        finish(true);
      }
    },
    { capture: true }
  );

  useEffect(() => {
    if (!isDragging) {
      return;
    }
    const previousCursor = document.body.style.cursor;
    const previousSelection = document.body.style.userSelect;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    // Prevent embedded content (including the taskboard iframe) from stealing the drag.
    document.body.setAttribute('data-pane-resizing', 'true');
    return () => {
      if (frame.current !== null) {
        cancelAnimationFrame(frame.current);
        frame.current = null;
      }
      document.body.style.cursor = previousCursor;
      document.body.style.userSelect = previousSelection;
      document.body.removeAttribute('data-pane-resizing');
    };
  }, [isDragging]);

  return (
    <>
      <div
        className={classes.handle}
        data-edge={edge}
        data-dragging={isDragging || undefined}
        data-collapse-ready={feedback?.ready || undefined}
        role="separator"
        tabIndex={0}
        aria-label={t(label)}
        aria-controls={controls}
        aria-orientation="vertical"
        aria-valuenow={width}
        aria-valuemin={onCollapse ? 0 : min}
        aria-valuemax={max}
        aria-valuetext={`${width} 像素`}
        aria-describedby={hintId}
        title={t('拖动调整宽度；双击复位')}
        onPointerDown={(event) => {
          if (!event.isPrimary || event.button !== 0) {
            return;
          }
          event.preventDefault();
          event.currentTarget.setPointerCapture(event.pointerId);
          drag.current = { pointerId: event.pointerId, x: event.clientX, width, latest: width };
          onChange(width);
          setIsDragging(true);
        }}
        onPointerMove={(event) => {
          const current = drag.current;
          if (current?.pointerId !== event.pointerId) {
            return;
          }
          const raw = Math.min(
            max,
            Math.max(0, current.width + (event.clientX - current.x) * direction)
          );
          const snapped = snapWidth !== undefined && Math.abs(raw - snapWidth) <= 10;
          current.latest = snapped ? snapWidth : raw;
          const nextFeedback = {
            x: event.clientX,
            y: event.clientY,
            value: Math.round(current.latest),
            ready: collapseAt !== undefined && current.latest <= collapseAt,
            snapped,
          };
          // Coalesce high-frequency pointer input into one shared layout update per rendered frame.
          if (frame.current !== null) {
            cancelAnimationFrame(frame.current);
          }
          frame.current = requestAnimationFrame(() => {
            frame.current = null;
            if (!drag.current) {
              return;
            }
            onChange(drag.current.latest);
            setFeedback(nextFeedback);
          });
        }}
        onPointerUp={() => finish()}
        onPointerCancel={() => finish(true)}
        onLostPointerCapture={() => finish()}
        onBlur={() => finish()}
        onDoubleClick={onReset}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && drag.current) {
            event.preventDefault();
            finish(true);
            return;
          }
          const step = event.shiftKey ? 40 : 10;
          const values: Record<string, number> = {
            ArrowLeft: width - step * direction,
            ArrowRight: width + step * direction,
            Home: min,
            End: max,
          };
          if (event.key === 'Enter') {
            event.preventDefault();
            onReset();
          } else if (event.key in values) {
            event.preventDefault();
            onCommit(clamp(values[event.key]));
          }
        }}
      />
      <span id={hintId} className={classes.hint}>
        {t('拖动或使用左右方向键调整宽度，Shift 加速，Enter 或双击复位。')}
      </span>
      {isDragging && feedback && (
        <Portal>
          <div
            className={classes.feedback}
            data-collapse-ready={feedback.ready || undefined}
            role="status"
            style={{
              left: Math.min(
                window.innerWidth - 190,
                Math.max(12, feedback.x + (edge === 'left' ? -180 : 20))
              ),
              top: Math.max(12, Math.min(window.innerHeight - 60, feedback.y - 42)),
            }}
          >
            <span className={classes.feedbackMark} aria-hidden />
            {feedback.ready
              ? t(collapseLabel)
              : feedback.snapped
                ? t('{width} px · 默认宽度', { width: feedback.value })
                : `${feedback.value} px`}
          </div>
        </Portal>
      )}
    </>
  );
}
