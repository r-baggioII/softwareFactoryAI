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

test('la copia queda corrida respecto del original', async ({ page }) => {
  await boardWith(page, [shape('a', 100)]);
  await clickItem(page, 'a');
  await page.keyboard.press('Control+D');
  const r = await page.evaluate(() => {
    const [orig, copy] = WB.S.items;
    return { dx: copy.x - orig.x, dy: copy.y - orig.y, sel: [...WB.S.sel], copy: copy.id, n: WB.S.items.length };
  });
  expect(r.n).toBe(2);
  expect([r.dx, r.dy]).toEqual([24, 24]);
  expect(r.sel).toEqual([r.copy]);
});
