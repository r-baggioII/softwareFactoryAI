import { test, expect, signUp } from './helpers.mjs';

async function trashTwo(page) {
  await page.evaluate(async () => {
    const b = new LocalBackend();
    await b.init();
    for (const t of ['Uno', 'Dos']) await b.trashBoard((await b.createBoard(t, { items: [] })).id);
    await b.createBoard('Activo', { items: [] });
  });
  await page.reload();
  await page.locator('#trash-link').click();
  await expect(page.locator('#trash-grid .board-card')).toHaveCount(2);
}

test('vaciar la papelera elimina todo después de confirmar', async ({ page }) => {
  await signUp(page);
  await trashTwo(page);
  const btn = page.locator('#empty-trash-btn');
  await expect(btn).toBeVisible();
  await btn.click();
  await page.locator('#confirm-ok').click();
  await expect(page.locator('#trash-grid .board-card')).toHaveCount(0);
  await expect(page.locator('#snackbar-text')).toHaveText('La papelera quedó vacía.');
  await expect(btn).toBeHidden();
  const left = await page.evaluate(() => JSON.parse(localStorage.getItem('wb:boards')).map(b => b.title));
  expect(left).toEqual(['Activo']);
});

test('cancelar no elimina nada', async ({ page }) => {
  await signUp(page);
  await trashTwo(page);
  await page.locator('#empty-trash-btn').click();
  await page.locator('#confirm-cancel').click();
  await expect(page.locator('#trash-grid .board-card')).toHaveCount(2);
});

test('sin tableros en la papelera el botón no se ve', async ({ page }) => {
  await signUp(page);
  await page.locator('#trash-link').click();
  await expect(page.locator('#trash-grid')).toContainText('La papelera está vacía.');
  await expect(page.locator('#empty-trash-btn')).toBeHidden();
});
