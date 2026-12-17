import { test, expect, signUp } from './helpers.mjs';

async function boardsUpdatedAgo(page, seconds) {
  await page.evaluate(async seconds => {
    const b = new LocalBackend();
    await b.init();
    for (const [title, s] of seconds) {
      const board = await b.createBoard(title, { items: [] });
      const boards = JSON.parse(localStorage.getItem('wb:boards'));
      boards.find(x => x.id === board.id).updated_at = new Date(Date.now() - s * 1000).toISOString();
      localStorage.setItem('wb:boards', JSON.stringify(boards));
    }
  }, seconds);
  await page.reload();
}

const meta = (page, title) => page.locator('#board-grid .board-card', { hasText: title }).locator('.card-meta');

test('menos de un minuto se muestra como «recién»', async ({ page }) => {
  await signUp(page);
  await boardsUpdatedAgo(page, [['Medio minuto', 30], ['Cinco minutos', 300], ['Tres horas', 3 * 3600]]);
  await expect(meta(page, 'Medio minuto')).toHaveText('recién');
  await expect(meta(page, 'Cinco minutos')).toHaveText('hace 5 min');
  await expect(meta(page, 'Tres horas')).toHaveText('hace 3 h');
});
