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

test('un clic en un elemento de un grupo selecciona el grupo', async ({ page }) => {
  await boardWith(page, [shape('a', 0, { group: 'g1' }), shape('b', 200, { group: 'g1' }), shape('c', 400)]);
  await clickItem(page, 'a');
  expect(await selected(page)).toEqual(['a', 'b']);
  await page.keyboard.press('Escape');
  await clickItem(page, 'c');
  expect(await selected(page)).toEqual(['c']);
});
