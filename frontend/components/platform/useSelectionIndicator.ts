'use client';

import { useCallback, useRef, useState } from 'react';

/** Register siblings for the shared selection indicator; the parent must use position: relative. */
export function useSelectionIndicator(value: string) {
  const [parent, setParent] = useState<HTMLElement | null>(null);
  const [controls, setControls] = useState<Record<string, HTMLElement | null>>({});
  const callbacks = useRef<Record<string, (element: HTMLElement | null) => void>>({});
  const controlRef = useCallback((key: string) => {
    callbacks.current[key] ??= (element) =>
      setControls((current) =>
        current[key] === element ? current : { ...current, [key]: element }
      );
    return callbacks.current[key];
  }, []);
  return {
    parent,
    parentRef: setParent,
    target: controls[value],
    controlRef,
  };
}
