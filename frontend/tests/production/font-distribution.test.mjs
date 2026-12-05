/** Verify the built fallback font and its original license against the installed package. */
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import postcss from 'postcss';

const fontPackage = new URL(
  '../../node_modules/@fontsource-variable/noto-sans-sc/',
  import.meta.url
);
const publicLicense = new URL('../../public/licenses/noto-sans-sc-OFL-1.1.txt', import.meta.url);
const buildDirectory = new URL('../../.next/', import.meta.url);
const buildAssets = new URL('static/', buildDirectory);
const family = 'Noto Sans SC Variable';

function normalizeUnicodeRanges(value) {
  // Minification can turn U+9FF0-9FFF into U+9FF?. Compare endpoints.
  return value
    .toLowerCase()
    .split(',')
    .map((range) => {
      const [start, end = start] = range.trim().slice(2).split('-');
      return `${parseInt(start.replaceAll('?', '0'), 16)}-${parseInt(end.replaceAll('?', 'f'), 16)}`;
    })
    .sort()
    .join(',');
}

function fontFaces(stylesheet) {
  const faces = [];
  const css = postcss.parse(readFileSync(stylesheet, 'utf8'), { from: fileURLToPath(stylesheet) });
  css.walkAtRules('font-face', (rule) => {
    const properties = new Map();
    rule.walkDecls((declaration) => {
      properties.set(declaration.prop, declaration.value);
    });
    if (properties.get('font-family')?.replaceAll(/["']/g, '') !== family) return;

    const source = properties.get('src')?.match(/url\(\s*["']?([^"')]+\.woff2)["']?\s*\)/)?.[1];
    assert.ok(source, `${stylesheet}: ${family} font face needs a WOFF2 source`);
    const file = source.startsWith('/_next/')
      ? new URL(source.slice('/_next/'.length), buildDirectory)
      : new URL(source, stylesheet);
    const bytes = readFileSync(file);
    const hash = createHash('sha256').update(bytes).digest('hex');
    const range = properties.get('unicode-range');
    assert.ok(range, `${stylesheet}: ${family} font face needs a Unicode range`);
    faces.push({
      file: file.href,
      bytes: bytes.length,
      definition: [
        hash,
        normalizeUnicodeRanges(range),
        properties.get('font-style'),
        properties.get('font-weight'),
      ].join(' '),
    });
  });
  return faces;
}

test('Noto Sans SC ships the upstream license and every referenced variable font subset', () => {
  // A Windows Git checkout or archive can use CRLF for the tracked license.
  const shippedLicense = readFileSync(publicLicense, 'utf8').replaceAll('\r\n', '\n');
  const upstreamLicense = readFileSync(new URL('LICENSE', fontPackage), 'utf8').replaceAll(
    '\r\n',
    '\n'
  );
  assert.equal(shippedLicense, upstreamLicense);

  const sourceFaces = fontFaces(new URL('index.css', fontPackage));
  assert.ok(sourceFaces.length > 0, 'The installed package must include Noto Sans SC font faces');
  const builtFiles = readdirSync(buildAssets, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => pathToFileURL(join(entry.parentPath, entry.name)));
  const builtFaces = builtFiles.filter((file) => file.pathname.endsWith('.css')).flatMap(fontFaces);
  const definitions = new Set(sourceFaces.map((face) => face.definition));
  const builtDefinitions = new Set(builtFaces.map((face) => face.definition));
  const missing = sourceFaces.filter((face) => !builtDefinitions.has(face.definition));
  const changed = builtFaces.filter((face) => !definitions.has(face.definition));
  assert.deepEqual(
    missing.map((face) => face.file.split('/').at(-1)),
    [],
    'Missing upstream font faces'
  );
  assert.deepEqual(
    changed.map((face) => face.file.split('/').at(-1)),
    [],
    'Unexpected built font faces'
  );

  const referenced = new Map(builtFaces.map((face) => [face.file, face.bytes]));
  assert.deepEqual(
    new Set(referenced.keys()),
    new Set(
      builtFiles
        .filter((file) => /\/noto-sans-sc-.*\.woff2$/.test(file.pathname))
        .map((file) => file.href)
    )
  );
  const byteCount = [...referenced.values()].reduce((total, bytes) => total + bytes, 0);
  console.log(`${referenced.size} Noto Sans SC WOFF2 subsets, ${byteCount} bytes in the build`);
});
