import { inspectPitch } from './contour-cache';
import { displayRanges, type ContourStyle } from './contour';

const selector = '.anki-toolkit-pitch[data-atk-pitch]';

export function effectiveStyle(root: HTMLElement, saved: ContourStyle & { adaptive?: string[] }): ContourStyle {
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
  const local = number('font-scale', displayRanges.font_scale, 0, false);
  const scale = local || saved.fontScale;
  root.toggleAttribute('data-atk-manual', !!local || scale !== 1);
  const ratio = Math.min(1.5, Math.max(0.5, Number.parseFloat(css.fontSize) * scale / 30));
  const size = (key: 'width' | 'radius' | 'padding') =>
    saved.adaptive?.includes(key) ? saved[key] * ratio : saved[key];
  const resolved = {
    highColor: color('high-color', saved.highColor),
    lowColor: color('low-color', saved.lowColor),
    width: number('stroke-width', displayRanges.outline_width, size('width')),
    radius: number('corner-radius', displayRanges.corner_radius, size('radius')),
    padding: number('padding', displayRanges.padding, size('padding')),
    fontScale: scale,
  };
  return resolved;
}

export function start(mountReading: (root: HTMLElement) => { id: string; update(): void; destroy(): void }) {
  const container = document.getElementById('qa');
  if (!container) return;
  const qa = container;
  const mounted = new Map<HTMLElement, ReturnType<typeof mountReading>>();
  function refresh() {
    for (const [root, view] of mounted) {
      if (!qa.contains(root)) {
        mounted.delete(root);
        view.destroy();
        inspectPitch('unmount', null, view.id);
      }
    }
    for (const root of qa.querySelectorAll<HTMLElement>(selector)) {
      try {
        const view = mounted.get(root) ?? mountReading(root);
        inspectPitch(mounted.has(root) ? 'update' : 'mount', null, view.id);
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
