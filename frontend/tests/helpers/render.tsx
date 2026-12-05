import { render as testingLibraryRender } from '@testing-library/react';
import { TooltipProvider } from '@/components/ui/tooltip';

/** Match shared shadcn context while keeping unit tests independent of persisted theme settings. */
export function render(ui: React.ReactNode) {
  return testingLibraryRender(ui, {
    wrapper: ({ children }) => <TooltipProvider>{children}</TooltipProvider>,
  });
}
