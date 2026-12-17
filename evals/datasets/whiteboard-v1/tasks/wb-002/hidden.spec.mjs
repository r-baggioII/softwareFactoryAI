import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('un nombre de solo espacios usa el email', async ({ page }) => {
  const name = await page.evaluate(async () => (await new LocalBackend().signUp({ email: 'luis@example.com', password: 'secreto1', name: '   ' })).user.name);
  expect(name).toBe('luis');
});

test('el nombre se guarda sin espacios a los costados', async ({ page }) => {
  const name = await page.evaluate(async () => (await new LocalBackend().signUp({ email: 'eva@example.com', password: 'secreto1', name: '  Eva Díaz  ' })).user.name);
  expect(name).toBe('Eva Díaz');
});
