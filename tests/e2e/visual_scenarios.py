"""Действия пользователя, общие для Chromium и AnkiWebView."""

import json
from hashlib import sha256
from typing import Any, Protocol

SCENARIOS = {
    "appearance": "Оформление",
    "appearance-disabled": "Отключённый модуль и длинное чтение",
    "appearance-custom": "Цвета и крайние значения",
    "appearance-samples": "Характерные контуры",
    "appearance-rise": "Низкий → высокий",
    "appearance-sharp": "Прямые углы",
    "appearance-width": "Изменение только толщины",
    "appearance-padding": "Изменение только зазора",
    "appearance-scale": "Изменение только масштаба",
    "appearance-high": "Изменение только высокого цвета",
    "appearance-low": "Изменение только низкого цвета",
    "appearance-single": "Одна мора и известный следующий тон",
    "appearance-long": "Длинный активный контур при крайних настройках",
    "appearance-repeat": "Повтор собственного запроса",
    "appearance-edit": "Предпросмотр при точном вводе",
    "appearance-radius-tight": "Крупные моры и малый отступ",
    "appearance-contrast": "Малый контур с контрастными цветами",
    "style-words": "Общий стиль в списке слов",
    "style-editor-variants": "Общий стиль в редакторе",
    "style-analysis": "Общий стиль в проверке слов",
    "dictionaries": "Словари и сведения об источнике",
    "dictionaries-menu": "Меню действий словаря",
    "words": "Мои слова",
    "search-empty": "Поиск без результатов",
    "editor": "Незавершённый редактор",
    "editor-variants": "Независимые варианты контура",
    "analysis": "Найденный акцент",
    "analysis-invalid": "Неверный синтаксис",
    "analysis-missing": "Акцент отсутствует",
    "analysis-partial": "Часть акцентов найдена",
    "close": "Подтверждение закрытия",
    "about": "О дополнении",
}
NATIVE_SCENARIOS = {
    "card-front": "Лицевая сторона исходной карточки",
    "card-back": "Оборотная сторона исходной карточки",
    "file-dialog": "Системный диалог импорта",
}
ANALYSIS_CASES = {
    "analysis-invalid": ("語", "invalid_input", "raw"),
    "analysis-missing": ("ぬ{来客}", None, None),
    "analysis-partial": ("まゆげ,ぬ{眉毛}", "partial", "raw"),
}
PREVIEW_MISSING = "ぬ{来客}"


def request_sha256(scenario: str, configured: str) -> str:
    if scenario == "appearance-repeat":
        queries = (PREVIEW_MISSING, configured)
    elif scenario in {"analysis", "style-analysis"}:
        queries = (configured,)
    elif scenario in ANALYSIS_CASES:
        queries = (ANALYSIS_CASES[scenario][0],)
    else:
        queries = ()
    return sha256(json.dumps(queries).encode()).hexdigest()


class Surface(Protocol):
    def evaluate(self, expression: str) -> Any: ...
    def wait(self, expression: str) -> None: ...
    def click(self, selector: str) -> None: ...
    def fill(self, selector: str, value: str) -> None: ...


def literal(value: object) -> str:
    return json.dumps(value, ensure_ascii=True)


def element(selector: str) -> str:
    return f"document.querySelector({literal(selector)})"


def button(surface: Surface, label: str, scope: str = "button") -> None:
    code = (
        f"Array.from(document.querySelectorAll({literal(scope)})).find(e => "
        f"e.textContent.trim() === {literal(label)} && !e.disabled"
        " && e.getAttribute('aria-disabled') !== 'true' && e.getClientRects().length)"
    )
    surface.wait(f"Boolean({code})")
    surface.evaluate(f"({code}).click()")


def menu(surface: Surface, label: str) -> None:
    target = element(f'button[aria-label="{label}"]')
    surface.wait(f"Boolean({target}?.getClientRects().length && !{target}.disabled)")
    surface.evaluate(
        f"({target}.focus(), {target}.dispatchEvent(new KeyboardEvent("
        "'keydown', {key: 'Enter', bubbles: true, cancelable: true})))"
    )
    shown(surface, '[role="menu"]')


def shown(surface: Surface, selector: str) -> None:
    surface.wait(f"Boolean({element(selector)}?.getClientRects().length)")


def contains(surface: Surface, selector: str, text: str) -> None:
    surface.wait(f"{element(selector)}?.textContent.includes({literal(text)}) === true")


def choose(surface: Surface, label: str, option: str) -> None:
    """Открыть Select Bits UI и выбрать вариант.

    Bits UI активирует пункт по последовательности указателя: программный
    ``click()`` без координат выделение не меняет, поэтому событие отправляется
    с настоящими координатами пункта.
    """
    surface.click(f'button[aria-label="{label}"]')
    finder = (
        "Array.from(document.querySelectorAll('[data-slot=\"select-item\"]'))"
        f".find(e => e.textContent.trim() === {literal(option)})"
    )
    surface.wait(f"Boolean({finder})")
    surface.evaluate(
        f"(() => {{ const target = {finder};"
        " const box = target.getBoundingClientRect();"
        " const base = {bubbles: true, cancelable: true, pointerId: 1, pointerType: 'mouse',"
        " button: 0, clientX: box.left + 4, clientY: box.top + 4};"
        " target.dispatchEvent(new PointerEvent('pointerdown', base));"
        " target.dispatchEvent(new PointerEvent('pointerup', base));"
        " target.dispatchEvent(new MouseEvent('click', base)); })()"
    )
    surface.wait(
        "(Array.from(document.querySelectorAll('[data-slot=\"select-item\"]'))"
        f".find(e => e.textContent.trim() === {literal(option)})) === undefined"
    )


def write(surface: Surface, selector: str, value: str) -> None:
    """Записать значение в поле через нативный сеттер контрола."""
    surface.evaluate(
        "(() => { const field = document.querySelector(" + literal(selector) + ");"
        " const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
        f" setter.call(field, {literal(value)});"
        " field.dispatchEvent(new Event('input', { bubbles: true })); })()"
    )


def section(surface: Surface, name: str) -> None:
    surface.click(f'nav button[aria-label="{name}"]')
    contains(surface, "h1", name)


def draft(surface: Surface, term: str = "来客") -> None:
    section(surface, "Мои слова")
    button(surface, "Добавить слово")
    shown(surface, "form input[lang=ja]")
    surface.evaluate(
        "(() => { const fields = document.querySelectorAll('form input[lang=ja]');"
        " const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
        f" setter.call(fields[0], {literal(term)});"
        " fields[0].dispatchEvent(new Event('input', { bubbles: true }));"
        " setter.call(fields[1], 'きゃく');"
        " fields[1].dispatchEvent(new Event('input', { bubbles: true })); })()"
    )
    shown(surface, ".tone-point")


def analysis(
    surface: Surface,
    query: str,
    status: str | None = None,
    mode: str | None = None,
    *,
    readings: str = "",
) -> str:
    result = '[data-testid="analysis-result"]'
    section(surface, "Проверка слов")
    chosen = mode or ("raw" if "{" in query else "auto")
    # Программное нажатие подписи переключает скрытый переключатель режима.
    surface.click(f'label[data-mode="{chosen}"]')
    surface.wait(f"{element(f'label[data-mode="{chosen}"] input')}.checked")
    write(surface, "#analysis-input" if chosen == "raw" else "#analysis-term", query)
    if chosen == "single":
        write(surface, '[aria-label="Чтения через запятую"]', readings)
    button(surface, "Проверить")
    if status:
        surface.wait(f"{element(result)}?.dataset.status === {literal(status)}")
    else:
        surface.wait(f"Boolean({element(result)} && {element(result)}.dataset.status !== 'found')")
    return result


def assert_window_width(surface: Surface) -> None:
    widths = surface.evaluate(
        "[document.documentElement.scrollWidth, innerWidth,"
        " document.querySelector('main').scrollWidth, document.querySelector('main').clientWidth]"
    )
    root, viewport, content, available = widths
    assert root <= viewport, f"Переполнение страницы: {root} > {viewport}"
    assert content <= available, f"Переполнение main: {content} > {available}"


def frame_metrics(surface: Surface, *, japanese: bool = False) -> dict[str, Any]:
    result = surface.evaluate(r"""(() => {
      const dialog = document.querySelector('[role=alertdialog]');
      const glyph = [...document.querySelectorAll('main [lang=ja]')].find(node => {
        const box = node.getBoundingClientRect();
        return /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u.test(node.textContent)
          && box.width > 0 && box.height > 0;
      });
      let glyphs = false;
      if (glyph) {
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = 64;
        const context = canvas.getContext('2d');
        context.font = '32px ' + getComputedStyle(glyph).fontFamily;
        const raster = (text) => {
          context.clearRect(0, 0, 64, 64);
          context.fillText(text, 4, 44);
          return context.getImageData(0, 0, 64, 64).data.join('');
        };
        const kana = raster('あ'), kanji = raster('漢'), missing = raster('\u0378');
        glyphs = kana !== kanji && kana !== missing && kanji !== missing;
      }
      return {
        viewport: [innerWidth, innerHeight],
        dpr: devicePixelRatio,
        dpi: devicePixelRatio * 96,
        effective_theme: document.documentElement.dataset.theme,
        font: getComputedStyle(document.body).fontFamily,
        japanese_glyphs: glyphs,
        dialog_opacity: dialog ? getComputedStyle(dialog).opacity : null,
        dialog_background: dialog ? getComputedStyle(dialog).backgroundColor : null,
      };
    })()""")
    assert result["effective_theme"] in {"light", "dark"}, result
    assert not japanese or result["japanese_glyphs"], "Японский текст не отрисован."
    assert result["dialog_opacity"] in {None, "1"}, "Диалог ещё не отрисован полностью."
    assert not str(result["dialog_background"]).startswith("rgba("), "Фон диалога прозрачен."
    return result


def has_japanese(scenario: str) -> bool:
    return scenario.startswith(("appearance", "style-")) or scenario in {
        "analysis",
        "analysis-partial",
        "editor",
        "editor-variants",
        "words",
    }


def numeric(surface: Surface, label: str, value: str) -> None:
    surface.fill(f'input[aria-label="{label}, точное значение"]', value)


CUSTOM_COLORS = ("#ad416e", "#2759bd")


def custom_style(surface: Surface, *, extreme: bool = False) -> None:
    for label, color in zip(("Высокий тон", "Низкий тон"), CUSTOM_COLORS, strict=True):
        surface.fill(f'input[aria-label="HEX: {label}"]', color)
    for label, value in zip(
        ("Толщина", "Скругление", "Отступ", "Масштаб"),
        ("8", "24", "32", "300") if extreme else ("4", "12", "16", "125"),
        strict=True,
    ):
        numeric(surface, label, value)


def contour_metrics(surface: Surface, selector: str, tones: str) -> dict[str, Any]:
    """Проверить путь в координатах окна, сопоставив его с реальными ячейками мор."""
    metrics = surface.evaluate(
        r"""(({selector, tones}) => {
          const root = document.querySelector(selector);
          const path = root.querySelector('.contour-line path');
          const svg = path.ownerSVGElement;
          const ctm = path.getScreenCTM();
          const screen = (x, y) => new DOMPoint(x, y).matrixTransform(ctm);
          const paint = Number(path.getAttribute('stroke-width'));
          const bounds = path.getBBox();
          const top = screen(bounds.x, bounds.y).y;
          const bottom = screen(bounds.x, bounds.y + bounds.height).y;
          const cells = Array.from(root.querySelectorAll('[data-mora]'));
          const rects = cells.map(cell => cell.getBoundingClientRect());
          const transitions = rects.slice(1).flatMap((rect, i) =>
            tones[i] !== tones[i + 1] ? [rect.left] : []);
          const distances = transitions.map(() => Infinity);
          const levels = cells.map(() => Infinity);
          const start = path.getPointAtLength(0);
          const end = path.getPointAtLength(path.getTotalLength());
          const middle = (top + bottom) / 2;
          const toleranceY = Math.max(0.25, (bottom - top) / 6);
          for (let d = 0, length = path.getTotalLength(); d < length; d += 0.25) {
            const point = path.getPointAtLength(d);
            const { x, y } = screen(point.x, point.y);
            if (Math.abs(y - middle) < toleranceY) {
              for (const [i, edge] of transitions.entries()) {
                distances[i] = Math.min(distances[i], Math.abs(x - edge));
              }
            }
            for (const [i, rect] of rects.entries()) {
              const center = (rect.left + rect.right) / 2;
              const level = tones[i] === 'H' ? top : bottom;
              if (Math.abs(y - level) < 0.12) levels[i] = Math.min(levels[i], Math.abs(x - center));
            }
          }
          const canvas = svg.viewBox.baseVal;
          const stops = Array.from(svg.querySelectorAll('stop'), s =>
            s.getAttribute('stop-color'));
          const glyph = cells[0].querySelector('.contour-glyph');
          const turns = [...path.getAttribute('d').matchAll(/Q ([^MLQ]+)/g)]
            .map(([, coordinates]) => {
              const [x, y, endX, endY] = coordinates.trim().split(/\s+/).map(Number);
              return Math.hypot(endX - x, endY - y);
            });
          const alignment = cells.flatMap((cell, i) => {
            const control = cell.querySelector('.contour-mora-control')?.getBoundingClientRect();
            const rect = rects[i];
            const center = (rect.left + rect.right) / 2;
            return control ? [Math.abs((control.left + control.right) / 2 - center)] : [];
          });
          return {
            distances, levels, alignment, count: cells.length, paint, top, bottom, stops,
            id: svg.querySelector('linearGradient').id,
            reference: path.getAttribute('stroke'),
            width: canvas.width, shape: path.getAttribute('d'), turns,
            font: parseFloat(getComputedStyle(glyph).fontSize),
            readingHeight: glyph.getBoundingClientRect().height,
            beyondWord: screen(end.x, end.y).x - rects.at(-1).right,
            clipped: start.x - paint/2 < -0.02 || end.x + paint/2 > canvas.width + 0.02
              || bounds.y - paint/2 < -0.02
              || bounds.y + bounds.height + paint/2 > canvas.height + 0.02,
          };
        })("""
        + literal({"selector": selector, "tones": tones})
        + ")"
    )
    assert metrics["count"] == len(tones), metrics
    assert all(value is not None and value < 0.4 for value in metrics["distances"]), metrics
    # 0,25 px — шаг выборки вдоль пути, 0,4 px учитывает растровое выравнивание.
    assert all(value is not None and value < 0.4 for value in metrics["levels"]), metrics
    assert all(value < 0.4 for value in metrics["alignment"]), metrics
    assert not metrics["clipped"], metrics
    assert metrics["reference"] == f"url(#{metrics['id']})", metrics
    return metrics


def reveal(surface: Surface, selector: str) -> None:
    surface.evaluate(f"{element(selector)}?.scrollIntoView({{block: 'nearest'}})")


def perform(surface: Surface, scenario: str, theme: str, request: str) -> None:
    if scenario not in SCENARIOS:
        raise ValueError(f"Неизвестный сценарий: {scenario}")
    shown(surface, '[data-ready="true"]')
    choose(
        surface,
        "Тема оформления",
        {
            "inherit": "Как в Anki",
            "light": "Светлая",
            "dark": "Тёмная",
        }[theme],
    )
    if theme != "inherit":
        surface.wait(f"document.documentElement.dataset.theme === {literal(theme)}")
    styled = scenario.startswith("style-")
    if styled:
        custom_style(surface)
        scenario = scenario.removeprefix("style-")
    preview = '[data-testid="appearance-preview"] .contour'
    match scenario:
        case "appearance-disabled":
            choose(surface, "Пример предпросмотра", "国際空港")
            surface.click('button[aria-label="Тональный акцент"]')
            surface.wait("!document.querySelector('.contour-line')")
            shown(surface, ".contour-mora")
            surface.wait(f"""(() => {{
                const root = {element(preview)};
                const box = root.getBoundingClientRect();
                return root.firstElementChild.offsetHeight <= root.clientHeight + 1
                    && [...root.querySelectorAll('.contour-glyph')].every(glyph => {{
                        const ink = glyph.getBoundingClientRect();
                        return ink.top >= box.top - 1
                            && ink.bottom <= box.top + root.clientHeight + 1;
                    }});
            }})()""")
            reveal(surface, preview)
        case "appearance-repeat":
            choose(surface, "Пример предпросмотра", "Свой запрос")
            field = 'input[aria-label="Запрос для предпросмотра"]'
            for query, found in ((PREVIEW_MISSING, False), (request, True)):
                write(surface, field, query)
                button(surface, "Показать")
                if found:
                    shown(surface, ".contour-line path")
                else:
                    shown(surface, '[data-testid="appearance-preview"] [role="alert"]')
            shown(surface, field)
            reveal(surface, field)
        case (
            "appearance"
            | "appearance-samples"
            | "appearance-rise"
            | "appearance-single"
            | "appearance-long"
            | "appearance-high"
            | "appearance-low"
            | "appearance-sharp"
            | "appearance-width"
            | "appearance-padding"
            | "appearance-scale"
            | "appearance-custom"
            | "appearance-edit"
            | "appearance-radius-tight"
            | "appearance-contrast"
        ) as name:
            sample, tones = {
                "appearance-samples": ("物理学", "LHHLL"),
                "appearance-rise": ("星空", "LHHH"),
                "appearance-single": ("木", "H"),
                "appearance-long": ("国際空港", "LHHHHHLL"),
            }.get(name, ("眉毛", "HLL"))
            if sample != "眉毛":
                choose(surface, "Пример предпросмотра", sample)
            colors = {
                "appearance-high": ("Высокий тон", CUSTOM_COLORS[0]),
                "appearance-low": ("Низкий тон", CUSTOM_COLORS[1]),
            }
            if name in colors:
                label, color = colors[name]
                surface.fill(f'input[aria-label="HEX: {label}"]', color)
            fields = {
                "appearance-sharp": ("Скругление", "0"),
                "appearance-width": ("Толщина", "8"),
                "appearance-padding": ("Отступ", "32"),
                "appearance-scale": ("Масштаб", "300"),
            }
            if name in fields:
                numeric(surface, *fields[name])
            if name in {"appearance-custom", "appearance-long"}:
                custom_style(surface, extreme=True)
            if name == "appearance-contrast":
                surface.click('button[aria-label="Высокий тон: #a23864"]')
                surface.click('button[aria-label="Низкий тон: #2759bd"]')
                numeric(surface, "Масштаб", "50")
            if name == "appearance-radius-tight":
                numeric(surface, "Отступ", "0")
                numeric(surface, "Масштаб", "250")
                numeric(surface, "Скругление", "24")
            if name == "appearance-edit":
                numeric(surface, "Толщина", "4.125")
            shown(surface, ".contour-line path")
            if name in {"appearance-scale", "appearance-custom", "appearance-long"}:
                surface.evaluate(
                    "(document.activeElement?.blur(), document.querySelector('main').scrollTop = 0)"
                )
            if name == "appearance-long":
                assert surface.evaluate(f"""(() => {{
                    const scroller = {element(preview)};
                    const rect = scroller.getBoundingClientRect();
                    const morae = scroller.querySelectorAll('[data-mora]');
                    const start = morae[0].getBoundingClientRect().left;
                    scroller.scrollLeft = scroller.scrollWidth;
                    scroller.scrollTop = scroller.scrollHeight;
                    const reachable = morae[morae.length - 1].getBoundingClientRect().right
                        <= rect.left + scroller.clientWidth + 1;
                    const moved = scroller.scrollLeft > 0;
                    scroller.scrollLeft = scroller.scrollTop = 0;
                    return reachable && moved && start >= rect.left - 1;
                }})()""")
            surface.wait("!document.querySelector('[data-slot=select-content]')")
            contour_metrics(surface, preview, tones)
            if name != "appearance-edit":
                reveal(surface, preview)
        case "dictionaries" | "dictionaries-menu":
            section(surface, "Словари")
            shown(surface, ".source-row")
            if scenario == "dictionaries":
                surface.click(".source-details summary")
            else:
                target = element('.source-row button[aria-haspopup="menu"]')
                menu(surface, surface.evaluate(f"{target}.getAttribute('aria-label')"))
        case "words" | "search-empty":
            section(surface, "Мои слова")
            shown(surface, '[data-testid="word-count"]')
            if scenario == "search-empty":
                write(
                    surface,
                    'input[aria-label="Поиск по написанию или чтению"]',
                    "見つからない項目Q",
                )
                contains(surface, ".empty", "По этому запросу ничего не найдено")
                reveal(surface, ".empty")
            else:
                reveal(surface, "tbody tr")
        case "editor" | "editor-variants":
            draft(surface)
            surface.click('.tone-point[aria-label^="1. きゃ — высокий"]')
            if scenario == "editor":
                button(surface, "Сохранить запись")
                contains(surface, "[data-variant] .text-destructive", "Задайте тон")
            else:
                surface.click('.tone-point[aria-label^="2. く — низкий"]')
                button(surface, "Добавить вариант")
                surface.click(
                    '[data-variant]:nth-of-type(2) .tone-point[aria-label^="1. きゃ — низкий"]'
                )
                surface.click(
                    '[data-variant]:nth-of-type(2) .tone-point[aria-label^="2. く — высокий"]'
                )
                button(surface, "Высокий", "[data-variant]:nth-of-type(2) button")
        case "analysis" | "analysis-invalid" | "analysis-missing" | "analysis-partial":
            query, status, mode = ANALYSIS_CASES.get(scenario, (request, "found", None))
            result = analysis(surface, query, status, mode)
            reveal(surface, "[data-reading] .contour" if status == "found" else result)
        case "close":
            surface.click('button[aria-label="Тональный акцент"]')
            surface.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:closeRequested'))")
            shown(surface, '[role="alertdialog"]')
        case "about":
            section(surface, "О дополнении")
            reveal(surface, "main dd")
        case _:
            raise ValueError(f"Неизвестный сценарий: {scenario}")

    if styled:
        shown(surface, ".contour-line path")
        contours = surface.evaluate(
            """Array.from(document.querySelectorAll('.contour-line')).map(svg => ({
                 id: svg.querySelector('linearGradient').id,
                 colors: Array.from(svg.querySelectorAll('stop'), stop =>
                   stop.getAttribute('stop-color')),
                 width: Number(svg.querySelector('path').getAttribute('stroke-width')),
               }))"""
        )
        assert len({item["id"] for item in contours}) == len(contours)
        assert all(
            item["colors"] == list(CUSTOM_COLORS) and item["width"] == 4 for item in contours
        )
