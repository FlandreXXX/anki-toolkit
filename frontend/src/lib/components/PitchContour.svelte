<script lang="ts">
  import copy from '../../../../src/anki_toolkit/anki/contour.json';
  import { formatter } from '$lib/format';
  import { onMount, untrack } from 'svelte';
  import {
    CORNER_CLEARANCE,
    type ContourStyle,
    type MoraBox,
    type Tone,
  } from '$lib/pitch/contour';
  import { measureGlyph, measuredLayout, trackFonts } from '$lib/pitch/contour-cache';

  const gradientId = $props.id();
  export const contourId = gradientId;

  let {
    locale = document.documentElement.lang,
    morae,
    tones,
    following,
    style,
    size = 'normal',
    inheritedSize = false,
    fontMetrics,
    label,
    enabled = true,
    interactive = false,
    disabled = false,
    onTone,
    class: className = '',
  }: {
    locale?: string;
    morae: readonly string[];
    tones: readonly (Tone | null)[];
    following: Tone | null;
    style: ContourStyle;
    size?: 'normal' | 'compact' | 'hero';
    inheritedSize?: boolean;
    fontMetrics?: string;
    label?: string;
    enabled?: boolean;
    interactive?: boolean;
    disabled?: boolean;
    onTone?: (index: number, tone: Tone) => void;
    class?: string;
  } = $props();

  const format = $derived(formatter(locale));
  const options = $derived([
    { tone: 'H', text: format(copy.toneHigh) },
    { tone: 'L', text: format(copy.toneLow) },
  ] as const);
  const description = $derived(format(copy.contourDescription, {
    tones: tones.map((tone) => tone ?? '—').join(' ') || '—',
    following: format(following === null ? copy.toneUnknown : following === 'H' ? copy.toneHigh : copy.toneLow),
  }));

  const fontSize = $derived(inheritedSize
    ? `${style.fontScale}em`
    : `${({ compact: 18, normal: 30, hero: 44 })[size] * style.fontScale}px`);
  const width = $derived(style.width);
  const radius = $derived(style.radius);
  const padding = $derived(style.padding);
  const visible = $derived(enabled && width > 0
    && tones.length === morae.length && tones.every((tone) => tone === 'H' || tone === 'L'));

  let row = $state<HTMLElement>();
  let clientWidth = $state(0);
  let clientHeight = $state(0);
  let offsetWidth = $state(0);
  let offsetHeight = $state(0);
  const scrollsVertically = $derived(offsetHeight > clientHeight + 1);
  const scrollable = $derived(offsetWidth > clientWidth || scrollsVertically);
  let spacing = $state<number[]>([]);
  let measured = $state<{ boxes: MoraBox[]; top: number; bottom: number; lineHeight: number }>();
  let canvas: CanvasRenderingContext2D | null = null;
  let observer: ResizeObserver | undefined;
  let observed: HTMLElement[] = [];

  function measure() {
    if (!row || !canvas) return;
    const glyphs = Array.from(row.querySelectorAll<HTMLElement>('.atk-contour-glyph'));
    if (glyphs.some((node, index) => node !== observed[index]) || glyphs.length !== observed.length) {
      observer?.disconnect();
      observer?.observe(row);
      for (const glyph of glyphs) observer?.observe(glyph);
      observed = glyphs;
    }
    const rect = row.getBoundingClientRect();
    if (!glyphs.length || !rect.width || !rect.height) {
      measured = undefined;
      return;
    }
    const scale = row.currentCSSZoom ?? 1;
    const nextSpacing: number[] = [];
    const boxes: MoraBox[] = [];
    let top = Infinity;
    let bottom = -Infinity;
    let lineHeight = 0;
    for (const [index, glyph] of glyphs.entries()) {
      const css = getComputedStyle(glyph);
      canvas.font = `${css.fontStyle} ${css.fontWeight} ${css.fontSize} ${css.fontFamily}`;
      canvas.letterSpacing = css.letterSpacing === 'normal' ? '0px' : css.letterSpacing;
      canvas.fontKerning = css.fontKerning as CanvasFontKerning;
      const ink = measureGlyph(canvas, morae[index], scale, gradientId);
      const glyphRect = glyph.getBoundingClientRect();
      // Маркер нулевого размера стоит на базовой линии моры.
      const baseline = (glyph.lastElementChild!.getBoundingClientRect().top - rect.top) / scale;
      const start = (glyphRect.left - rect.left) / scale;
      const bounds = {
        left: start - ink.actualBoundingBoxLeft,
        right: start + ink.actualBoundingBoxRight,
        top: baseline - ink.actualBoundingBoxAscent,
        bottom: baseline + ink.actualBoundingBoxDescent,
      };
      top = Math.min(top, bounds.top);
      bottom = Math.max(bottom, bounds.bottom);
      lineHeight = Math.max(lineHeight, (glyphRect.bottom - rect.top) / scale);

      const cell = glyph.parentElement!.getBoundingClientRect();
      boxes.push({
        left: (cell.left - rect.left) / scale, right: (cell.right - rect.left) / scale, ink: bounds,
      });
      const clearance = width / 2 + CORNER_CLEARANCE + 0.25;
      const before = index > 0 && tones[index - 1] !== tones[index];
      const next = index + 1 === morae.length ? following : tones[index + 1];
      const after = next !== null && next !== tones[index];
      nextSpacing.push(Math.ceil(Math.max(0,
        (before && visible ? clearance : 0) + ink.actualBoundingBoxLeft,
        (after && visible ? clearance : 0) + ink.actualBoundingBoxRight - glyphRect.width / scale,
      )));
    }

    if (JSON.stringify(nextSpacing) !== JSON.stringify(spacing)) {
      spacing = nextSpacing;
      measured = undefined;
      return;
    }
    const result = { boxes, top, bottom, lineHeight };
    if (JSON.stringify(measured) !== JSON.stringify(result)) measured = result;
  }

  onMount(() => {
    const element = document.createElement('canvas');
    element.lang = 'ja';
    canvas = element.getContext('2d');
    observer = new ResizeObserver(measure);
    trackFonts();
    document.fonts.addEventListener('loadingdone', measure);
    document.fonts.addEventListener('loadingerror', measure);
    window.addEventListener('resize', measure);
    measure();
    return () => {
      observer?.disconnect();
      document.fonts.removeEventListener('loadingdone', measure);
      document.fonts.removeEventListener('loadingerror', measure);
      window.removeEventListener('resize', measure);
    };
  });

  $effect(() => {
    void row;
    void morae.join();
    void tones.join();
    void following;
    void fontSize;
    void fontMetrics;
    void visible;
    void width;
    void spacing;
    untrack(measure);
  });

  const layout = $derived(visible && measured
    ? measuredLayout(measured, { morae, tones, following }, { width, radius, padding }, gradientId)
    : null);
  const top = $derived(layout && measured ? measured.top - layout.inkInset : 0);
  const above = $derived(Math.ceil(Math.max(0, -top)));
  const below = $derived(layout && measured ? Math.ceil(Math.max(0, top + layout.height - measured.lineHeight)) : 0);
</script>

<!-- svelte-ignore a11y_no_noninteractive_tabindex (Прокрутка длинного чтения с клавиатуры в WebEngine.) -->
<span class="atk-contour {className}" data-size={size} data-scroll-y={scrollsVertically ? '' : undefined}
  role={scrollable ? 'region' : undefined}
  aria-label={scrollable ? format(copy.contourTitle) : undefined} tabindex={scrollable ? 0 : undefined}
  bind:clientWidth bind:clientHeight>
  <span
    class="atk-contour-frame"
    bind:offsetWidth bind:offsetHeight
    style:padding-top={`${above}px`}
    style:padding-inline-start={`${layout?.inset ?? 0}px`}
    style:padding-inline-end={`${layout ? layout.inset + layout.tailWidth : 0}px`}
    style:padding-bottom={interactive ? undefined : `${below}px`}
  >
    {#if layout}
      <svg
        class="atk-contour-line"
        width={layout.width}
        height={layout.height}
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        style:top={`${above + top}px`}
        aria-hidden="true"
        focusable="false"
      >
        <defs>
          <linearGradient id={gradientId} gradientUnits="userSpaceOnUse"
            x1="0" y1={layout.gradient.from} x2="0" y2={layout.gradient.to}>
            <stop offset="0" stop-color={style.highColor} />
            <stop offset="1" stop-color={style.lowColor} />
          </linearGradient>
        </defs>
        <path
          d={layout.path}
          fill="none"
          stroke={`url(#${gradientId})`}
          stroke-width={layout.stroke}
          stroke-linecap="round"
          stroke-linejoin="round"
        />
      </svg>
    {/if}
    <span
      class="atk-contour-row"
      data-atk-line-hidden={visible ? undefined : ''}
      bind:this={row}
      style:--reading-size={fontSize}
      style:--controls-gap={`${below + 8}px`}
      style:--high-tone={style.highColor}
      style:--low-tone={style.lowColor}
      role={interactive ? 'group' : 'img'}
      aria-label={`${label ?? morae.join('')}. ${description}`}
    >
      {#each morae as mora, index (index)}
        <span class="atk-contour-mora" data-mora style:padding-inline={`${spacing[index] ?? 0}px`}>
          <span class="atk-contour-glyph" lang="ja">{mora}<span class="atk-baseline" aria-hidden="true"></span></span>
          {#if interactive && onTone}
            <span class="atk-contour-mora-control" role="group" aria-label={format(copy.moraLabel, { number: index + 1, mora })}>
              {#each options as option (option.tone)}
                <button
                  type="button"
                  class="tone-point"
                  data-tone={option.tone}
                  aria-label={`${index + 1}. ${mora} — ${option.text}`}
                  aria-pressed={tones[index] === option.tone}
                  {disabled}
                  onclick={() => onTone?.(index, option.tone)}
                >{option.tone}</button>
              {/each}
            </span>
          {/if}
        </span>
      {/each}
    </span>
  </span>
</span>

<style>
  .atk-contour {
    display: block;
    min-width: 0;
    max-width: 100%;
    overflow-x: auto;
    overflow-y: var(--contour-overflow-y, hidden);
    scrollbar-width: thin;
  }

  .atk-contour:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: -2px;
  }

  .atk-contour-frame {
    display: block;
    position: relative;
    width: max-content;
    margin-inline: auto;
  }

  .atk-contour-line {
    position: absolute;
    left: 0;
    max-width: none;
    pointer-events: none;
  }

  .atk-contour-row {
    display: flex;
    width: max-content;
    white-space: nowrap;
  }

  .atk-contour-mora {
    display: grid;
    justify-items: center;
    align-content: start;
  }

  .atk-contour-glyph {
    font-size: var(--reading-size);
    line-height: 1.14;
  }

  .atk-baseline {
    display: inline-block;
    vertical-align: baseline;
    width: 0;
    height: 0;
  }

  .atk-contour-mora-control {
    display: grid;
    gap: 4px;
    justify-items: center;
    margin-block: var(--controls-gap) 3px;
    min-width: 32px;
  }

  .tone-point {
    display: grid;
    place-items: center;
    width: 26px;
    height: 26px;
    border: 1px solid var(--border);
    border-radius: 5px;
    color: var(--muted-foreground);
    background: var(--background);
    font-size: 12px;
    cursor: pointer;
  }

  .tone-point[data-tone='H'] { --tone: var(--high-tone); }
  .tone-point[data-tone='L'] { --tone: var(--low-tone); }

  .tone-point[aria-pressed='true'] {
    border-color: var(--tone);
    background: color-mix(in oklab, var(--tone) 22%, var(--background));
    color: var(--foreground);
    font-weight: 700;
  }

  .tone-point:focus-visible {
    outline: 2px solid var(--ring);
    outline-offset: 0;
  }
</style>
