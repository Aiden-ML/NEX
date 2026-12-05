/** Verify the actual fonts used for Chinese glyphs on the production login page. */
import { expect, test } from '@playwright/test';

const family = 'Noto Sans SC Variable';
const heading = '登录工作台';
const sample = '知识库财报与检索评测';

async function glyphFonts(session, selector) {
  const { root } = await session.send('DOM.getDocument');
  const { nodeId } = await session.send('DOM.querySelector', { nodeId: root.nodeId, selector });
  expect(nodeId, selector).toBeGreaterThan(0);
  const { fonts } = await session.send('CSS.getPlatformFontsForNode', { nodeId });
  return fonts;
}

test('Chinese text uses the platform stack and the shipped fallback can render each glyph', async ({
  page,
  baseURL,
}) => {
  await page.route('**/*', (route) =>
    new URL(route.request().url()).origin === baseURL ? route.continue() : route.abort()
  );
  const fontResponses = new Set();
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (response.ok() && url.origin === baseURL && url.pathname.endsWith('.woff2')) {
      fontResponses.add(url.pathname);
    }
  });

  await page.goto('/');
  await expect(page.getByRole('heading', { name: heading, exact: true })).toBeVisible();
  await expect(page.locator('body')).toHaveCSS('font-family', new RegExp(family));
  await page.evaluate(async () => {
    await document.fonts.ready;
  });

  const session = await page.context().newCDPSession(page);
  try {
    await session.send('DOM.enable');
    await session.send('CSS.enable');
    const platform = await glyphFonts(session, 'h1');
    expect(platform.reduce((total, font) => total + font.glyphCount, 0)).toBe(heading.length);
    expect(platform.some((font) => /last.?resort|notdef/i.test(font.familyName))).toBe(false);
    const nativeDownloads = fontResponses.size;

    await page.evaluate(
      async ({ font, text }) => {
        const probe = document.createElement('span');
        probe.id = 'nex-font-rendering-probe';
        probe.style.fontFamily = `"${font}", sans-serif`;
        probe.style.fontSize = '24px';
        probe.textContent = text;
        document.body.append(probe);
        await document.fonts.load(`24px "${font}"`, text);
        await document.fonts.ready;
      },
      { font: family, text: sample }
    );

    const fallback = await glyphFonts(session, '#nex-font-rendering-probe');
    const localGlyphs = fallback
      .filter((font) => font.isCustomFont && font.familyName.includes('Noto Sans SC'))
      .reduce((total, font) => total + font.glyphCount, 0);
    expect(localGlyphs).toBe(sample.length);
    expect(fontResponses.size).toBeGreaterThan(0);
    console.log(
      `${process.platform}: login uses ${platform.map((font) => font.familyName).join(', ')} ` +
        `(${nativeDownloads} font downloads); ${localGlyphs} fallback glyphs from the bundled font ` +
        `(${fontResponses.size} total font downloads).`
    );
  } finally {
    await session.detach();
  }
});
