'use client';

import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { usePathname } from 'next/navigation';
import { useReducedMotion } from '@/lib/ui-hooks';
import { uiMotion } from '@/lib/ui-motion';

/** Animate the live canvas after navigation without remounting state or intercepting input with snapshots. */
export function RouteSurface({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const lastPath = useRef(pathname);
  const surface = useRef<HTMLDivElement>(null);
  const animation = useRef<Animation | null>(null);
  const reducedMotion = useReducedMotion();
  useLayoutEffect(() => {
    if (lastPath.current === pathname) {
      return;
    }
    lastPath.current = pathname;
    const element = surface.current;
    if (
      !element?.animate ||
      reducedMotion ||
      document.documentElement.dataset.nexInput === 'keyboard'
    ) {
      return;
    }
    animation.current = element.animate([{ opacity: 0.92 }, { opacity: 1 }], {
      duration: uiMotion.view,
      easing: uiMotion.ease,
    });
    return () => animation.current?.cancel();
  }, [pathname, reducedMotion]);
  const settle = () => {
    if (animation.current?.playState === 'running') {
      animation.current.finish();
    }
  };
  return (
    <div ref={surface} onPointerDownCapture={settle} onKeyDownCapture={settle}>
      {children}
    </div>
  );
}
