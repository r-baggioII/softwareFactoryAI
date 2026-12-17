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

test('duplicar un grupo crea un grupo nuevo', async ({ page }) => {
  await boardWith(page, [shape('a', 0, { group: 'g1' }), shape('b', 200, { group: 'g1' })]);
  await page.keyboard.press('Control+A');
  await page.keyboard.press('Control+D');
  const groups = await page.evaluate(() => WB.S.items.map(it => it.group));
  expect(groups.length).toBe(4);
  expect(groups.slice(0, 2)).toEqual(['g1', 'g1']);
  expect(groups[2]).toBeTruthy();
  expect(groups[2]).not.toBe('g1');
  expect(groups[3]).toBe(groups[2]);
});
