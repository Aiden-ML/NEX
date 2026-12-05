'use client';

import { useLayoutEffect, useState } from 'react';

/** A moving selection surface; local offsets keep scrolling and pane resizing aligned. */
export function SelectionIndicator({
  parent,
  target,
  className,
  transitionDuration = 180,
}: {
  parent?: HTMLElement | null;
  target?: HTMLElement | null;
  className?: string;
  transitionDuration?: number;
}) {
  const [bounds, setBounds] = useState<{
    x: number;
    y: number;
    width: number;
    height: number;
  } | null>(null);
  useLayoutEffect(() => {
    if (!parent || !target) {
      setBounds(null);
      return;
    }
    const measure = () => {
      const outer = parent.getBoundingClientRect();
      const inner = target.getBoundingClientRect();
      setBounds({
        x: inner.left - outer.left + parent.scrollLeft,
        y: inner.top - outer.top + parent.scrollTop,
        width: inner.width,
        height: inner.height,
      });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(parent);
    observer.observe(target);
    return () => observer.disconnect();
  }, [parent, target]);
  return (
    bounds && (
      <div
        className={className}
        data-slot="selection-indicator"
        aria-hidden
        style={{
          position: 'absolute',
          top: 0,
          left: 0,
          width: bounds.width,
          height: bounds.height,
          transform: `translate(${bounds.x}px, ${bounds.y}px)`,
          transitionProperty: 'transform, width, height',
          transitionDuration: `${transitionDuration}ms`,
        }}
      />
    )
  );
}
