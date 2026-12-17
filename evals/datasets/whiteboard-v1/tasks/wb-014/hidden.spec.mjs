import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('un SVG con declaración XML se reconoce', async ({ page }) => {
  const r = await page.evaluate(() => [
    mimeFromBase64(btoa('<?xml version="1.0" encoding="UTF-8"?><svg xmlns="http://www.w3.org/2000/svg"/>')),
    mimeFromBase64(btoa('<svg xmlns="http://www.w3.org/2000/svg"/>')),
    mimeFromBase64('iVBORw0KGgo'),
  ]);
  expect(r).toEqual(['image/svg+xml', 'image/svg+xml', 'image/png']);
});
