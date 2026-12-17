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

test('desagrupar separa todos los elementos', async ({ page }) => {
  await boardWith(page, [shape('a', 0, { group: 'g1' }), shape('b', 200, { group: 'g1' }), shape('c', 400, { group: 'g1' })]);
  await clickItem(page, 'b');
  await page.keyboard.press('Control+Shift+G');
  expect(await page.evaluate(() => WB.S.items.filter(it => it.group).length)).toBe(0);
  await page.keyboard.press('Control+Z');
  expect(await page.evaluate(() => WB.S.items.map(it => it.group))).toEqual(['g1', 'g1', 'g1']);
});
