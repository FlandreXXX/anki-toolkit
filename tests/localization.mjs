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
// Пропущенный аргумент не превращается в `undefined` и не съедает литерал.
assert.equal(formatter('en')(message, { name: '語' }), '語 — {value} pixels');
assert.equal(formatter('ru')(message), '{name} — {value} пикселя');
assert.equal(formatter('en')({ ru: 'a', en: 'Enter one pair as reading{spelling}.' }), 'Enter one pair as reading{spelling}.');
// Та же грамматика имени, что в Python: цифры и подчёркивание допустимы в имени.
const named = { ru: '{count_2} и {x1}', en: '{count_2} and {x1}', 'zh-Hans': '{count_2} 与 {x1}' };
assert.equal(formatter('en')(named, { count_2: 2, x1: 9 }), '2 and 9');
// Имя не может начинаться с цифры: такие скобки остаются литералом.
const invalid = { ru: '{2count} {123}', en: '{2count} {123}', 'zh-Hans': '{2count} {123}' };
assert.equal(formatter('en')(invalid, { '2count': 'a', '123': 'b' }), '{2count} {123}');
