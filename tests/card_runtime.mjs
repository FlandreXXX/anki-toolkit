// Node разрешает относительные импорты с расширением, Vite также принимает короткую запись.
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, next) {
    return next(['./contour', './contour-cache'].includes(specifier) ? specifier + '.ts' : specifier, context);
  },
});
const { effectiveStyle, start } = await import('../frontend/src/lib/pitch/card.ts');
const { measureGlyph, measuredLayout, trackFonts } = await import('../frontend/src/lib/pitch/contour-cache.ts');
const saved = { highColor: 'red', lowColor: 'blue', width: 2, radius: 5, padding: 8, fontScale: 1 };
const vars = new Map();
globalThis.getComputedStyle = () => ({ getPropertyValue: key => vars.get(key) ?? '' });
globalThis.CSS = { supports: (_, value) => ['lime', 'inherit'].includes(value) };
const root = { toggleAttribute(_, active) { this.manual = active; } };
assert.deepEqual(effectiveStyle(root, saved), saved);
assert.equal(root.manual, false);
for (const [key, value] of Object.entries({
  'high-color': 'lime', 'low-color': 'inherit', 'stroke-width': '0px',
  'corner-radius': '30px', padding: '4', 'font-scale': '.75',
})) vars.set('--atk-pitch-' + key, value);
assert.deepEqual(effectiveStyle(root, saved), { ...saved, highColor: 'lime', width: 0, fontScale: .75 });
assert.equal(root.manual, true);
const fonts = new EventTarget();
globalThis.document = { fonts, getElementById: () => null };
globalThis.window = new EventTarget();
start();
trackFonts();
trackFonts();
let calls = 0;
const canvas = { measureText: () => ++calls };
const measure = () => measureGlyph(canvas, 'げ', 1);
assert.equal(measure(), measure());
fonts.dispatchEvent(new Event('loadingdone'));
assert.equal(measure(), 2);
fonts.status = 'loading';
assert.notEqual(measure(), measure());
fonts.status = 'loaded';
for (let i = 0; i < 513; i++) measureGlyph(canvas, String(i), 1);
const beforeMiss = calls;
assert.equal(measure(), beforeMiss + 1);
assert.equal(measure(), beforeMiss + 1);
const box = { left: 0, right: 30, ink: { left: 2, right: 28, top: 2, bottom: 28 } };
const layout = () => measuredLayout({ boxes: [box], top: 2, bottom: 28, lineHeight: 30 },
  { morae: ['げ'], tones: ['H'], following: 'L' }, saved);
assert.ok(layout()?.path);
assert.equal(layout(), layout());
fonts.dispatchEvent(new Event('loadingerror'));
const before = layout();
fonts.dispatchEvent(new Event('loadingdone'));
assert.notEqual(layout(), before);
let nodes = [root];
let updates = 0, destroys = 0, mounts = 0, notify;
const qa = Object.assign(new EventTarget(), {
  contains: node => nodes.includes(node), querySelectorAll: () => nodes,
});
document.getElementById = () => qa;
globalThis.Element = class {};
globalThis.MutationObserver = class {
  constructor(callback) { notify = callback; }
  observe() {}
};
start(() => {
  mounts++;
  return { update() { updates++; }, destroy() { destroys++; } };
});
window.dispatchEvent(new Event('resize'));
assert.deepEqual([mounts, updates, destroys], [1, 2, 0]);
nodes = [];
notify([{ target: qa, type: 'childList' }]);
assert.equal(destroys, 1);
