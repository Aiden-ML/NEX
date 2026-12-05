'use client';

import { useEffect } from 'react';

/** Track input intent without rendering: keyboard commands skip decorative travel and entrance delays. */
export function InteractionMotion() {
  useEffect(() => {
    const root = document.documentElement;
    const pointer = () => {
      root.dataset.nexInput = 'pointer';
    };
    const keyboard = (event: KeyboardEvent) => {
      if (!event.isComposing && !['Shift', 'Control', 'Alt', 'Meta'].includes(event.key)) {
        root.dataset.nexInput = 'keyboard';
      }
    };
    document.addEventListener('pointerdown', pointer, true);
    document.addEventListener('keydown', keyboard, true);
    return () => {
      document.removeEventListener('pointerdown', pointer, true);
      document.removeEventListener('keydown', keyboard, true);
      delete root.dataset.nexInput;
    };
  }, []);
  return null;
}
