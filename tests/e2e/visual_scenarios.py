"""Действия пользователя, общие для Chromium и AnkiWebView."""

import json
import re
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol
from zipfile import ZipFile, ZipInfo

from anki_toolkit.anki.localization import label as translated
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, INDEX_NAME

# Независимые ожидания контрольных точек. Они не выводятся из поставляемого
# каталога: иначе неверный перевод подтверждал бы сам себя.
EXPECTED = {
    "ru": {
        "speech": "Озвучка",
        "appearance": "Оформление",
        "dictionaries": "Словари",
        "tools": "Инструменты",
        "words": "Мои слова",
        "analysis": "Проверка слов",
        "about": "О дополнении",
        "closeTitle": "Закрыть окно?",
        "indexMissing": "Индекс отсутствует",
        "total": "Записей: {total}",
        "moraPitches": "Тоны мор: {tones}. Тон после слова: {following}.",
        "toneHigh": "высокий",
        "toneLow": "низкий",
        "toneUnknown": "неизвестен",
    },
    "en": {
        "speech": "Speech",
        "appearance": "Appearance",
        "dictionaries": "Dictionaries",
        "tools": "Tools",
        "words": "My Words",
        "analysis": "Word Analysis",
        "about": "About",
        "closeTitle": "Close window?",
        "indexMissing": "Index missing",
        "total": "Entries: {total}",
        "moraPitches": "Mora pitches: {tones}. Following pitch: {following}.",
        "toneHigh": "high",
        "toneLow": "low",
        "toneUnknown": "unknown",
    },
    "zh-Hans": {
        "speech": "语音",
        "appearance": "外观",
        "dictionaries": "词典",
        "tools": "工具",
        "words": "我的词条",
        "analysis": "词语分析",
        "about": "关于插件",
        "closeTitle": "关闭窗口？",
        "indexMissing": "缺少索引",
        "total": "共 {total} 条",
        "moraPitches": "各拍音高：{tones}。词后音高：{following}。",
        "toneHigh": "高",
        "toneLow": "低",
        "toneUnknown": "未知",
    },
}

ISOLATED_SCENARIOS = {
    "word-remove-long": "Подтверждение удаления длинной записи",
    "frequency": "Установленный частотный корпус",
    "dictionary-remove-long": "Подтверждение удаления словаря с длинным названием",
    "recover-user": "Недоступный индекс личного словаря",
    "words-error": "Отказ чтения личных записей",
}

SCENARIOS = {
    "speech": "Озвучка без настроек",
    "speech-new": "Новый профиль",
    "speech-offline": "Каталог при остановленном движке",
    "speech-storage": "Кэш без синтеза",
    "speech-deck-scan": "Сканирование аудио коллекции",
    "speech-export": "Настройки экспорта записей в Anki",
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
    "tools": "Проверка частотности",
    "frequency-rule": "Настройка частотности",
    "search-empty": "Поиск без результатов",
    "editor": "Незавершённый редактор",
    "editor-variants": "Независимые варианты контура",
    "analysis": "Найденный акцент",
    "analysis-invalid": "Неверный синтаксис",
    "analysis-missing": "Акцент отсутствует",
    "analysis-partial": "Часть акцентов найдена",
    "close": "Подтверждение закрытия",
    "about": "О дополнении",
    **ISOLATED_SCENARIOS,
}
REPORT_SCENARIOS = {"report-viewer": "Обозреватель отчёта"}
BROWSER_SCENARIOS = {
    "speech-stopped": "Остановленный движок",
    "speech-starting": "Запуск движка",
    "speech-unresponsive": "Движок не отвечает",
    "speech-external-long": "Редактирование длинного адреса",
    "speech-external-invalid": "Ошибочный адрес",
    "speech-external": "Внешнее подключение",
    "speech-error": "Ошибка подключения",
    "speech-diagnostics": "Диагностика и перезапуск",
    "speech-focus": "Клавиатурный фокус и наведение",
    "speech-sentence": "Предложение",
    "speech-playing": "Воспроизведение",
    "speech-waiting": "Ожидание синтеза",
    "speech-failed": "Ошибка подготовки записи",
    "speech-stale": "Изменённый текст",
    "speech-refreshed": "Обновлённый пример",
    "speech-processing": "Повторная обработка",
    "speech-rename": "Переименование профиля",
    "speech-signal": "Паузы и исходный сигнал",
    "speech-limits": "Граничные полосы",
    "speech-bypass": "Эквалайзер выключен",
    "speech-wav": "Выход WAV",
    "speech-catalog": "Несколько моделей",
    "speech-unused": "Удаление свободной модели",
    "speech-hub": "Лицензия AivisHub",
    "speech-file": "Локальный файл AIVMX",
    "speech-https": "Прямая ссылка",
    "speech-install": "Установка модели",
    "speech-installed": "Модель установлена",
    "speech-rejected": "Ошибка установки",
    "speech-cleared": "Кэш после очистки",
    "speech-pinned": "Занятые файлы сверх лимита",
    "speech-pruned": "Очистка до лимита",
    "speech-denied": "Ошибка очистки",
    "speech-ready": "Настроенный движок",
    "speech-settings": "Параметры подключения",
    "speech-path": "Путь к локальному движку в черновике",
    "speech-replace": "Подтверждение замены модели",
    "speech-restore": "Восстановление параметров профиля",
    "speech-metrics": "Измерения обработанного сигнала",
    "speech-budget": "Лимит и действия с кэшем",
    "speech-profile": "Обработанный сигнал",
    "speech-original": "Исходный сигнал",
    "speech-dsp": "Обработка и эквалайзер",
    "speech-output": "Компрессия и выходной формат",
    "speech-models": "Установленная модель",
    "speech-empty": "Нет моделей",
    "speech-add": "Добавление модели",
    "speech-delete-many": "Подтверждение удаления с несколькими профилями",
    "speech-delete-end": "Последние строки подтверждения удаления",
    "speech-delete": "Удаление модели",
    "speech-bulk-zero": "Пустая область",
    "speech-bulk-scan": "План генерации",
    "speech-bulk-generating": "Генерация аудио",
    "speech-bulk-generated": "Итог генерации",
    "speech-bulk-files": "Экспорт файлов",
    "speech-bulk-links": "Экспорт с заменой",
    "speech-bulk-confirm": "Подтверждение замены",
    "speech-bulk-copying": "Копирование в Anki",
    "speech-bulk-partial": "Остановленный экспорт",
    "speech-bulk-failure": "Ошибка экспорта",
    "speech-cache": "Постоянный кэш",
    "speech-clear": "Очистка кэша",
    "speech-draft": "Переход с черновиком",
    "progress": "Загрузка словаря с известным объёмом",
}
NATIVE_SCENARIOS = {
    "card-front": "Лицевая сторона исходной карточки",
    "card-back": "Оборотная сторона исходной карточки",
    "file-dialog": "Системный диалог импорта",
}
ANALYSIS_CASES = {
    "analysis-invalid": ("語", "invalid_input", "raw"),
    "analysis-missing": ("ぬ{来客}", ("not_found", "reading_mismatch"), "raw"),
    "analysis-partial": ("まゆげ,ぬ{眉毛}", "partial", "raw"),
}
PREVIEW_MISSING = "ぬ{来客}"


def prepare_isolated(scenario: str, data: Path) -> str:
    """Создать входы только для сценария, который требует особого состояния словаря."""
    service = DictionaryService(data)
    if scenario == "words-error":
        data.mkdir()
        content = b"invalid dictionary storage"
        (data / ARCHIVES_NAME).write_bytes(content)
        return sha256(content).hexdigest()
    if scenario == "frequency":
        file = data.with_suffix(".tsv")
        file.write_bytes("1\tjpn\t雪が降る。\n".encode())
        return service.import_archive(file, source_id="tatoeba-jpn").installation.archive.sha256
    if scenario == "dictionary-remove-long":
        file = data.with_suffix(".zip")
        with ZipFile(file, "w") as archive:
            archive.writestr(
                ZipInfo("index.json"),
                json.dumps(
                    {
                        "title": ("Длинное название словаря " * 90).strip(),
                        "format": 3,
                        "revision": "1",
                    }
                ),
            )
            archive.writestr(
                ZipInfo("term_meta_bank_1.json"),
                json.dumps([["語", "pitch", {"reading": "ご", "pitches": [{"position": 0}]}]]),
            )
        return service.import_archive(file).installation.archive.sha256
    service.save_user_entry("客", "あ" * 1025 if scenario == "word-remove-long" else "きゃく", (0,))
    digest = service.list()[0].archive.sha256
    if scenario == "recover-user":
        (data / INDEX_NAME).unlink()
    return digest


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


def ui(surface: Surface, key: str) -> str:
    return translated(key, surface.evaluate("document.documentElement.lang"))


def language(surface: Surface) -> str:
    code = surface.evaluate("document.documentElement.lang")
    assert code in EXPECTED, f"Неожиданная локаль интерфейса: {code!r}"
    return code


def oracle(surface: Surface, key: str, **params: object) -> str:
    """Ожидаемое значение из независимой таблицы, а не из каталога продукта."""
    text = EXPECTED[language(surface)][key]
    return text.format(**params) if params else text


def byte_unit(count: int, code: str) -> str:
    """Независимые правила формы единицы размера для проверки вывода."""
    if code == "zh-Hans":
        return "字节"
    if code == "en":
        return "byte" if count == 1 else "bytes"
    rest100, rest10 = count % 100, count % 10
    if rest10 == 1 and rest100 != 11:
        return "байт"
    if 2 <= rest10 <= 4 and not 12 <= rest100 <= 14:
        return "байта"
    return "байт"


def expected_contour_label(code: str, data: dict[str, Any]) -> str:
    """Доступная подпись контура по независимой таблице для заданной локали."""
    words = EXPECTED[code]
    following = data["following"]
    # Машинный контракт следующих тонов: H, L или None.
    name = {None: "toneUnknown", "H": "toneHigh", "L": "toneLow"}[following]
    return f"{''.join(data['morae'])}. " + words["moraPitches"].format(
        tones=" ".join(data["tones"]), following=words[name]
    )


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
    """Записать значение в поле через встроенный метод установки значения."""
    surface.evaluate(
        "(() => { const field = document.querySelector(" + literal(selector) + ");"
        " const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
        f" setter.call(field, {literal(value)});"
        " field.dispatchEvent(new Event('input', { bubbles: true })); })()"
    )


def section(surface: Surface, name: str) -> None:
    selector = f'nav button[data-section="{name}"]'
    expected = oracle(surface, name)
    assert surface.evaluate(f"{element(selector)}.getAttribute('aria-label')") == expected
    surface.click(selector)
    contains(surface, "h1", expected)


def archive_size_unit(surface: Surface) -> None:
    """Проверить единицу размера архива по независимым правилам локали."""
    text = surface.evaluate(
        "(() => {const rows = [...document.querySelectorAll('.source-details dd.tabular-nums')]"
        ".filter(node => node.textContent.includes('·'));"
        "return rows.length ? rows[0].textContent : null;})()"
    )
    assert text, "В сведениях об источнике нет размера архива."
    exact, _, unit = text.partition("·")[2].strip().partition(" ")
    count = int(re.sub(r"\D", "", exact))
    assert unit == byte_unit(count, language(surface)), (count, unit)


def draft(surface: Surface, term: str = "客") -> None:
    section(surface, "words")
    button(surface, ui(surface, "addWord"))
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
    status: str | tuple[str, ...],
    mode: str | None = None,
    *,
    readings: str = "",
) -> str:
    result = '[data-testid="analysis-result"]'
    section(surface, "analysis")
    chosen = mode or ("raw" if "{" in query else "auto")
    # Программное нажатие подписи переключает скрытый переключатель режима.
    surface.click(f'label[data-mode="{chosen}"]')
    surface.wait(f"{element(f'label[data-mode="{chosen}"] input')}.checked")
    write(surface, "#analysis-input" if chosen == "raw" else "#analysis-term", query)
    if chosen == "single":
        write(surface, "form input[lang=ja]:not(#analysis-term)", readings)
    button(surface, ui(surface, "check"))
    surface.wait(f"Boolean({element(result)}?.dataset.status)")
    actual = surface.evaluate(f"{element(result)}.dataset.status")
    expected = (status,) if isinstance(status, str) else status
    assert actual in expected, f"Статус анализа {actual!r}, ожидался один из {expected!r}."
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
        locale: document.documentElement.lang,
        effective_theme: document.documentElement.dataset.theme,
        font: getComputedStyle(document.body).fontFamily,
        japanese_glyphs: glyphs,
        result: {
          analysis_status: document.querySelector('[data-testid=analysis-result]')
            ?.dataset.status ?? null,
          entries: document.querySelector('[data-testid=word-count]')?.textContent.trim() ?? null,
          contour: [...document.querySelectorAll('main .atk-contour-line path')].slice(0, 1)
            .map(path => ({
              width: Number(path.getAttribute('stroke-width')),
              colors: [...path.ownerSVGElement.querySelectorAll('stop')]
                .map(stop => stop.getAttribute('stop-color')),
              shape: path.getAttribute('d'),
            }))[0] ?? null,
        },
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
        "word-remove-long",
    }


def numeric(surface: Surface, label: str, value: str) -> None:
    name = ui(surface, "exact").format(label=ui(surface, label))
    surface.fill(f'input[aria-label="{name}"]', value)


CUSTOM_COLORS = ("#ad416e", "#2759bd")


def custom_style(surface: Surface, *, extreme: bool = False) -> dict[str, str]:
    style = {}
    for label, color in zip(("highPitch", "lowPitch"), CUSTOM_COLORS, strict=True):
        surface.fill(f'input[aria-label="HEX: {ui(surface, label)}"]', color)
        style[label] = color
    for label, value in zip(
        ("width", "radius", "padding", "scale"),
        ("8", "24", "32", "300") if extreme else ("4", "12", "16", "125"),
        strict=True,
    ):
        numeric(surface, label, value)
        style[label] = value
    return style


def contour_metrics(surface: Surface, selector: str, tones: str) -> dict[str, Any]:
    """Проверить путь в координатах окна, сопоставив его с реальными ячейками мор."""
    metrics = surface.evaluate(
        r"""(({selector, tones}) => {
          const root = document.querySelector(selector);
          const path = root.querySelector('.atk-contour-line path');
          const svg = path.ownerSVGElement;
          const ctm = path.getScreenCTM();
          const screen = (x, y) => new DOMPoint(x, y).matrixTransform(ctm);
          const paint = Number.parseFloat(getComputedStyle(path).strokeWidth);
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
          const glyph = cells[0].querySelector('.atk-contour-glyph');
          const turns = [...path.getAttribute('d').matchAll(/Q ([^MLQ]+)/g)]
            .map(([, coordinates]) => {
              const [x, y, endX, endY] = coordinates.trim().split(/\s+/).map(Number);
              return Math.hypot(endX - x, endY - y);
            });
          const alignment = cells.flatMap((cell, i) => {
            const control = cell.querySelector('.atk-contour-mora-control')
              ?.getBoundingClientRect();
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


def check_contour_label(surface: Surface, selector: str) -> str:
    """Доступная подпись контура содержит независимо заданные слова локали."""
    label = surface.evaluate(
        f"{element(selector)}.querySelector('[role=\"img\"]')?.getAttribute('aria-label')"
    )
    assert label, f"У контура {selector} нет доступной подписи."
    words = EXPECTED[language(surface)]
    prefix = words["moraPitches"].partition("{")[0]
    assert prefix in label, (label, prefix)
    assert any(words[key] in label for key in ("toneHigh", "toneLow", "toneUnknown")), label
    return label


def reveal(surface: Surface, selector: str) -> None:
    surface.evaluate(f"{element(selector)}?.scrollIntoView({{block: 'nearest'}})")


def perform(surface: Surface, scenario: str, theme: str, request: str) -> dict[str, Any]:
    if scenario not in SCENARIOS:
        raise ValueError(f"Неизвестный сценарий: {scenario}")
    shown(surface, '[data-ready="true"]')
    assert surface.evaluate("!document.querySelector('.shell > header button')")
    if theme != "inherit":
        surface.wait(f"document.documentElement.dataset.theme === {literal(theme)}")
    requested: dict[str, Any] = {}
    settings: dict[str, str] = {}
    styled = scenario.startswith("style-")
    if styled:
        settings.update(custom_style(surface))
        scenario = scenario.removeprefix("style-")

    def set_number(label: str, value: str) -> None:
        numeric(surface, label, value)
        settings[label] = value

    def sample(value: str) -> None:
        choose(surface, ui(surface, "sample"), value)
        requested["sample"] = value

    preview = '[data-testid="appearance-preview"] .atk-contour'
    match scenario:
        case (
            "speech"
            | "speech-new"
            | "speech-offline"
            | "speech-storage"
            | "speech-export"
            | "speech-deck-scan"
        ):
            section(surface, "speech")
            shown(surface, "[data-configure]")
            surface.wait("!document.querySelector('.speech [role=status]')")
            if scenario == "speech-new":
                surface.click('[data-audio-tab="profiles"]')
                surface.click('[data-profile="spNew"]')
                surface.fill(".speech form input", "日本語")
                surface.click(".speech form button[type=submit]")
                shown(surface, "[data-listen]")
            elif scenario == "speech-offline":
                surface.click('[data-audio-tab="models"]')
                shown(surface, "[data-add]:disabled")
            elif scenario in ("speech-storage", "speech-export", "speech-deck-scan"):
                surface.click('[data-audio-tab="cache"]')
                shown(surface, ".speech section strong")
                if scenario == "speech-deck-scan":
                    shown(surface, "[data-bulk-scan]:enabled")
                    surface.click("[data-bulk-scan]")
                    shown(surface, "[data-bulk-summary]")
                    surface.evaluate("document.querySelector('[data-bulk]').scrollIntoView()")
                if scenario == "speech-export":
                    surface.click("[data-setup]")
                    shown(surface, "[data-copy]:enabled")
                    surface.click("[data-export] input")
                    surface.evaluate("document.querySelector('[data-export]').scrollIntoView()")
        case "appearance-disabled":
            sample("国際空港")
            surface.click('main button[role="switch"]')
            requested["pitch_accent"] = False
            surface.wait("!document.querySelector('.atk-contour-line')")
            shown(surface, ".atk-contour-mora")
            surface.wait(f"""(() => {{
                const root = {element(preview)};
                const box = root.getBoundingClientRect();
                return root.firstElementChild.offsetHeight <= root.clientHeight + 1
                    && [...root.querySelectorAll('.atk-contour-glyph')].every(glyph => {{
                        const ink = glyph.getBoundingClientRect();
                        return ink.top >= box.top - 1
                            && ink.bottom <= box.top + root.clientHeight + 1;
                    }});
            }})()""")
            reveal(surface, preview)
        case "appearance-repeat":
            sample(ui(surface, "custom"))
            field = ".preview input[lang=ja]"
            for query, found in ((PREVIEW_MISSING, False), (request, True)):
                write(surface, field, query)
                button(surface, ui(surface, "show"))
                if found:
                    shown(surface, ".atk-contour-line path")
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
            example, tones = {
                "appearance-samples": ("物理学", "LHHLL"),
                "appearance-rise": ("星空", "LHHH"),
                "appearance-single": ("木", "H"),
                "appearance-long": ("国際空港", "LHHHHHLL"),
            }.get(name, ("眉毛", "HLL"))
            if example != "眉毛":
                sample(example)
            colors = {
                "appearance-high": ("highPitch", CUSTOM_COLORS[0]),
                "appearance-low": ("lowPitch", CUSTOM_COLORS[1]),
            }
            if name in colors:
                label, color = colors[name]
                surface.fill(f'input[aria-label="HEX: {ui(surface, label)}"]', color)
                settings[label] = color
            fields = {
                "appearance-sharp": ("radius", "0"),
                "appearance-width": ("width", "8"),
                "appearance-padding": ("padding", "32"),
                "appearance-scale": ("scale", "300"),
            }
            if name in fields:
                set_number(*fields[name])
            if name in {"appearance-custom", "appearance-long"}:
                settings.update(custom_style(surface, extreme=True))
            if name == "appearance-contrast":
                surface.click(f'button[aria-label="{ui(surface, "highPitch")}: #a23864"]')
                surface.click(f'button[aria-label="{ui(surface, "lowPitch")}: #2759bd"]')
                settings.update({"highPitch": "#a23864", "lowPitch": "#2759bd"})
                set_number("scale", "50")
            if name == "appearance-radius-tight":
                set_number("padding", "0")
                set_number("scale", "250")
                set_number("radius", "24")
            if name == "appearance-edit":
                set_number("width", "4.125")
            shown(surface, ".atk-contour-line path")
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
            metrics = contour_metrics(surface, preview, tones)
            check_contour_label(surface, preview)
            if name == "appearance-edit":
                assert metrics["paint"] == 4.125, metrics
            if name != "appearance-edit":
                reveal(surface, preview)
        case "frequency":
            section(surface, "dictionaries")
            contains(surface, ".source-row", ui(surface, "frequency"))
            surface.click(".source-details summary")
            contains(surface, ".source-row", "tatoeba-jpn")
        case "dictionaries" | "dictionaries-menu":
            section(surface, "dictionaries")
            shown(surface, ".source-row")
            if scenario == "dictionaries":
                surface.click(".source-details summary")
                archive_size_unit(surface)
            else:
                target = element('.source-row button[aria-haspopup="menu"]')
                menu(surface, surface.evaluate(f"{target}.getAttribute('aria-label')"))
        case "recover-user":
            section(surface, "dictionaries")
            row = '.source-row:has([data-state="index_missing"])'
            contains(surface, row, oracle(surface, "indexMissing"))
            contains(surface, row, ui(surface, "userDictionary"))
            contains(surface, row, ui(surface, "repair"))
            reveal(surface, f"{row} button:last-of-type")
        case "dictionary-remove-long" | "word-remove-long":
            section(surface, "dictionaries" if scenario == "dictionary-remove-long" else "words")
            target = ".source-row" if scenario == "dictionary-remove-long" else "tbody tr"
            action = f'{target} button[aria-haspopup="menu"]'
            shown(surface, action)
            menu(surface, surface.evaluate(f"{element(action)}.getAttribute('aria-label')"))
            button(
                surface,
                ui(surface, "remove")
                if scenario == "dictionary-remove-long"
                else ui(surface, "removeEntry"),
                '[role="menuitem"]',
            )
            shown(surface, '[role="alertdialog"]')
            surface.wait("""(() => {
                const dialog = document.querySelector('[role=alertdialog]');
                const text = dialog.querySelector('[data-confirm-body]');
                const buttons = [...dialog.querySelectorAll('button')];
                return text.scrollHeight > text.clientHeight && buttons.every(button => {
                        const box = button.getBoundingClientRect();
                        return box.top >= 0 && box.bottom <= innerHeight;
                    });
            })()""")
        case "words-error":
            section(surface, "words")
            shown(surface, 'main [role="alert"]')
            contains(surface, 'main [role="alert"]', ui(surface, "refresh"))
            reveal(surface, 'main [role="alert"]')
        case "tools" | "frequency-rule":
            section(surface, "tools")
            shown(surface, "main section button:not(:disabled)")
            if scenario == "frequency-rule":
                button(surface, ui(surface, "addRule"))
                shown(surface, "[role=alertdialog] select")
                surface.evaluate("""(() => {
                    const deck = document.querySelector('[role=alertdialog] select');
                    deck.selectedIndex = 1;
                    deck.dispatchEvent(new Event('change', {bubbles: true}));
                    deck.focus();
                    return true;
                })()""")
        case "words" | "search-empty":
            section(surface, "words")
            shown(surface, '[data-testid="word-count"]')
            empty = surface.evaluate(f'{element("[data-testid=word-count]")}.dataset.total === "0"')
            if scenario == "search-empty":
                if empty:
                    raise ValueError("Для поиска без совпадений нужна хотя бы одна личная запись.")
                requested["search"] = "見つからない項目Q"
                write(
                    surface,
                    "main input",
                    requested["search"],
                )
                contains(surface, ".empty", ui(surface, "noMatches"))
                reveal(surface, ".empty")
            elif empty:
                if styled:
                    raise ValueError("Для проверки стиля списка нужна хотя бы одна личная запись.")
                contains(surface, "main", ui(surface, "empty"))
            else:
                shown(surface, "tbody tr [lang=ja]")
                reveal(surface, "tbody tr")
        case "editor" | "editor-variants":
            draft(surface)
            surface.click('.atk-contour-mora:nth-child(1) .tone-point[data-tone="H"]')
            if scenario == "editor":
                button(surface, ui(surface, "saveEntry"))
                contains(surface, "[data-variant] .text-destructive", ui(surface, "needPitch"))
            else:
                surface.click('.atk-contour-mora:nth-child(2) .tone-point[data-tone="L"]')
                button(surface, ui(surface, "addVariant"))
                surface.click(
                    "[data-variant]:nth-of-type(2) "
                    '.atk-contour-mora:nth-child(1) .tone-point[data-tone="L"]'
                )
                surface.click(
                    "[data-variant]:nth-of-type(2) "
                    '.atk-contour-mora:nth-child(2) .tone-point[data-tone="H"]'
                )
                button(surface, ui(surface, "high"), "[data-variant]:nth-of-type(2) button")
        case "analysis" | "analysis-invalid" | "analysis-missing" | "analysis-partial":
            query, status, mode = ANALYSIS_CASES.get(scenario, (request, "found", None))
            result = analysis(surface, query, status, mode)
            requested["analysis_mode"] = mode or ("raw" if "{" in query else "auto")
            reveal(surface, "[data-reading] .atk-contour" if status == "found" else result)
        case "close":
            surface.click('main button[role="switch"]')
            requested["pitch_accent_changed"] = True
            surface.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:closeRequested'))")
            shown(surface, '[role="alertdialog"]')
            contains(surface, '[role="alertdialog"]', oracle(surface, "closeTitle"))
        case "about":
            section(surface, "about")
            reveal(surface, "main dd")
        case _:
            raise ValueError(f"Неизвестный сценарий: {scenario}")

    if styled:
        shown(surface, ".atk-contour-line path")
        contours = surface.evaluate(
            """Array.from(document.querySelectorAll('.atk-contour-line')).map(svg => ({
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
    if settings:
        requested["settings"] = settings
    return requested
