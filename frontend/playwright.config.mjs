/** Check production sign-in behavior in an installed Chrome on the local OS. */
import { defineConfig } from '@playwright/test';

const baseURL = 'http://127.0.0.1:36947';

export default defineConfig({
  testDir: './tests/production',
  testMatch: ['font-rendering.spec.mjs', 'sign-in-robot.spec.mjs'],
  outputDir: '.next/browser-test-results',
  reporter: 'list',
  use: {
    baseURL,
    channel: 'chrome',
    locale: 'zh-CN',
    viewport: { width: 900, height: 720 },
  },
  webServer: {
    command: 'node node_modules/next/dist/bin/next start --hostname 127.0.0.1 --port 36947',
    url: `${baseURL}/api/nex-session`,
    reuseExistingServer: false,
    env: { NEXT_TELEMETRY_DISABLED: '1', NEX_RAG_API_URL: '', NEX_TASKBOARD_URL: '' },
  },
});
