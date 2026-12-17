import { test, expect, signUp } from './helpers.mjs';

test('el enlace de la papelera muestra la cantidad', async ({ page }) => {
  await signUp(page);
  const count = page.locator('#trash-count');
  await expect(count).toBeHidden();
  await expect(page.locator('#trash-link')).toHaveAttribute('title', 'La papelera está vacía');
  await page.evaluate(async () => {
    const b = new LocalBackend();
    await b.init();
    await b.trashBoard((await b.createBoard('Uno', { items: [] })).id);
  });
  await page.reload();
  await expect(count).toHaveText('1');
  await expect(page.locator('#trash-link')).toHaveAttribute('title', '1 tablero en la papelera');
  await page.evaluate(async () => {
    const b = new LocalBackend();
    await b.init();
    await b.trashBoard((await b.createBoard('Dos', { items: [] })).id);
  });
  await page.reload();
  await expect(count).toHaveText('2');
  await expect(page.locator('#trash-link')).toHaveAttribute('title', '2 tableros en la papelera');
});
