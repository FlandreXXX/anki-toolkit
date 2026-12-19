/**
 * Вычислить геометрию контура для входных данных из stdin и напечатать JSON.
 *
 * Скрипт нужен тестам: проверка вызывает настоящий продуктовый модуль, а не его
 * повторную реализацию, и получает чистые координаты без DOM и браузера.
 * Объект {"$nan": true} в JSON заменяется на Number.NaN: стандарт JSON не
 * передаёт нечисловые значения.
 * Запуск: `node contour_geometry.mjs` с JSON в стандартном вводе.
 */
import { readFileSync } from 'node:fs';
import { contourLayout } from '../frontend/src/lib/pitch/contour.ts';

const isNanMarker = (value) =>
  typeof value === 'object' &&
  value !== null &&
  Object.keys(value).length === 1 &&
  value.$nan === true;
const request = JSON.parse(readFileSync(0, 'utf8'), (_, value) =>
  isNanMarker(value) ? Number.NaN : value,
);
const layout = contourLayout(
  request.boxes,
  request.ink,
  request.input,
  request.style,
);
process.stdout.write(JSON.stringify(layout));
