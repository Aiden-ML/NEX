/** Exercise the login form and the robot's two rendering paths through the production server. */
import { expect, test } from '@playwright/test';

const robotPath = '/brand/sign-in-robot.html';
const posterPath = '/brand/sign-in-robot-poster.png';
const robotSelector = `iframe[src="${robotPath}"]`;

test.use({ viewport: { width: 1440, height: 960 } });

test.beforeEach(async ({ page, baseURL }, testInfo) => {
  const allowedOrigins = new Set([baseURL]);
  if (testInfo.tags.includes('@live')) {
    for (const origin of [
      'https://unpkg.com',
      'https://prod.spline.design',
      'https://app.spline.design',
    ]) {
      allowedOrigins.add(origin);
    }
  }
  await page.route('**/*', (route) => {
    const origin = new URL(route.request().url()).origin;
    return allowedOrigins.has(origin) ? route.continue() : route.abort();
  });
});

test('the local poster and login form work with third-party requests blocked', async ({
  page,
  baseURL,
}) => {
  const poster = page.waitForResponse(
    (response) => response.url() === baseURL + posterPath && response.ok()
  );
  const response = await page.goto('/');
  expect(response.headers()['x-frame-options']).toBe('SAMEORIGIN');
  expect((await (await poster).body()).byteLength).toBeGreaterThan(0);
  await expect(page.getByRole('heading', { name: '登录工作台', exact: true })).toBeVisible();
  const password = page.locator('input[name="password"][type="password"]');
  await expect(password).toBeEditable();
  await expect(page.locator(robotSelector)).toHaveAttribute('sandbox', 'allow-scripts');
  await expect(page.locator(robotSelector)).toHaveAttribute('data-ready', 'false');
  expect(await page.frameLocator(robotSelector).locator('title').textContent()).toBe('NEX 交互场景');
});

test('the robot document stays sandboxed when opened directly', async ({ page }) => {
  const response = await page.goto(robotPath);
  expect(response.status()).toBe(200);
  expect(response.headers()['x-frame-options']).toBe('SAMEORIGIN');
  expect(response.headers()['content-security-policy']).toBe('sandbox allow-scripts');
  expect(response.headers()['referrer-policy']).toBe('no-referrer');
  expect(await page.evaluate(() => window.origin)).toBe('null');
});

test(
  'the original scene renders and receives parent mouse motion',
  { tag: '@live' },
  async ({ page }) => {
    await page.goto('/');
    const robot = page.locator(robotSelector);
    await expect(robot).toHaveAttribute('data-ready', 'true', { timeout: 25_000 });
    expect(await robot.evaluate((iframe) => iframe.contentDocument)).toBeNull();
    const frame = page.frameLocator(robotSelector);
    const canvas = frame.locator('canvas').first();
    await expect(canvas).toBeVisible();
    expect(await canvas.evaluate(() => window.origin)).toBe('null');
    await canvas.evaluate(() => {
      window.addEventListener('pointermove', (event) => {
        if (!event.isTrusted) document.documentElement.dataset.parentPointer = 'true';
      });
    });
    await page.mouse.move(1200, 180);
    await expect(frame.locator('html')).toHaveAttribute('data-parent-pointer', 'true');
  }
);
