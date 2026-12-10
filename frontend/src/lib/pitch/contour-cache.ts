import { contourLayout, type ContourInput, type ContourLayout, type GeometryStyle, type MoraBox } from './contour';

type Measurement = { boxes: MoraBox[]; top: number; bottom: number; lineHeight: number };

const glyphs = new Map<string, TextMetrics>();
const layouts = new Map<string, ContourLayout | null>();
let fontSet: FontFaceSet | undefined;

function reuse<T>(cache: Map<string, T>, key: string, limit: number, compute: () => T): T {
  const cached = cache.get(key);
  if (cached !== undefined) {
    cache.delete(key);
    cache.set(key, cached);
    return cached;
  }
  const value = compute();
  if (key.length <= 8192) {
    cache.set(key, value);
    if (cache.size > limit) cache.delete(cache.keys().next().value!);
  }
  return value;
}

function clearMeasurements() {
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

export function measureGlyph(canvas: CanvasRenderingContext2D, text: string, zoom: number): TextMetrics {
  if (document.fonts.status === 'loading') return canvas.measureText(text);
  const key = JSON.stringify([
    canvas.font, canvas.letterSpacing, canvas.fontKerning, window.devicePixelRatio, zoom, text,
  ]);
  return reuse(glyphs, key, 512, () => canvas.measureText(text));
}

export function measuredLayout(measured: Measurement, input: ContourInput, style: GeometryStyle) {
  const key = JSON.stringify([measured, input, style]);
  return reuse(layouts, key, 128, () => contourLayout(measured.boxes, measured, input, style));
}
