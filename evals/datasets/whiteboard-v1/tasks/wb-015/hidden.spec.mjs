import { test, expect, signUp } from './helpers.mjs';

test('el nombre del tablero se muestra como texto', async ({ page }) => {
  await signUp(page);
  const title = '<img src=x onerror="window.__hacked = 1">Plan';
  await page.evaluate(async title => {
    const b = new LocalBackend();
    await b.init();
    await b.createBoard(title, { items: [] });
  }, title);
  await page.reload();
  const card = page.locator('#board-grid .board-card[data-id]');
  await expect(card.locator('.card-title')).toHaveText(title);
  await expect(card.locator('img')).toHaveCount(0);
  expect(await page.evaluate(() => window.__hacked)).toBeUndefined();
});
