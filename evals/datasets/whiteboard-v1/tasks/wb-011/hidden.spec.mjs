import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('solo quien creó el tablero quita personas; cada una puede salir', async ({ page }) => {
  const r = await page.evaluate(async () => {
    const err = p => p.then(() => null, e => e.message);
    const owner = new LocalBackend();
    await owner.signUp({ email: 'ana@example.com', password: 'secreto1' });
    const board = await owner.createBoard('Equipo', { items: [] });
    for (const e of ['bea@example.com', 'carla@example.com', 'dani@example.com']) await owner.addMember(board.id, e);
    const bea = new LocalBackend();
    await bea.signUp({ email: 'bea@example.com', password: 'secreto1' });
    const kick = await err(bea.removeMember(board.id, 'carla@example.com'));
    const leave = await err(bea.removeMember(board.id, 'bea@example.com'));
    await owner.signIn({ email: 'ana@example.com', password: 'secreto1' });
    const byOwner = await err(owner.removeMember(board.id, 'dani@example.com'));
    return { kick, leave, byOwner, left: (await owner.listMembers(board.id)).map(m => m.email) };
  });
  expect(r).toEqual({
    kick: 'Solo quien creó el tablero puede quitar personas.',
    leave: null,
    byOwner: null,
    left: ['carla@example.com'],
  });
});
