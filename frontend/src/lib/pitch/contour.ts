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

/** Реальные границы моры относительно начала строки чтения, в CSS px. */
export type MoraBox = { left: number; right: number };

/** Видимые границы текста по вертикали относительно верха строки, в CSS px. */
export type InkBox = { top: number; bottom: number };

/** Кегль, при котором `padding` понимается буквально, в CSS px. */
const BASE_FONT = 24;

export type ContourLayout = {
  /** Отступ полотна за строку чтения по всем сторонам. */
  inset: number;
  width: number;
  height: number;
  /** Единый путь контура. */
  path: string;
  /** Вертикальная ось цветового перехода: от высокого тона к низкому. */
  gradient: { from: number; to: number; high: string; low: string };
  /** Участки одного тона в порядке чтения. */
  runs: { tone: Tone; first: number; last: number }[];
  /** Толщина линии; ноль означает, что контур не рисуется. */
  stroke: number;
  /** Верхний и нижний уровень линии в координатах полотна. */
  highY: number;
  lowY: number;
  /** Ширина строки чтения и обозначения продолжения после слова. */
  textWidth: number;
  tailWidth: number;
  /** Признак показанного известного продолжения после слова. */
  tail: boolean;
};

type Point = { x: number; y: number };

/** Доля средней ширины моры, которую занимает обозначение продолжения. */
const TAIL = 0.5;

const clamp = (value: number, low: number, high: number) => Math.min(high, Math.max(low, value));
const round = (value: number) => (Math.round(value * 100) / 100).toString();
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y) || 1;

/**
 * Свести соседние моры одного тона в непрерывные участки.
 *
 * Переходы располагаются на границах мор, поэтому участок — это непрерывный
 * набор мор, а не отдельная точка или колонка.
 */
export function contourRuns(tones: readonly Tone[]): { tone: Tone; first: number; last: number }[] {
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
  style: ContourStyle,
): ContourLayout | null {
  const { morae, tones, following } = input;
  if (morae.length === 0 || boxes.length !== morae.length) return null;
  if (tones.length !== morae.length) return null;
  if (tones.some((tone) => tone !== 'H' && tone !== 'L')) return null;
  if (!(ink.bottom > ink.top) || !(boxes[0].right > boxes[0].left)) return null;

  const levels = tones as Tone[];
  const stroke = clamp(style.width, 0, 8);
  const radius = clamp(style.radius, 0, 24);
  const padding = clamp(style.padding, 0, 32);

  const origin = boxes[0].left;
  const textWidth = Math.max(boxes[boxes.length - 1].right - origin, 1);
  const advance = textWidth / morae.length;
  const tailWidth = following ? advance * TAIL : 0;

  // Отступ отсчитывается от видимых границ глифов, а не от прямоугольника строки:
  // у японского шрифта метрики строки заметно выше чернил, и линия иначе липнет
  // к тексту. Значение `padding` задано в единицах базового кегля и растёт вместе
  // с чтением, поэтому зазор сохраняет пропорцию при любом масштабе.
  const inkHeight = ink.bottom - ink.top;
  const gap = padding * (inkHeight / BASE_FONT);
  const inset = gap + stroke / 2;
  const width = textWidth + tailWidth + inset * 2;
  const height = inkHeight + inset * 2;
  const highY = stroke / 2;
  const lowY = height - stroke / 2;
  const level = (tone: Tone) => (tone === 'H' ? highY : lowY);
  const edge = (index: number) => boxes[index].left - origin + inset;

  const items: { tone: Tone; x1: number; x2: number }[] = contourRuns(levels).map((run) => ({
    tone: run.tone,
    x1: edge(run.first),
    x2: edge(run.last) + (boxes[run.last].right - boxes[run.last].left),
  }));
  // Известное продолжение показывается коротким участком после последней моры:
  // без него LHHH, LHHL и неизвестный тон выглядели бы одинаково. Неизвестный
  // тон не дорисовывается.
  if (following) {
    items.push({ tone: following, x1: textWidth + inset, x2: textWidth + inset + tailWidth });
  }

  // Одна непрерывная линия: горизонтальные участки соединены вертикальными
  // ступенями на границах мор, поэтому штрихи не накладываются и не расходятся.
  const points: Point[] = [];
  items.forEach((item, index) => {
    const y = level(item.tone);
    const previous = index > 0 ? items[index - 1] : null;
    if (previous) {
      points.push({ x: item.x1, y: level(previous.tone) }, { x: item.x1, y });
    } else {
      points.push({ x: item.x1, y });
    }
    points.push({ x: item.x2, y });
  });

  return {
    inset,
    width,
    height,
    path: polyline(points, radius),
    // Цвет участков задаётся одной вертикальной осью: горизонтальный участок
    // получает цвет своего уровня, а сама ступень — согласованный переход между
    // цветами. Отдельные несогласованные обводки не появляются.
    gradient: { from: highY, to: lowY, high: style.highColor, low: style.lowColor },
    runs: contourRuns(levels),
    stroke: stroke > 0.01 ? stroke : 0,
    highY,
    lowY,
    textWidth,
    tailWidth,
    tail: Boolean(following),
  };
}

/**
 * Собрать путь по точкам, скругляя только повороты.
 *
 * Радиус каждого угла ограничен половиной прилегающих сегментов, поэтому
 * скругление не выходит за мору, не накладывает штрихи и не смещает ступень
 * при любых поддерживаемых значениях толщины и радиуса. Нулевой радиус даёт
 * прямоугольные повороты, как у референсов.
 */
function polyline(points: readonly Point[], radius: number): string {
  if (points.length < 2) return '';
  const parts = [`M ${round(points[0].x)} ${round(points[0].y)}`];
  for (let index = 1; index < points.length - 1; index += 1) {
    const current = points[index];
    const before = points[index - 1];
    const after = points[index + 1];
    const turns = Math.abs(before.x - current.x) > 0.01 && Math.abs(after.y - current.y) > 0.01;
    if (!turns) {
      parts.push(`L ${round(current.x)} ${round(current.y)}`);
      continue;
    }
    const limit = Math.min(radius, distance(current, before) / 2, distance(current, after) / 2);
    if (limit <= 0.01) {
      parts.push(`L ${round(current.x)} ${round(current.y)}`);
      continue;
    }
    const enter = towards(current, before, limit);
    const leave = towards(current, after, limit);
    parts.push(
      `L ${round(enter.x)} ${round(enter.y)}`,
      `Q ${round(current.x)} ${round(current.y)} ${round(leave.x)} ${round(leave.y)}`,
    );
  }
  const last = points[points.length - 1];
  parts.push(`L ${round(last.x)} ${round(last.y)}`);
  return parts.join(' ');
}

function towards(from: Point, to: Point, by: number): Point {
  const length = distance(from, to);
  return { x: from.x + ((to.x - from.x) / length) * by, y: from.y + ((to.y - from.y) / length) * by };
}

/** Доступное описание контура для экранных дикторов. */
export function describeContour(input: ContourInput): string {
  const tones = input.tones.map((tone) => (tone === null ? '—' : tone)).join(' ');
  const following = input.following === null
    ? 'неизвестен'
    : input.following === 'H' ? 'высокий' : 'низкий';
  return `Тоны мор: ${tones || '—'}. Тон после слова: ${following}.`;
}
