"""Снимок реального DOM и отдельный слой поверх измеренных координат."""

OBSERVE = """(() => {
  if (window.atkObservePitch) return;
  const events = [];
  const shows = new Map();
  window.atkEvents = events;
  window.atkObservePitch = (name, payload, instance) => {
    const data = payload ? JSON.parse(payload) : null;
    const show = instance && (shows.get(instance) || document.documentElement.dataset.toolkitShow);
    if (show) shows.set(instance,show);
    if (name === 'unmount') shows.delete(instance);
    if (events.length < 2048) events.push({name, data, instance, show, ms:performance.now()});
    else window.atkOverflow = true;
  };
  for (const kind of ['error','unhandledrejection'])
    window.addEventListener(kind, e =>
      window.atkObservePitch(kind,JSON.stringify(String(e.message || e.reason))));
  window.atkObservePitch('observe');
})()"""

GEOMETRY = """(() => {
  const rect = node => node.getBoundingClientRect().toJSON();
  const rows = document.querySelectorAll('.atk-contour-row:not([data-atk-line-hidden])');
  const contours = [...rows].map((row,index) => {
    const root = row.closest('[data-atk-pitch]') || row.parentElement;
    const svg = root.querySelector('.atk-contour-line');
    const glyphs = [...row.querySelectorAll('.atk-contour-glyph')].map(g => ({
      text:g.textContent, inkFont:getComputedStyle(g).font, fallback:null,
      cell:rect(g.parentElement), glyph:rect(g), baseline:rect(g.lastElementChild).top
    }));
    const instance = svg?.querySelector('linearGradient')?.id;
    const metric = window.atkEvents?.findLast(e =>
      e.instance === instance && e.name === 'measurement');
    return {index, instance, measurement:metric?.data,
      data:root.dataset.atkPitch ? JSON.parse(root.dataset.atkPitch) : null,
      stroke:svg?.querySelector('path')?.getAttribute('stroke-width'),
      row:rect(row), zoom:row.currentCSSZoom || 1, glyphs,
      available:root.parentElement.clientWidth, overflow:row.scrollWidth > row.clientWidth,
      svg:svg?.outerHTML, box:svg && rect(svg), path:svg?.querySelector('path')?.getAttribute('d')};
  });
  return {version:1,show_id:document.documentElement.dataset.toolkitShow,
    coordinates:'viewport-css-px',dpr:devicePixelRatio,
    viewport:[innerWidth,innerHeight],ms:performance.now(),fonts:document.fonts.status,
    text:document.getElementById('qa')?.innerText ?? '',
    events:window.atkEvents || [], truncated:!!window.atkOverflow,contours};
})()"""

OVERLAY = (
    """(() => {
  const data = """
    + GEOMETRY
    + """;
  const layer = document.createElement('canvas');
  layer.id='atk-inspection';
  layer.width=innerWidth*devicePixelRatio; layer.height=innerHeight*devicePixelRatio;
  layer.style.cssText='position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:2147483647';
  const ctx=layer.getContext('2d');
  ctx.scale(devicePixelRatio,devicePixelRatio);
  ctx.lineWidth=1;
  for (const item of data.contours) {
    for (const [i,g] of item.glyphs.entries()) {
      for (const [color,r] of [['#0099ff',g.cell],['#ff8800',g.glyph]]) {
        ctx.strokeStyle=color; ctx.strokeRect(r.x,r.y,r.width,r.height);
      }
      const ink = item.measurement?.boxes[i]?.ink;
      if (ink) {
        ctx.strokeStyle='#079a5c';
        ctx.strokeRect(item.row.left+ink.left*item.zoom,item.row.top+ink.top*item.zoom,
          (ink.right-ink.left)*item.zoom,(ink.bottom-ink.top)*item.zoom);
      }
      ctx.fillStyle='#ed2770';
      ctx.fillRect(g.glyph.x,g.baseline,g.glyph.width,1);
      const prev=item.glyphs[i-1];
      if (prev) {
        ctx.fillText((g.glyph.left-prev.glyph.right).toFixed(1),g.glyph.left,g.baseline+13);
        if (item.data && item.data.tones[i-1]!==item.data.tones[i])
          ctx.fillRect(g.cell.left,g.cell.top,1,g.cell.height);
      }
    }
  }
  document.body.append(layer);
})()"""
)


def check_geometry(geometry: dict) -> None:
    if geometry["truncated"]:
        raise ValueError("Усечён журнал WebView.")
    if any(e["name"] in {"error", "unhandledrejection"} for e in geometry["events"]):
        raise ValueError("Ошибка WebView.")
    instances = set()
    for item in geometry["contours"]:
        if (
            not item.get("path")
            or not item.get("measurement")
            or not item.get("instance")
            or item["instance"] in instances
            or not item["glyphs"]
            or len(item["measurement"]["boxes"]) != len(item["glyphs"])
            or item["box"]["width"] <= 0
            or item["box"]["height"] <= 0
        ):
            raise ValueError("Нет согласованных измерений и SVG контура.")
        instances.add(item["instance"])


class Messages:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.truncated = False

    def append(self, text: str) -> None:
        if len(self.lines) >= 128:
            self.truncated = True
            return
        self.truncated |= len(text) > 1024
        self.lines.append(text[:1024])
