import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('la sangría de una viñeta se mantiene en las líneas siguientes', async ({ page }) => {
  const r = await page.evaluate(() => {
    const font = '16px sans-serif';
    const lines = wrapText('• una frase bastante larga que no entra en una sola línea', font, 120);
    const plain = wrapText('una frase bastante larga que no entra en una sola línea', font, 120);
    const c = document.createElement('canvas').getContext('2d');
    c.font = font;
    return { n: lines.length, inds: lines.slice(1).map(l => l.ind), bullet: c.measureText('• ').width, plain: plain.map(l => l.ind) };
  });
  expect(r.n).toBeGreaterThan(2);
  for (const ind of r.inds) expect(ind).toBeCloseTo(r.bullet, 1);
  expect(new Set(r.plain)).toEqual(new Set([0]));
});
