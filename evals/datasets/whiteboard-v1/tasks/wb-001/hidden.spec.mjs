import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('la paleta completa se usa para asignar colores', async ({ page }) => {
  const r = await page.evaluate(() => {
    const ids = Array.from({ length: 500 }, (_, i) => `tablero-${i}`);
    return { used: new Set(ids.map(colorFor)).size, total: USER_COLORS.length, last: ids.some(id => colorFor(id) === '#5f3dc4') };
  });
  expect(r).toEqual({ used: 8, total: 8, last: true });
});

test('el color de un id es estable', async ({ page }) => {
  expect(await page.evaluate(() => colorFor('abc123') === colorFor('abc123'))).toBe(true);
});
