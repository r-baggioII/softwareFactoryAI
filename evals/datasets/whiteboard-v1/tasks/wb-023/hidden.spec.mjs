import { test, expect, signUp } from './helpers.mjs';

test('cambiar el nombre desde la tarjeta', async ({ page }) => {
  await signUp(page);
  await page.evaluate(async () => {
    const b = new LocalBackend();
    await b.init();
    await b.createBoard('Viejo', { items: [] });
  });
  await page.reload();
  const card = page.locator('#board-grid .board-card[data-id]');
  let shown = null;
  page.once('dialog', d => { shown = d.defaultValue(); d.accept('  Nuevo nombre  '); });
  await card.locator('[data-act=rename]').click();
  await expect(card.locator('.card-title')).toHaveText('Nuevo nombre');
  expect(shown).toBe('Viejo');
  page.once('dialog', d => d.accept('   '));
  await card.locator('[data-act=rename]').click();
  await expect(card.locator('.card-title')).toHaveText('Nuevo nombre');
  page.once('dialog', d => d.dismiss());
  await card.locator('[data-act=rename]').click();
  await expect(card.locator('.card-title')).toHaveText('Nuevo nombre');
  await expect(card.locator('[data-act=rename]')).toHaveAttribute('title', 'Cambiar nombre');
});
