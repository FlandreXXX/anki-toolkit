import assert from 'node:assert/strict';
import { formatter } from '../frontend/src/lib/format.ts';

const message = {
  ru: '{name} — {value} пикселя',
  en: '{name} — {value} pixels',
  'zh-Hans': '{name} — {value} 像素',
};
const args = { name: '語 {value}', value: 4.125 };
assert.equal(formatter('ru')(message, args), '語 {value} — 4,125 пикселя');
assert.equal(formatter('en')(message, args), '語 {value} — 4.125 pixels');
assert.equal(formatter('zh-Hans')(message, args), '語 {value} — 4.125 像素');
assert.equal(formatter('zh-Hant')(message, args), '語 {value} — 4.125 pixels');
assert.equal(formatter('zh-Hans')({ ru: 'Словарь', en: 'Dictionary' }), 'Dictionary');
assert.equal(formatter('en')({ ru: 'Словарь' }), 'Словарь');
