import { flushSync, mount, unmount } from 'svelte';
import PitchContour from '$lib/components/PitchContour.svelte';
import { displayRanges, type ContourInput, type ContourStyle } from '$lib/pitch/contour';
import './card-pitch.css';

type Payload = ContourInput & { style: ContourStyle };
const selector = '.anki-toolkit-pitch[data-atk-pitch]';

function effectiveStyle(root: HTMLElement, saved: ContourStyle): ContourStyle {
  const css = getComputedStyle(root);
  const read = (name: string) => css.getPropertyValue(`--atk-pitch-${name}`).trim();
  const color = (name: string, fallback: string) => {
    const value = read(name);
    return CSS.supports('color', value) && !/^(?:inherit|initial|unset|revert(?:-layer)?)$/i.test(value)
      ? value : fallback;
  };
  const number = (name: string, range: readonly [number, number], fallback: number, length = true) => {
    const value = read(name);
    const match = /^([+-]?(?:\d+(?:\.\d+)?|\.\d+))(px)?$/.exec(value);
    if (!match || Boolean(match[2]) !== length) return fallback;
    const numeric = Number(match[1]);
    return numeric >= range[0] && numeric <= range[1] ? numeric : fallback;
  };
  return {
    highColor: color('high-color', saved.highColor),
    lowColor: color('low-color', saved.lowColor),
    width: number('stroke-width', displayRanges.outline_width, saved.width),
    radius: number('corner-radius', displayRanges.corner_radius, saved.radius),
    padding: number('padding', displayRanges.padding, saved.padding),
    fontScale: number('font-scale', displayRanges.font_scale, saved.fontScale, false),
  };
}

function mountReading(root: HTMLElement) {
  const { style: saved, ...input } = JSON.parse(root.dataset.atkPitch!) as Payload;
  const fallback = [...root.childNodes];
  let style = $state(effectiveStyle(root, saved));
  let fontMetrics = $state('');
  const instance = mount(PitchContour, {
    target: root,
    props: {
      ...input,
      inheritedSize: true,
      get style() { return style; },
      get fontMetrics() { return fontMetrics; },
    },
  });
  flushSync();
  for (const node of fallback) node.remove();

  return {
    instance,
    update() {
      const next = effectiveStyle(root, saved);
      if (JSON.stringify(style) !== JSON.stringify(next)) style = next;
      const css = getComputedStyle(root);
      fontMetrics = JSON.stringify([
        css.font, css.letterSpacing, css.fontKerning, root.currentCSSZoom, window.devicePixelRatio,
      ]);
    },
  };
}

function start() {
  const container = document.getElementById('qa');
  if (!container) return;
  const qa = container;
  const mounted = new Map<HTMLElement, ReturnType<typeof mountReading>>();
  function refresh() {
    for (const [root, view] of mounted) {
      if (!qa.contains(root)) {
        mounted.delete(root);
        void unmount(view.instance);
      }
    }
    for (const root of qa.querySelectorAll<HTMLElement>(selector)) {
      try {
        const view = mounted.get(root) ?? mountReading(root);
        mounted.set(root, view);
        view.update();
      } catch (error) {
        console.error('Не удалось показать тональный контур карточки.', error);
      }
    }
  }
  const observer = new MutationObserver((changes) => {
    if (changes.some(({ target, type }) => !(target instanceof Element && target.closest(selector))
      || (type === 'attributes' && target instanceof Element && target.matches(selector)))) {
      refresh();
    }
  });
  observer.observe(qa, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
  observer.observe(document.head, { subtree: true, childList: true, characterData: true });
  observer.observe(document.body, { attributes: true, attributeFilter: ['class', 'style'] });
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class', 'style'] });
  qa.addEventListener('load', refresh, true);
  window.addEventListener('resize', refresh);
  refresh();
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, { once: true });
else start();
