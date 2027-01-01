import { flushSync, mount, unmount } from 'svelte';
import PitchContour from '$lib/components/PitchContour.svelte';
import { inspectPitch } from './lib/pitch/contour-cache';
import { effectiveStyle, start } from '$lib/pitch/card';
import type { ContourInput, ContourStyle } from '$lib/pitch/contour';
import './card-pitch.css';

type Payload = ContourInput & { style: ContourStyle; locale?: string };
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
  try {
    flushSync();
    for (const node of fallback) node.remove();
  } catch (error) {
    void unmount(instance);
    root.replaceChildren(...fallback);
    throw error;
  }

  return {
    id: instance.contourId,
    destroy() { void unmount(instance); },
    update() {
      const next = effectiveStyle(root, saved);
      inspectPitch('css', next, instance.contourId);
      if (JSON.stringify(style) !== JSON.stringify(next)) style = next;
      const css = getComputedStyle(root);
      fontMetrics = JSON.stringify([
        css.font, css.letterSpacing, css.fontKerning, root.currentCSSZoom, window.devicePixelRatio,
      ]);
    },
  };
}

// Шаблон может пересоздать HTML вопроса на ответе уже после обнаружения кнопок.
document.addEventListener('click', event => {
  if (!(event.target instanceof Element)) return;
  const button = event.target.closest<HTMLButtonElement>('button.atk-audio[data-atk-audio]');
  if (!button?.checkVisibility({opacityProperty:true, visibilityProperty:true})) return;
  if (event.detail) button.blur();
  const host = window as Window & { pycmd?: (command: string) => void };
  host.pycmd?.('atk-audio:' + button.dataset.atkAudio);
});

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => start(mountReading), { once: true });
else start(mountReading);
