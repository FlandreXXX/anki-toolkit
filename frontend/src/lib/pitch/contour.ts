/**
 * Тональный контур: единая геометрия линии вокруг чтения.
 *
 * Модуль не зависит от страницы настроек, её DOM, глобальной темы приложения,
 * словарного поиска, Qt и Python-моста: он получает реальные границы мор и
 * параметры оформления явно, а возвращает чистые координаты. Это единственный
 * владелец построения и оформления контура, поэтому второй реализации мор или
 * тональной геометрии не существует.
 *
 * Геометрия: высокий тон — горизонтальный участок над морами, низкий — под
 * ними. Соседние моры одного тона объединяются в непрерывный участок, переходы
 * между уровнями стоят на границах мор и образуют ступени. Контур остаётся
 * одной открытой линией, а не рамкой и не графиком с осями и точками.
 */

export type Tone = 'H' | 'L';

export type ContourInput = {
  morae: readonly string[];
  tones: readonly (Tone | null)[];
  following: Tone | null;
};

export type ContourStyle = {
  highColor: string;
  lowColor: string;
  /** Толщина линии в CSS px. Ноль скрывает линию, не уничтожая чтение. */
  width: number;
  /** Скругление поворотов в CSS px. Ноль даёт прямоугольные ступени. */
  radius: number;
  /** Расстояние от чтения до линии в CSS px. */
  padding: number;
  /** Масштаб чтения: множитель кегля. */
  fontScale: number;
};

export type GeometryStyle = Pick<ContourStyle, 'width' | 'radius' | 'padding'>;

export const displayRanges = {
  outline_width: [0, 8],
  corner_radius: [0, 24],
  padding: [0, 32],
  font_scale: [0.5, 3],
} as const;

/** Видимые границы текста по вертикали относительно верха строки, в CSS px. */
type InkBox = { top: number; bottom: number };

/** Границы ячейки и глифа в координатах строки чтения, в CSS px. */
export type MoraBox = { left: number; right: number; ink: InkBox & { left: number; right: number } };

export type ContourLayout = {
  /** Запас по горизонтали для концов штриха. */
  inset: number;
  /** Запас над и под чернилами, включая толщину штриха. */
  inkInset: number;
  width: number;
  height: number;
  /** Единый путь контура. */
  path: string;
  /** Вертикальная ось цветового перехода: от высокого тона к низкому. */
  gradient: { from: number; to: number };
  /** Участки одного тона в порядке чтения. */
  runs: { tone: Tone; first: number; last: number }[];
  /** Толщина линии; ноль означает, что контур не рисуется. */
  stroke: number;
  /** Верхний и нижний уровень линии в координатах полотна. */
  highY: number;
  lowY: number;
  tailWidth: number;
  /** Признак показанного известного продолжения после слова. */
  tail: boolean;
};

type Point = { x: number; y: number; clearance?: number };

/** Доля средней ширины моры, которую занимает обозначение продолжения. */
const TAIL = 0.5;

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);
const finiteBox = (box: MoraBox) =>
  Number.isFinite(box.left) &&
  Number.isFinite(box.right) &&
  Number.isFinite(box.ink.left) &&
  Number.isFinite(box.ink.right) &&
  Number.isFinite(box.ink.top) &&
  Number.isFinite(box.ink.bottom);

export const CORNER_CLEARANCE = 1;

/**
 * Свести соседние моры одного тона в непрерывные участки.
 *
 * Переходы располагаются на границах мор, поэтому участок — это непрерывный
 * набор мор, а не отдельная точка или колонка.
 */
function contourRuns(tones: readonly Tone[]): { tone: Tone; first: number; last: number }[] {
  const runs: { tone: Tone; first: number; last: number }[] = [];
  let start = 0;
  for (let index = 1; index <= tones.length; index += 1) {
    if (index < tones.length && tones[index] === tones[start]) continue;
    runs.push({ tone: tones[start], first: start, last: index - 1 });
    start = index;
  }
  return runs;
}

/**
 * Построить контур по реальным границам мор и параметрам оформления.
 *
 * Возвращает `null`, когда валидного контура нет: геометрия не выдумывает
 * акцент для записи без тонов и не подменяет неизвестное продолжение.
 */
export function contourLayout(
  boxes: readonly MoraBox[],
  ink: InkBox,
  input: ContourInput,
  style: GeometryStyle,
): ContourLayout | null {
  const { morae, tones, following } = input;
  if (morae.length === 0 || boxes.length !== morae.length) return null;
  if (tones.length !== morae.length) return null;
  if (tones.some((tone) => tone !== 'H' && tone !== 'L')) return null;
  const lastBox = boxes.at(-1);
  const hasArea =
    Number.isFinite(ink.top) &&
    Number.isFinite(ink.bottom) &&
    ink.bottom > ink.top &&
    boxes.every((box) => finiteBox(box) && box.right > box.left);
  if (!lastBox || !hasArea) return null;

  const levels = tones as Tone[];
  const stroke = clamp(style.width, ...displayRanges.outline_width);
  const padding = clamp(style.padding, ...displayRanges.padding);
  const radius = clamp(style.radius, ...displayRanges.corner_radius);

  const origin = boxes[0].left;
  const textWidth = Math.max(lastBox.right - origin, 1);
  const advance = textWidth / morae.length;
  const tailWidth = following ? Math.max(stroke, advance * TAIL) : 0;

  const inset = stroke / 2;
  const inkInset = padding + stroke;
  const width = textWidth + tailWidth + inset * 2;
  const height = ink.bottom - ink.top + inkInset * 2;
  const highY = stroke / 2;
  const lowY = height - stroke / 2;
  const level = (tone: Tone) => (tone === 'H' ? highY : lowY);
  const edge = (index: number) => boxes[index].left - origin + inset;
  const corner = (x: number, run: { tone: Tone; first: number; last: number }, after: boolean): Point => {
    const boundary = x + origin - inset;
    let clearance = radius;
    for (let index = run.first; index <= run.last; index++) {
      const glyph = boxes[index].ink;
      const horizontal = Math.max(0, (after ? glyph.left - boundary : boundary - glyph.right) - inset);
      const vertical = padding + (run.tone === 'H' ? glyph.top - ink.top : ink.bottom - glyph.bottom);
      // Отступы кривой от вершины равны r·t² и r·(1−t)². Их корни
      // ограничивают радиус касания прямоугольника чернил с запасом на штрих.
      clearance = Math.min(clearance, (Math.sqrt(horizontal) + Math.sqrt(vertical)) ** 2);
    }
    return { x, y: level(run.tone), clearance };
  };

  const runs = contourRuns(levels);
  const points: Point[] = [{ x: inset, y: level(levels[0]) }];
  for (const [index, run] of runs.entries()) {
    if (index === 0) continue;
    const x = edge(run.first);
    points.push(corner(x, runs[index - 1], false), corner(x, run, true));
  }
  const lastRun = runs.at(-1);
  if (!lastRun) return null;
  const last = lastRun.tone;
  if (following && following !== last) {
    const x = textWidth + inset;
    points.push(corner(x, lastRun, false), { x, y: level(following) });
  }
  points.push({ x: textWidth + inset + tailWidth, y: level(following ?? last) });

  return {
    inset,
    inkInset,
    width,
    height,
    path: polyline(points, radius),
    // Цвет участков задаётся одной вертикальной осью: горизонтальный участок
    // получает цвет своего уровня, а сама ступень — согласованный переход между
    // цветами. Отдельные несогласованные обводки не появляются.
    gradient: { from: highY, to: lowY },
    runs,
    stroke,
    highY,
    lowY,
    tailWidth,
    tail: Boolean(following),
  };
}

/**
 * Собрать путь по точкам, скругляя только повороты.
 *
 * На каждом сегменте остаётся прямой участок даже между двумя поворотами.
 */
function polyline(points: readonly Point[], radius: number): string {
  const last = points.at(-1);
  if (!last || points.length < 2) return '';
  const parts = [`M ${points[0].x} ${points[0].y}`];
  for (let index = 1; index < points.length - 1; index += 1) {
    const current = points[index];
    const before = points[index - 1];
    const after = points[index + 1];
    const limit = Math.min(
      current.clearance ?? radius, distance(current, before) / 3, distance(current, after) / 3,
    );
    if (limit === 0) {
      parts.push(`L ${current.x} ${current.y}`);
      continue;
    }
    const enter = towards(current, before, limit);
    const leave = towards(current, after, limit);
    parts.push(
      `L ${enter.x} ${enter.y}`,
      `Q ${current.x} ${current.y} ${leave.x} ${leave.y}`,
    );
  }
  parts.push(`L ${last.x} ${last.y}`);
  return parts.join(' ');
}

function towards(from: Point, to: Point, by: number): Point {
  const length = distance(from, to);
  return { x: from.x + ((to.x - from.x) / length) * by, y: from.y + ((to.y - from.y) / length) * by };
}
