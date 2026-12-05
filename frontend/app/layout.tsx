import 'dayjs/locale/zh-cn';
import React from 'react';
import '@fontsource-variable/noto-sans-sc';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { PlatformProvider } from '@/components/platform/PlatformProvider';
import { PlatformShell } from '@/components/platform/PlatformShell';
import { InteractionMotion } from '@/components/ui/InteractionMotion';
import { Toaster } from '@/components/ui/sonner';
import { ThemeProvider } from '@/components/ui/ThemeProvider';
import { TooltipProvider } from '@/components/ui/tooltip';
import { PRODUCT_NAME } from '@/lib/brand';
import { uiMotionStyle } from '@/lib/ui-motion';
import './globals.css';
import './primitives.css';
import './shadcn.css';

export const metadata = {
  title: PRODUCT_NAME,
  description: '连接知识、服务与团队的工作空间',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <link rel="icon" href="/brand/nex-logo.svg" type="image/svg+xml" />
      </head>
      <body style={uiMotionStyle}>
        <InteractionMotion />
        <ThemeProvider>
          <Toaster position="top-center" />
          <TooltipProvider delayDuration={160} skipDelayDuration={240}>
            <BackendProvider>
              <PlatformProvider>
                <PlatformShell>{children}</PlatformShell>
              </PlatformProvider>
            </BackendProvider>
          </TooltipProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
