import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('la contraseña necesita al menos 6 caracteres', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const err = p => p.then(() => null, e => e.message);
    const b = new LocalBackend();
    return [await err(b.signUp({ email: 'a@example.com', password: '12345' })), await err(b.signUp({ email: 'b@example.com', password: '123456' }))];
  });
  expect(r).toEqual(['La contraseña tiene que tener al menos 6 caracteres.', null]);
});
