import { contourLayout, type ContourInput, type ContourLayout, type GeometryStyle, type MoraBox } from './contour';

type Measurement = { boxes: MoraBox[]; top: number; bottom: number; lineHeight: number };

const glyphs = new Map<string, TextMetrics>();
const layouts = new Map<string, ContourLayout | null>();
let fontSet: FontFaceSet | undefined;

export function inspectPitch(event: string, value?: unknown, instance?: string) {
  try {
    const observe = (globalThis as { atkObservePitch?: (name: string, data: string, instance?: string) => void }).atkObservePitch;
    if (observe) observe(event, JSON.stringify(value ?? null), instance);
  } catch {
    // Ошибка наблюдателя не должна прерывать рендер.
  }
}

function reuse<T>(kind: 'glyph' | 'layout', cache: Map<string, T>, key: string, limit: number, compute: () => T, instance?: string): T {
  const cached = cache.get(key);
  if (cached !== undefined) {
    inspectPitch(`${kind}.hit`, null, instance);
    cache.delete(key);
    cache.set(key, cached);
    return cached;
  }
  inspectPitch(`${kind}.miss`, null, instance);
  const value = compute();
  if (key.length <= 8192) {
    cache.set(key, value);
    if (cache.size > limit) {
      cache.delete(cache.keys().next().value!);
      inspectPitch(`${kind}.evict`, null, instance);
    }
  }
  return value;
}

function clearMeasurements() {
  inspectPitch('font.invalidate');
  glyphs.clear();
  layouts.clear();
}

export function trackFonts() {
  if (!fontSet) {
    fontSet = document.fonts;
    fontSet.addEventListener('loadingdone', clearMeasurements);
    fontSet.addEventListener('loadingerror', clearMeasurements);
  }
}

export function measureGlyph(canvas: CanvasRenderingContext2D, text: string, zoom: number, instance?: string): TextMetrics {
  if (document.fonts.status === 'loading') return canvas.measureText(text);
  const key = JSON.stringify([
    canvas.font, canvas.letterSpacing, canvas.fontKerning, window.devicePixelRatio, zoom, text,
  ]);
  return reuse('glyph', glyphs, key, 512, () => canvas.measureText(text), instance);
}

export function measuredLayout(measured: Measurement, input: ContourInput, style: GeometryStyle, instance?: string) {
  const key = JSON.stringify([measured, input, style]);
  inspectPitch('measurement', measured, instance);
  inspectPitch('style', style, instance);
  const layout = reuse('layout', layouts, key, 128, () => contourLayout(measured.boxes, measured, input, style), instance);
  inspectPitch('geometry', layout, instance);
  return layout;
}
