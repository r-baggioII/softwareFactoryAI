import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('cada cuenta ve solo su papelera', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const ana = new LocalBackend();
    await ana.signUp({ email: 'ana@example.com', password: 'secreto1' });
    const priv = await ana.createBoard('Privado', { items: [] });
    const shared = await ana.createBoard('Compartido', { items: [] });
    await ana.addMember(shared.id, 'bea@example.com');
    await ana.trashBoard(priv.id);
    await ana.trashBoard(shared.id);
    const bea = new LocalBackend();
    await bea.signUp({ email: 'bea@example.com', password: 'secreto1' });
    const mine = await bea.createBoard('De Bea', { items: [] });
    await bea.trashBoard(mine.id);
    return { bea: (await bea.listTrash()).map(b => b.title), ana: (await ana.listTrash()).map(b => b.title).sort() };
  });
  expect(r.bea).toEqual(['De Bea']);
});
