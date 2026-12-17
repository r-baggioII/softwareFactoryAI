import { test, expect, openApp } from './helpers.mjs';

test.beforeEach(async ({ page }) => openApp(page));

test('el texto libre respeta la altura elegida', async ({ page }) => {
  const r = await page.evaluate(() => {
    const d = { fill: '#ffffffff', stroke: '#ff1a1a1a', stroke_width: 2, text_color: '#ff1a1a1a', font_size: 16, bold: false };
    const fixed = makeShape('text', 0, 0, 240, 30, d);
    Object.assign(fixed, { text: 'hola', fixed_h: true, h: 200 });
    layoutText(fixed);
    const kept = fixed.h;
    fixed.text = 'renglón\n'.repeat(20);
    layoutText(fixed);
    const grown = fixed.h;
    const free = makeShape('text', 0, 0, 240, 30, d);
    free.text = 'hola';
    free.h = 200;
    layoutText(free);
    const back = fromDict(toDict(Object.assign(makeShape('text', 0, 0, 240, 30, d), { text: 'x', fixed_h: true, h: 150 }), 0, new Map()));
    return { kept, grown, free: free.h, lh: free._th + 8, back: back.h };
  });
  expect(r.kept).toBe(200);
  expect(r.grown).toBeGreaterThan(200);
  expect(r.free).toBeCloseTo(r.lh);
  expect(r.back).toBe(150);
});
