<script lang="ts">
  /**
   * Единственный владелец показа тонального контура.
   *
   * Компонент получает моры и тоны явно и не знает ни о странице настроек, ни о
   * глобальной теме приложения: цвет и кегль чтения наследуются из окружения.
   * Поэтому он же работает в окне конфигурации и в будущем карточном адаптере
   * без загрузки всей панели и без второй реализации геометрии.
   */
  import { onMount } from 'svelte';
  import {
    contourLayout,
    describeContour,
    type ContourStyle,
    type MoraBox,
    type Tone,
  } from '$lib/pitch/contour';

  // Уникальный идентификатор градиента: несколько контуров на странице не должны
  // ссылаться на определение друг друга.
  let sequence = 0;
  const gradientId = `pitch-contour-${(sequence += 1)}-${Math.random().toString(36).slice(2, 8)}`;

  let {
    morae,
    tones,
    following,
    style = {},
    size = 'normal',
    label,
    /** Модуль выключен: контур не рисуется, чтение остаётся. */
    enabled = true,
    interactive = false,
    onTone,
    class: className = '',
  }: {
    morae: readonly string[];
    tones: readonly (Tone | null)[];
    following: Tone | null;
    style?: Partial<ContourStyle>;
    size?: 'normal' | 'compact' | 'hero';
    /** Явная подпись для доступного имени; по умолчанию собирается из данных. */
    label?: string;
    enabled?: boolean;
    /** Режим редактора: у каждой моры доступны кнопки выбора тона. */
    interactive?: boolean;
    onTone?: (index: number, tone: Tone) => void;
    class?: string;
  } = $props();

  const compact = $derived(size === 'compact');
  const hero = $derived(size === 'hero');
  const resolved = $derived<ContourStyle>({
    highColor: style.highColor ?? 'var(--primary)',
    lowColor: style.lowColor ?? 'var(--muted-foreground)',
    width: style.width ?? (compact ? 2 : hero ? 4 : 3),
    radius: style.radius ?? (compact ? 4 : hero ? 8 : 6),
    padding: style.padding ?? (compact ? 6 : hero ? 14 : 10),
    fontScale: style.fontScale ?? 1,
  });
  const fontSize = $derived(
    Number(((compact ? 18 : hero ? 44 : 30) * resolved.fontScale).toFixed(2)),
  );

  let rowElement = $state<HTMLElement>();
  let boxes = $state<MoraBox[]>([]);
  let ink = $state({ top: 0, bottom: 0 });
  let observer: ResizeObserver | undefined;

  /**
   * Измерить реальные границы мор и видимые границы текста.
   *
   * Чернила глифов определяются через `TextMetrics`, а не через высоту строки:
   * у японского шрифта метрики строки заметно больше самого текста, и линия,
   * построенная по строке, липнет к глифам. Сравнение с прошлым измерением не
   * даёт наблюдателю вызывать сам себя.
   */
  function measure() {
    if (!rowElement) return;
    const nodes = Array.from(rowElement.querySelectorAll<HTMLElement>('[data-mora]'));
    if (nodes.length !== morae.length) return;
    const origin = nodes[0].getBoundingClientRect().left;
    const next = nodes.map((node) => {
      const rect = node.getBoundingClientRect();
      return { left: rect.left - origin, right: rect.right - origin };
    });
    const same = next.length === boxes.length
      && next.every((box, index) => Math.abs(box.left - boxes[index].left) < 0.5
        && Math.abs(box.right - boxes[index].right) < 0.5);
    if (!same) boxes = next;

    const row = rowElement.getBoundingClientRect();
    const canvas = document.createElement('canvas').getContext('2d');
    if (canvas) {
      canvas.font = `${fontSize}px ${getComputedStyle(rowElement).fontFamily}`;
      const metrics = canvas.measureText(morae.join(''));
      // Базовая линия единственной строки: полуторный интерлиньяж распределяет
      // свободное место поровну над и под шрифтовым прямоугольником.
      const em = metrics.fontBoundingBoxAscent + metrics.fontBoundingBoxDescent;
      const baseline = (row.height - em) / 2 + metrics.fontBoundingBoxAscent;
      const next = {
        top: baseline - metrics.actualBoundingBoxAscent,
        bottom: baseline + metrics.actualBoundingBoxDescent,
      };
      if (Math.abs(next.top - ink.top) > 0.5 || Math.abs(next.bottom - ink.bottom) > 0.5) {
        ink = next;
      }
    }
  }

  onMount(() => {
    measure();
    observer = new ResizeObserver(() => measure());
    if (rowElement) observer.observe(rowElement);
    void document.fonts?.ready.then(() => measure());
    return () => observer?.disconnect();
  });

  $effect(() => {
    void morae;
    void fontSize;
    queueMicrotask(measure);
  });

  const layout = $derived(
    contourLayout(boxes, ink, { morae, tones, following }, resolved),
  );
  // Выключенный модуль и нулевая толщина убирают линию, но не чтение.
  const stroke = $derived(enabled ? layout?.stroke ?? 0 : 0);
</script>

<div class="contour {className}" data-size={size}>
  <div
    class="contour-frame"
    style:padding={layout ? `${layout.inset}px` : '0'}
    style:padding-right={layout ? `${layout.inset + layout.tailWidth}px` : '0'}
    style:--contour-inset={layout ? `${layout.inset}px` : '0px'}
  >
    {#if layout && stroke > 0}
      <svg
        class="contour-line"
        width={layout.width}
        height={layout.height}
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        style:top={`${ink.top}px`}
        aria-hidden="true"
        focusable="false"
      >
        <defs>
          <linearGradient
            id={`${gradientId}`}
            gradientUnits="userSpaceOnUse"
            x1="0"
            y1={layout.gradient.from}
            x2="0"
            y2={layout.gradient.to}
          >
            <stop offset="0" stop-color={layout.gradient.high} />
            <stop offset="1" stop-color={layout.gradient.low} />
          </linearGradient>
        </defs>
        <path
          d={layout.path}
          fill="none"
          stroke={`url(#${gradientId})`}
          stroke-width={stroke}
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
    {/if}
    <div
      class="contour-row"
      bind:this={rowElement}
      style:font-size={`${fontSize}px`}
      style:line-height={`${Number((fontSize * 1.14).toFixed(2))}px`}
      role="img"
      aria-label={label ?? describeContour({ morae, tones, following })}
    >
      {#each morae as mora, index (index)}
        <span class="contour-mora" data-mora lang="ja">{mora}</span>
      {/each}
    </div>
  </div>
  {#if interactive && onTone}
    <div class="contour-controls" role="group" aria-label="Тон мор">
      <div class="contour-controls-row">
        {#each morae as mora, index (index)}
          <div
            class="contour-mora-control"
            style:width={boxes[index] ? `${boxes[index].right - boxes[index].left}px` : undefined}
          >
            <span class="sr-only">{index + 1}. {mora}</span>
            {#each [{ tone: 'H' as Tone, text: 'высокий' }, { tone: 'L' as Tone, text: 'низкий' }] as option}
              <button
                type="button"
                class="tone-point"
                data-tone={option.tone}
                class:active={tones[index] === option.tone}
                aria-label={`${index + 1}. ${mora} — ${option.text}`}
                aria-pressed={tones[index] === option.tone}
                onclick={() => onTone?.(index, option.tone)}
              >
                <span aria-hidden="true"></span>
              </button>
            {/each}
          </div>
        {/each}
      </div>
    </div>
  {/if}
</div>

<style>
  .contour {
    display: grid;
    justify-items: center;
    min-width: 0;
    max-width: 100%;
    color: inherit;
    /* Длинное чтение и крайний масштаб прокручиваются локально: значимая часть
       контура не обрезается, а соседние области сохраняют свою ширину. */
    overflow-x: auto;
    overflow-y: hidden;
    scrollbar-width: thin;
  }

  .contour-frame {
    position: relative;
    width: max-content;
    max-width: none;
    box-sizing: content-box;
  }

  .contour-line {
    position: absolute;
    left: calc(-1 * var(--contour-inset, 0px));
    top: 0;
    overflow: visible;
    pointer-events: none;
  }

  .contour-row {
    display: flex;
    align-items: center;
    justify-content: center;
    white-space: nowrap;
    letter-spacing: 0.01em;
  }

  .contour-mora {
    display: block;
    flex: none;
  }

  .contour-controls {
    margin-top: 10px;
    max-width: 100%;
    overflow-x: auto;
  }

  .contour-controls-row {
    display: flex;
    align-items: flex-start;
    justify-content: flex-start;
    min-width: max-content;
  }

  .contour-mora-control {
    display: grid;
    gap: 3px;
    flex: none;
    justify-items: center;
  }

  .tone-point {
    display: grid;
    place-items: center;
    width: min(30px, 100%);
    height: 22px;
    border: 1px solid var(--border);
    border-radius: 5px;
    background: var(--background);
    cursor: pointer;
    transition: border-color 120ms, background-color 120ms;
  }

  .tone-point span {
    width: 8px;
    height: 8px;
    border: 1px solid var(--input);
    border-radius: 50%;
    background: transparent;
  }

  .tone-point[data-tone='H'].active {
    border-color: var(--primary);
    background: color-mix(in oklab, var(--primary) 18%, transparent);
  }

  .tone-point[data-tone='L'].active {
    border-color: var(--muted-foreground);
    background: color-mix(in oklab, var(--muted-foreground) 18%, transparent);
  }

  .tone-point[data-tone='H'].active span {
    border-color: var(--primary);
    background: var(--primary);
  }

  .tone-point[data-tone='L'].active span {
    border-color: var(--muted-foreground);
    background: var(--muted-foreground);
  }

  .sr-only {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
</style>
