import { test, expect, signUp, newBoard } from './helpers.mjs';

async function boardWith(page, items) {
  await signUp(page);
  await newBoard(page);
  await page.evaluate(items => WB.loadBoard({ items }, false), items);
}

async function clickItem(page, id, modifiers = []) {
  const box = await page.locator('#board').boundingBox();
  const p = await page.evaluate(id => {
    const it = WB.S.items.find(x => x.id === id);
    return WB.toScreen(it.x + it.w / 2, it.y + it.h / 2);
  }, id);
  for (const m of modifiers) await page.keyboard.down(m);
  await page.mouse.click(box.x + p.x, box.y + p.y);
  for (const m of modifiers) await page.keyboard.up(m);
}

const shape = (id, x, extra = {}) => ({ type: 'shape', id, kind: 'rect', x, y: 0, w: 120, h: 80, ...extra });
const ids = page => page.evaluate(() => WB.S.items.map(it => it.id));
const selected = page => page.evaluate(() => [...WB.S.sel].sort());

test('duplicar figuras y flecha conecta las copias', async ({ page }) => {
  await boardWith(page, [shape('a', 0), shape('b', 300), { type: 'connector', id: 'ab', src: 'a', dst: 'b' }]);
  await page.keyboard.press('Control+A');
  await page.keyboard.press('Control+D');
  const r = await page.evaluate(() => {
    const created = WB.S.items.slice(3);
    const c = created.find(it => it.type === 'connector');
    const shapes = created.filter(it => it.type === 'shape').map(it => it.id);
    return { count: WB.S.items.length, linked: shapes.includes(c.src) && shapes.includes(c.dst) && c.src !== c.dst };
  });
  expect(r).toEqual({ count: 6, linked: true });
});

test('duplicar solo la flecha la deja suelta', async ({ page }) => {
  await boardWith(page, [shape('a', 0), shape('b', 300), { type: 'connector', id: 'ab', src: 'a', dst: 'b' }]);
  await page.evaluate(() => { WB.S.sel = new Set(['ab']); });
  await page.keyboard.press('Control+D');
  const copy = await page.evaluate(() => WB.S.items.at(-1));
  expect(copy.type).toBe('connector');
  expect([copy.src, copy.dst]).toEqual([null, null]);
});
