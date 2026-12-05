'use client';

import { useSyncExternalStore, type ReactNode } from 'react';
import { ThemeProvider as NextThemeProvider, useTheme } from 'next-themes';

/** Shadcn theme tokens follow the user's light/dark/system preference without a hydration flash. */
export function ThemeProvider({ children }: { children: ReactNode }) {
  return (
    <NextThemeProvider
      attribute="class"
      defaultTheme="light"
      enableSystem
      storageKey="nex-platform.theme"
    >
      {children}
    </NextThemeProvider>
  );
}
export function useColorScheme() {
  const { theme, setTheme } = useTheme();
  const current = useHydratedTheme() ? theme : undefined;
  return {
    colorScheme: current === 'system' ? 'auto' : (current ?? ''),
    setColorScheme: (value: 'light' | 'dark' | 'auto') =>
      setTheme(value === 'auto' ? 'system' : value),
  };
}
export function useComputedColorScheme(_fallback = 'light') {
  const { resolvedTheme } = useTheme();
  const hydrated = useHydratedTheme();
  return hydrated && resolvedTheme === 'dark' ? 'dark' : 'light';
}

// Theme CSS applies before hydration. Selected controls wait for the browser's stored preference.
function useHydratedTheme() {
  return useSyncExternalStore(
    subscribeToHydration,
    () => true,
    () => false
  );
}

function subscribeToHydration() {
  return () => {};
}
