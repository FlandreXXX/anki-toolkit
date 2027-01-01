"""Приёмка настоящего окна и захват видимой поверхности Qt на Xvfb."""

import json
import os
import platform
import subprocess
import sys
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from hashlib import file_digest, sha256
from importlib import import_module
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from typing import Any
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from anki_toolkit import Config, __version__
from anki_toolkit.anki.card_pitch import ASSET_NAMES
from anki_toolkit.anki.config_dialog import ConfigDialog
from anki_toolkit.anki.localization import host_locale, label, locale_for
from anki_toolkit.core.diagnostics import Trace, operation
from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.pitch_accent.reading import parse_input

from .visual_inspection import GEOMETRY, OBSERVE, OVERLAY, check_geometry
from .visual_scenarios import (
    ISOLATED_SCENARIOS,
    NATIVE_SCENARIOS,
    analysis,
    assert_window_width,
    button,
    contains,
    contour_metrics,
    draft,
    element,
    expected_contour_label,
    frame_metrics,
    has_japanese,
    literal,
    menu,
    numeric,
    perform,
    prepare_isolated,
    request_sha256,
    section,
    shown,
    ui,
    write,
)

_aqt = import_module("aqt")
_qt = import_module("aqt.qt")
_qtest = import_module("PyQt6.QtTest").QTest
_module = "anki_toolkit_config"


class QtSurface:
    def __init__(self, web: Any) -> None:
        self.web = web

    def evaluate(self, expression: str) -> Any:
        loop = _qt.QEventLoop()
        timer = _qt.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        result: list[Any] = []

        def receive(value: str | None) -> None:
            result.append(json.loads(value) if value is not None else None)
            loop.quit()

        self.web.evalWithCallback(
            f"JSON.stringify((()=>{{try{{return {{value:({expression})}};}}"
            "catch (error) {return {error:String(error)};}})())",
            receive,
        )
        if not result:
            timer.start(8000)
            loop.exec()
        timer.stop()
        assert result and result[0] is not None, f"WebView не ответил: {expression}"
        assert "error" not in result[0], result[0]
        return result[0].get("value")

    def wait(self, expression: str) -> None:
        deadline = perf_counter() + 15
        while not self.evaluate(expression):
            assert perf_counter() < deadline, (
                f"WebView не показал ожидаемое состояние: {expression}"
            )
            _qtest.qWait(5)

    def click(self, selector: str) -> None:
        target = element(selector)
        self.wait(f"Boolean({target}?.getClientRects().length && !{target}.disabled)")
        self.evaluate(f"({target}.focus(), {target}.click(), true)")

    def fill(self, selector: str, value: str) -> None:
        shown(self, selector)
        target = element(selector)
        self.evaluate(
            f"({target}.focus(), {target}.value = {literal(value)}, "
            f"{target}.dispatchEvent(new Event('input', {{bubbles:true}})))"
        )

    def frame_ready(self) -> None:
        self.wait("""!document.getAnimations().some(animation =>
            animation.playState === 'running'
            && Number.isFinite(animation.effect?.getComputedTiming().endTime))""")
        self.evaluate("""(
            window.toolkitFrameReady = false,
            document.fonts.ready.then(() => requestAnimationFrame(() =>
              requestAnimationFrame(() => {window.toolkitFrameReady = true;}))),
            true
        )""")
        self.wait("window.toolkitFrameReady === true")


def _hash(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _open(
    exercise: Callable[[QtSurface, Any, float], None],
    viewport: list[int],
    toolbar_frame: Path | None = None,
) -> None:
    manager = _aqt.mw.addonManager
    action = manager.configAction(_module)
    assert action is not None
    failure: list[str] = []
    completed = False
    started = perf_counter()
    previous = _qt.QApplication.activeModalWidget()
    timer = _qt.QTimer()

    def visible() -> None:
        nonlocal completed
        dialog = _qt.QApplication.activeModalWidget()
        if dialog is previous or not isinstance(dialog, ConfigDialog):
            return
        timer.stop()
        try:
            if toolbar_frame:
                action()
                if _qt.QApplication.activeModalWidget() is not dialog:
                    raise RuntimeError("Повторное открытие сменило активное окно конфигурации.")
            dialog.resize(*viewport)
            dialog.raise_()
            surface = QtSurface(dialog.web)
            shown(surface, "[data-ready]")
            surface.frame_ready()
            ready = perf_counter() - started
            if toolbar_frame:
                _exercise_theme(surface)
            exercise(surface, dialog, ready)
            if toolbar_frame:
                _reopen_keeps_draft(surface)
            completed = True
        except Exception:
            failure.append(traceback.format_exc())
        finally:
            if dialog.isVisible():
                dialog.done(0)

    if toolbar_frame:
        _aqt.mw.resize(max(_aqt.mw.width(), viewport[0]), _aqt.mw.height())
        toolbar = _aqt.mw.toolbar
        bar = QtSurface(toolbar.web)
        for attempt in range(2):
            bar.wait("""(() => {
                const link = document.querySelector('#anki-toolkit-config');
                const sync = document.querySelector('#sync-spinner')?.closest('a');
                return link && sync && link.textContent.trim() === 'Anki Toolkit'
                    && document.querySelectorAll('#anki-toolkit-config').length === 1
                    && sync.nextElementSibling === link
                    && sync.getBoundingClientRect().left >= 0
                    && link.getBoundingClientRect().right <= window.innerWidth
                    && link.getBoundingClientRect().left >= sync.getBoundingClientRect().right;
            })()""")
            assert callable(toolbar.link_handlers["anki-toolkit-config"])
            assert callable(toolbar.link_handlers["sync"])
            if attempt == 0:
                toolbar.draw()
        bar.frame_ready()
        _screenshot(_aqt.mw, toolbar_frame)

    timer.timeout.connect(visible)
    timer.start(20)
    try:
        if toolbar_frame:
            _aqt.mw.toolbar.web.eval("document.querySelector('#anki-toolkit-config').click()")
            deadline = perf_counter() + 15
            while not completed and not failure and perf_counter() < deadline:
                _qtest.qWait(20)
        else:
            action()
    finally:
        timer.stop()
    assert not failure, "\n".join(failure)
    assert completed, "Действие конфигурации не завершило сценарий в окне Anki Toolkit."


def _exercise_theme(surface: QtSurface) -> None:
    """Смена темы Anki при несохранённом черновике: настройки не теряются."""
    theme = import_module("aqt.theme")
    manager = _aqt.mw.addonManager
    pm = _aqt.mw.pm
    previous = pm.theme()
    stored = manager.getConfig(_module)
    saved_width = stored["display"]["outline_width"]
    dark = theme.theme_manager.night_mode
    name = ui(surface, "exact").format(label=ui(surface, "width"))
    field = f'input[aria-label="{name}"]'
    footer = "document.querySelector('.footer-note').textContent.trim()"
    numeric(surface, "width", "4.125")
    surface.wait(f"{footer} !== {literal(ui(surface, 'clean'))}")
    dirty = surface.evaluate(footer)
    palette = surface.evaluate("getComputedStyle(document.body).backgroundColor")
    assert abs(contour_metrics(surface, _PREVIEW, "HLL")["paint"] - 4.125) < 0.01
    try:
        pm.set_theme(theme.Theme.LIGHT if dark else theme.Theme.DARK)
        theme.theme_manager.apply_style()
        target = "light" if dark else "dark"
        surface.wait(f"document.documentElement.dataset.theme === {literal(target)}")
        assert surface.evaluate("getComputedStyle(document.body).backgroundColor") != palette
        assert surface.evaluate(f"document.querySelector({literal(field)}).value") == "4.125"
        assert surface.evaluate(footer) == dirty
        assert surface.evaluate("Boolean(document.querySelector('h1'))")
        assert manager.getConfig(_module)["display"]["outline_width"] == saved_width
        # Сохранение после смены темы применяет именно черновик.
        button(surface, ui(surface, "save"))
        surface.wait(f"{footer} === {literal(ui(surface, 'clean'))}")
        assert manager.getConfig(_module)["display"]["outline_width"] == 4.125
        # Отмена после смены темы возвращает сохранённое значение.
        numeric(surface, "width", "6")
        discard = ui(surface, "discard")
        surface.click(f'footer button[aria-label="{discard}"]')
        button(surface, discard, '[role="alertdialog"] button')
        surface.wait(f"document.querySelector({literal(field)}).value === '4.125'")
        assert manager.getConfig(_module)["display"]["outline_width"] == 4.125
    finally:
        pm.set_theme(previous)
        theme.theme_manager.apply_style()
        target = "dark" if dark else "light"
        surface.wait(f"document.documentElement.dataset.theme === {literal(target)}")
        # Возврат штатным сохранением: конфигурация Anki и снимок внутри Svelte
        # обновляются вместе, поэтому состояние снова становится чистым.
        clean = literal(ui(surface, "clean"))
        numeric(surface, "width", str(saved_width))
        if surface.evaluate(f"{footer} !== {clean}"):
            button(surface, ui(surface, "save"))
            surface.wait(f"{footer} === {clean}")
        assert manager.getConfig(_module) == stored
    surface.frame_ready()


def _reopen_keeps_draft(surface: QtSurface) -> None:
    """Обе точки входа поднимают то же окно и не трогают черновик."""
    manager = _aqt.mw.addonManager
    dialog = _qt.QApplication.activeModalWidget()
    assert isinstance(dialog, ConfigDialog)
    stored = manager.getConfig(_module)
    saved_width = stored["display"]["outline_width"]
    name = ui(surface, "exact").format(label=ui(surface, "width"))
    field = f'input[aria-label="{name}"]'
    footer = "document.querySelector('.footer-note').textContent.trim()"
    numeric(surface, "width", "5.5")
    surface.wait(f"document.querySelector({literal(field)}).value === '5.5'")
    dirty = surface.evaluate(footer)

    # Модальное окно Anki не пропускает второй пользовательский переход,
    # поэтому обе точки входа вызываются их настоящими обработчиками.
    for entry in (
        manager.configAction(_module),
        _aqt.mw.toolbar.link_handlers["anki-toolkit-config"],
    ):
        entry()
        _qtest.qWait(50)
        assert _qt.QApplication.activeModalWidget() is dialog
        assert (
            sum(
                isinstance(item, ConfigDialog) and item.isVisible()
                for item in _qt.QApplication.topLevelWidgets()
            )
            == 1
        )
        assert surface.evaluate(f"document.querySelector({literal(field)}).value") == "5.5"
        assert surface.evaluate(footer) == dirty
        assert manager.getConfig(_module) == stored
    numeric(surface, "width", str(saved_width))
    surface.wait(f"{footer} === {literal(ui(surface, 'clean'))}")


def _native_pixmap(widget: Any) -> Any:
    window = widget.windowHandle()
    assert window is not None
    screen = widget.screen()
    point = widget.mapToGlobal(_qt.QPoint(0, 0)) - screen.geometry().topLeft()
    return screen.grabWindow(0, point.x(), point.y(), widget.width(), widget.height())


def _screenshot(widget: Any, file: Path, surface: QtSurface | None = None) -> None:
    assert _qtest.qWaitForWindowExposed(widget, 5000)
    if surface is not None:
        # Кадр X11 должен действительно содержать свежий композитный слой WebEngine.
        surface.evaluate("""(() => {
            const marker = document.createElement('span');
            marker.id = 'toolkit-capture-marker';
            marker.style.cssText = 'position:fixed;left:2px;top:2px;width:10px;height:10px;' +
                'z-index:2147483647;background:#ef17ca;pointer-events:none';
            document.body.append(marker);
        })()""")
        offset = surface.web.mapTo(widget, _qt.QPoint(7, 7))
        _await_pixel(widget, offset, marked=True)
        surface.evaluate("document.getElementById('toolkit-capture-marker').remove()")
        _await_pixel(widget, offset, marked=False)
    pixmap = widget.grab() if isinstance(widget, _qt.QFileDialog) else _native_pixmap(widget)
    assert not pixmap.isNull(), f"Qt вернул пустой кадр: {file}"
    frame = pixmap.toImage()
    colors = {
        frame.pixel(x, y)
        for x in range(0, frame.width(), max(1, frame.width() // 28))
        for y in range(0, frame.height(), max(1, frame.height() // 28))
    }
    assert len(colors) > 2, f"В кадре нет отрисованной поверхности: {file}"
    assert pixmap.save(str(file))


def _await_pixel(widget: Any, offset: Any, *, marked: bool) -> None:
    deadline = perf_counter() + 5
    while True:
        frame = _native_pixmap(widget)
        scale = frame.devicePixelRatio()
        color = frame.toImage().pixelColor(round(offset.x() * scale), round(offset.y() * scale))
        if (color.name() == "#ef17ca") == marked:
            return
        assert perf_counter() < deadline, "Xvfb не показал отрисованный кадр WebEngine."
        _qtest.qWait(20)


def _file_dialog(surface: QtSurface, path: Path | None, frame: Path | None = None) -> dict:
    captured: dict[str, Any] = {}
    failures: list[str] = []
    timer = _qt.QTimer()

    def act() -> None:
        widget = _qt.QApplication.activeModalWidget()
        if not isinstance(widget, _qt.QFileDialog):
            return
        timer.stop()
        try:
            if frame:
                _screenshot(widget, frame)
            dpr = widget.devicePixelRatioF()
            captured.update(viewport=[widget.width(), widget.height()], dpr=dpr, dpi=dpr * 96)
            if path:
                filename = widget.findChild(_qt.QLineEdit, "fileNameEdit")
                if filename is None:
                    raise LookupError("В диалоге выбора файла нет поля fileNameEdit.")
                filename.setText(str(path))
                _qtest.keyClick(filename, _qt.Qt.Key.Key_Return)
            else:
                _qtest.keyClick(widget, _qt.Qt.Key.Key_Escape)
        except Exception:
            failures.append(traceback.format_exc())
            widget.reject()

    timer.timeout.connect(act)
    timer.start(20)
    try:
        button(surface, ui(surface, "importFile"))
        deadline = perf_counter() + 10
        while not captured and not failures and perf_counter() < deadline:
            _qtest.qWait(20)
        if path is None:
            surface.wait("!document.querySelector('.operation')")
    finally:
        timer.stop()
    if failures:
        raise RuntimeError("\n".join(failures))
    if not captured:
        raise RuntimeError("Нативный выбор файла не был показан.")
    return captured


def _composition(card: Any) -> str:
    template = card.template()
    values = [template["qfmt"], template["afmt"], card.note_type()["css"], card.note().items()]
    return sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def _inspect(
    widget: Any, file: Path, surface: QtSurface, name: str, show: str, request: str | None = None
) -> None:
    trace = active_trace.get()
    assert trace and show
    geometry = surface.evaluate(GEOMETRY)
    (file.parent / f"{name}-geometry.json").write_text(json.dumps(geometry), "utf-8")
    (file.parent / f"{name}.html").write_text(
        surface.evaluate("document.documentElement.outerHTML"), "utf-8"
    )
    assert geometry["show_id"] == show
    if name.removeprefix("style-") == "analysis":
        assert geometry["contours"], "Не найден контур результата анализа."
    check_geometry(geometry)
    trace.event(
        "frame",
        "capture",
        source="webview",
        file=file.name,
        sha256=_hash(file),
        show_id=show,
        request=request,
        geometry=f"{name}-geometry.json",
        count=len(geometry["contours"]),
    )
    for event in geometry["events"]:
        trace.event(
            "contour",
            "observe",
            source="webview",
            event=event,
            frame=file.name,
            show_id=event.get("show") or show,
        )
    if geometry["contours"]:
        surface.evaluate(OVERLAY)
        try:
            surface.frame_ready()
            _screenshot(widget, file.with_stem(name + "-overlay"), surface)
        finally:
            surface.evaluate("document.getElementById('atk-inspection')?.remove()")
    assert surface.evaluate("document.documentElement.dataset.toolkitShow") == show
    surface.evaluate("window.atkEvents.length=0")


def _capture_card(widget: Any, file: Path, surface: QtSurface) -> None:
    trace = active_trace.get()
    show = ""
    if trace:
        surface.frame_ready()
        show = surface.evaluate("document.documentElement.dataset.toolkitShow")
        latest = trace.show.get()
        assert latest and latest[1] == show, (file, show, latest and latest[1])
    _screenshot(widget, file, surface)
    if trace:
        _inspect(
            widget,
            file,
            surface,
            file.stem.rsplit("-", 1)[0] if file.stem.startswith("card-") else file.stem,
            show,
        )
    height, total = surface.evaluate("[innerHeight,document.scrollingElement.scrollHeight]")
    for top in range(0, total, height):
        if not top and not surface.evaluate("scrollY"):
            continue
        surface.evaluate(f"window.scrollTo({{top:{top},behavior:'instant'}})")
        surface.frame_ready()
        _screenshot(widget, file.with_stem(f"{file.stem}-{top}"), surface)
    surface.evaluate("window.scrollTo({top:0,behavior:'instant'})")


_PREVIEW = '[data-testid="appearance-preview"] .atk-contour'
_CONTOURS = """Array.from(document.querySelectorAll('#qa .anki-toolkit-pitch'), root => {
    const row = root.querySelector('.atk-contour-row');
    const svg = root.querySelector('.atk-contour-line');
    const path = svg?.querySelector('path');
    const css = row?.firstElementChild?.firstElementChild;
    return {
        text: row ? Array.from(row.querySelectorAll('.atk-contour-glyph'), g => g.textContent)
            .join('') : root.textContent,
        data: JSON.parse(root.dataset.atkPitch),
        label: row ? row.getAttribute('aria-label') : null,
        path: path?.getAttribute('d'),
        width: path?.getAttribute('stroke-width'),
        colors: Array.from(root.querySelectorAll('stop'), stop => stop.getAttribute('stop-color')),
        id: svg?.querySelector('linearGradient')?.id,
        font: css && getComputedStyle(css).font,
        box: svg && [svg.getBoundingClientRect().width, svg.getBoundingClientRect().height],
    };
})"""


def _pitch_metrics(surface: QtSurface, count: int) -> list[dict[str, Any]]:
    surface.wait(f"document.querySelectorAll('#qa .atk-contour-line path').length === {count}")
    surface.frame_ready()
    contours = surface.evaluate(_CONTOURS)
    assert len(contours) == count
    assert len({item["id"] for item in contours}) == count
    assert all(item["path"] and item["text"] == "".join(item["data"]["morae"]) for item in contours)
    # Доступная подпись сверяется с независимой таблицей, а не с каталогом.
    code = host_locale()
    for item in contours:
        assert item["data"]["locale"] == code
        assert item["label"] == expected_contour_label(code, item["data"]), item["label"]
    return contours


def _pitch_mutations(
    reviewer: Any, surface: QtSurface, query: str, viewport: list[int], expected: int
) -> dict[str, Any]:
    pair = parse_input(query)
    manager = _aqt.mw.addonManager
    before = manager.getConfig(_module)
    config = Config.from_mapping(before).to_mapping()
    with TemporaryDirectory() as work:
        directory = Path(work) / "dict"
        config["dictionaries"]["data_dir"] = str(directory)
        manager.writeConfig(_module, config)
        try:
            cached = reviewer.card.render_output()
            reviewer._showQuestion()
            surface.wait("document.documentElement.dataset.toolkitSide === 'reviewQuestion'")
            _pitch_metrics(surface, 0)
            module_file = import_module("anki_toolkit").__file__
            assert module_file is not None
            source = Path(module_file).resolve().parents[1]
            subprocess.run(
                [
                    "python",
                    "-m",
                    "anki_toolkit",
                    "dictionary",
                    "user",
                    "add",
                    pair.term,
                    pair.reading,
                    "--position",
                    "1",
                    "--data-dir",
                    str(directory),
                    "--json",
                ],
                env={**os.environ, "PYTHONPATH": str(source)},
                check=True,
                capture_output=True,
                timeout=20,
            )
            reviewer._showAnswer()
            surface.wait("document.documentElement.dataset.toolkitSide === 'reviewAnswer'")
            cli = _pitch_metrics(surface, expected)
            assert all(item["data"]["tones"][0] == "H" for item in cli)

            def edit(window: QtSurface, dialog: Any, _ready: float) -> None:
                analysis(window, query, "found")
                button(window, "Изменить мой вариант")
                window.click('.atk-contour-mora:first-child .tone-point[data-tone="L"]')
                button(window, "Сохранить запись")
                contains(window, '[data-testid="analysis-result"]', "Акцент найден")
                dialog.accept()

            _open(edit, viewport)
            reviewer._showQuestion()
            surface.wait("document.documentElement.dataset.toolkitSide === 'reviewQuestion'")
            reviewer._showAnswer()
            surface.wait("document.documentElement.dataset.toolkitSide === 'reviewAnswer'")
            gui = _pitch_metrics(surface, expected)
            assert all(item["data"]["tones"][0] == "L" for item in gui)
            assert reviewer.card.render_output() is cached
            return {"cli": cli, "gui": gui}
        finally:
            manager.writeConfig(_module, before)


_PREFIX = '<span hidden id="external-before">До</span>'
_SUFFIX = '<span hidden id="external-after">После</span>'


@contextmanager
def _external_html(note_id: int) -> Iterator[None]:
    hooks = import_module("anki.hooks")

    def surround(output: Any, context: Any) -> None:
        if context.note().id == note_id:
            output.question_text = _PREFIX + output.question_text + _SUFFIX
            output.answer_text = _PREFIX + output.answer_text + _SUFFIX

    hooks.card_did_render.append(surround)
    try:
        yield
    finally:
        hooks.card_did_render.remove(surround)


def _check_external_html(surface: QtSurface) -> None:
    assert surface.evaluate("""Array.from(document.querySelectorAll(
        '#qa #external-before, #qa #external-after'), node => node.outerHTML)""") == [
        _PREFIX.replace("hidden ", 'hidden="" '),
        _SUFFIX.replace("hidden ", 'hidden="" '),
    ]


def _position(surface: QtSurface, settings: dict[str, Any], side: str) -> list[dict[str, Any]]:
    front = side == "front"
    count = settings["pitch_front_count" if front else "pitch_count"]
    if settings["pitch_template"] == "Слова_V2":
        surface.wait("Boolean(document.querySelector('#qa .main-word'))")
        surface.wait(f"Boolean(document.querySelector('#qa #answer')) === {literal(not front)}")
    contours = _pitch_metrics(surface, count)
    _check_external_html(surface)
    selector = literal(settings["pitch_selector"])
    assert surface.evaluate(f"""(() => {{
        const qa = document.querySelector('#qa');
        const roots = [...qa.querySelectorAll('.anki-toolkit-pitch')];
        return roots.every(root => root.parentElement.matches({selector})
          && ({literal(settings["pitch_template"] != "Слова_V2")}
          || (root.parentElement.matches('.reading-box > .reading-content')
          && root.parentElement.previousElementSibling?.classList.contains('section-label')
          && root.parentElement.parentElement.nextElementSibling
            ?.classList.contains('section-container'))))
          && !qa.innerText.includes({literal(settings["source_query"])});
    }})()"""), "Нарушена позиция поля или остался видимый запрос."
    return contours


def _card_timings(note: Any, template: dict, name: str, query: str) -> dict:
    from anki_toolkit.anki import card_pitch

    timings = {}
    prepare = card_pitch._prepare
    elapsed = []

    def measure(output: Any, context: Any) -> None:
        start = perf_counter()
        prepare(output, context)
        elapsed.append(perf_counter() - start)

    field = "{{" + name + "}}"
    with patch.object(card_pitch, "_prepare", measure):
        for case, value, slots in (
            ("plain", "текст", 1),
            ("single", query, 1),
            ("repeat", query, 8),
            ("large", "あ" * 2048 + "{語}", 1),
        ):
            note[name] = value
            sample = dict(template, qfmt=field * slots, afmt="ответ")
            times = []
            elapsed.clear()
            for _ in range(12):
                start = perf_counter()
                card = note.ephemeral_card(0, custom_template=sample)
                html = _aqt.gui_hooks.card_will_show(card.question(), card, "clayoutQuestion")
                times.append(perf_counter() - start)
                if case in {"single", "repeat"}:
                    assert html.count("data-atk-pitch=") == slots
                else:
                    assert "data-atk-pitch=" not in html
            assert len(elapsed) == len(times)
            timings[case] = {"prepare_seconds": elapsed.copy(), "total_seconds": times}
    return timings


def _template_variants(col: Any, note: Any, template: dict, query: str) -> dict:
    legacy = "{{=<% %>=}}<b><%Произвольное%></b>"
    card = note.ephemeral_card(0, custom_template=dict(template, qfmt=legacy, afmt=legacy))
    cloze = next(model for model in col.models.all() if model["type"] == 1)
    deletion = col.new_note(cloze)
    text, extra = deletion.keys()[:2]
    deletion[text] = "{{c1::один}} {{c2::два}}"
    deletion[extra] = query
    fmt = "{{cloze:" + text + "}}<b>{{" + extra + "}}</b>"
    second = deletion.ephemeral_card(1, custom_template=dict(cloze["tmpls"][0], qfmt=fmt, afmt=fmt))
    question = import_module("anki.utils").strip_html(second.question())
    assert second.ord == 1 and "один" in question and "два" not in question, second.question()
    assert "два" in second.answer()
    counts = {}
    for kind, sample in (("legacy", card), ("cloze", second)):
        for side, raw in (("Question", sample.question()), ("Answer", sample.answer())):
            shown = _aqt.gui_hooks.card_will_show(raw, sample, "clayout" + side)
            assert raw.count(f"<b>{query}</b>") == 1, raw
            assert shown.count("data-atk-pitch=") == 1 and query not in shown, shown
            prefix, suffix = raw.split(query)
            assert shown.startswith(prefix + '<span class="anki-toolkit-pitch"')
            assert shown.endswith("</span>" + suffix)
            counts[kind + side] = 1
    assert deletion[extra] == query and deletion[text] == "{{c1::один}} {{c2::два}}"
    return counts


def _typed_fixture(surface: QtSurface, reports: Path, query: str) -> dict:
    mw = _aqt.mw
    reviewer = mw.reviewer
    original = reviewer.card
    models = mw.col.models
    model = models.new("Ввод ответа Toolkit")
    for name in ("Ответ", "Ударение"):
        models.add_field(model, models.new_field(name))
    template = models.new_template("Ввод")
    template["qfmt"] = "<p>Вопрос</p>{{Ударение}}{{type:Ответ}}"
    template["afmt"] = "{{FrontSide}}\n<hr id=answer>\n{{Ударение}}<p>Конец</p>"
    models.add_template(model, template)
    models.add(model)
    result = {}
    try:
        note = mw.col.new_note(model)
        note["Ответ"], note["Ударение"] = "test", query
        mw.col.add_note(note, original.did)
        card = note.cards()[0]
        reviewer.card = card
        reviewer._v3.states = mw.col._backend.get_scheduling_states(card.id)
        card.start_timer()
        before = _composition(card)
        with _external_html(note.id):
            for case, value in (("typed", "test"), ("empty", "")):
                reviewer._showQuestion()
                surface.wait("!!document.querySelector('#qa input#typeans')")
                _pitch_metrics(surface, 1)
                _check_external_html(surface)
                _capture_card(mw, reports / f"pitch-{case}-question.png", surface)
                surface.evaluate(f"document.querySelector('#typeans').value = {literal(value)}")
                reviewer._getTypedAnswer()
                surface.wait("!!document.querySelector('#qa hr#answer')")
                result[case] = _pitch_metrics(surface, 2)
                _check_external_html(surface)
                assert reviewer.typedAnswer == value
                assert surface.evaluate("""(() => {
                    const qa = document.querySelector('#qa');
                    const hr = qa.querySelector('hr#answer');
                    const [front, pitch] = qa.querySelectorAll('.anki-toolkit-pitch');
                    return qa.querySelectorAll('#answer').length === 1 &&
                        qa.querySelectorAll('#typeans').length === 1 &&
                        hr.previousElementSibling === front &&
                        front.previousElementSibling.textContent === 'Вопрос' &&
                        hr.nextElementSibling.querySelector('#typeans')
                            .textContent.includes('test') &&
                        hr.nextElementSibling.nextElementSibling === pitch &&
                        pitch.nextElementSibling.textContent === 'Конец';
                })()""")
                assert not surface.evaluate(
                    f"document.querySelector('#qa').innerText.includes({literal(query)})"
                )
                _capture_card(mw, reports / f"pitch-{case}.png", surface)
        assert before == _composition(mw.col.get_card(card.id))
        assert mw.col.get_note(note.id).fields == ["test", query]
        assert card.template()["afmt"] == template["afmt"]
        return result
    finally:
        reviewer.card = original
        reviewer._v3.states = mw.col._backend.get_scheduling_states(original.id)
        models.remove(model["id"])
        assert models.get(model["id"]) is None


def _audio_fixture(
    surface: QtSurface, reports: Path, model: dict, template: dict, field: str, another: str
) -> None:
    mw = _aqt.mw
    reviewer = mw.reviewer
    original = reviewer.card
    note = mw.col.new_note(model)
    note.fields[:2] = [
        "眉毛 まゆげ{眉毛}_audio [sound:sample.wav]",
        "[もう少し待ってください。]_audio",
    ]
    before = note.fields.copy()
    sample = dict(template, qfmt=field, afmt="{{FrontSide}}<hr>" + another)
    try:
        reviewer.card = note.ephemeral_card(0, custom_template=sample)
        reviewer.card.start_timer()
        reviewer._showQuestion()
        surface.wait("!!document.querySelector('#qa button.atk-audio[data-state=error]')")
        locale = host_locale()
        expected = label("audio.errorTitle", locale).format(
            reason=label("audioStyleMissing", locale).rstrip(".。"),
            text=label("audio.error", locale),
        )
        assert surface.evaluate(
            f"""Array.from(document.querySelectorAll('#qa button.atk-audio')).every(b => {{
                const box = b.getBoundingClientRect();
                return b.dataset.state === 'error' && b.title === {json.dumps(expected)}
                    && b.getAttribute('aria-label') === b.title
                    && b.matches('button.replay-button.atk-audio')
                    && !b.querySelector('svg')
                    && !!b.querySelector('template').content.querySelector('svg.playImage circle')
                    && !!b.querySelector('template').content.querySelector('svg.playImage path')
                    && getComputedStyle(b,'::before').content !== 'none'
                    && getComputedStyle(b).cursor !== 'progress'
                    && Math.round(box.width) === 40 && Math.round(box.height) === 40;
            }})"""
        ), "Ошибка карточной кнопки должна быть ровно про отсутствующий профиль/голос"
        assert surface.evaluate("document.querySelectorAll('#qa .replay-button').length") == 2
        assert (
            surface.evaluate("document.querySelectorAll('#qa a.replay-button.soundLink').length")
            == 1
        )
        reviewer._showAnswer()
        surface.wait(
            "document.querySelectorAll('#qa button.atk-audio[data-state=error]').length===2"
        )
        assert surface.evaluate(
            f"""Array.from(document.querySelectorAll('#qa button.atk-audio')).every(b => {{
                const box = b.getBoundingClientRect();
                return b.dataset.state === 'error' && b.title === {json.dumps(expected)}
                    && b.getAttribute('aria-label') === b.title
                    && b.matches('button.replay-button.atk-audio')
                    && !b.querySelector('svg')
                    && !!b.querySelector('template').content.querySelector('svg.playImage circle')
                    && !!b.querySelector('template').content.querySelector('svg.playImage path')
                    && getComputedStyle(b,'::before').content !== 'none'
                    && getComputedStyle(b).cursor !== 'progress'
                    && Math.round(box.width) === 40 && Math.round(box.height) === 40;
            }})"""
        )
        assert note.fields == before
        _capture_card(mw, reports / "audio-unconfigured.png", surface)
    finally:
        reviewer.card = original


def _field_fixture(surface: QtSurface, reports: Path) -> dict[str, Any]:
    """Отдельная несохранённая заметка для сочетаний, которых нет в исходной карточке."""
    query = "まゆげ{眉毛}"
    col = _aqt.mw.col
    models = col.models
    model = models.new("Проверка подстановок Toolkit")
    first, second, empty = "Произвольное", "Другое", "Пустое"
    for name in (first, second, empty):
        models.add_field(model, models.new_field(name))
    template = models.new_template("Проверка")
    field = "{{" + first + "}}"
    another = "{{text:" + second + "}}"
    hidden = "{{#" + empty + "}}" + field + "{{/" + empty + "}}"
    template["qfmt"] = f'<i title="{field}">{field}</i>{query}{hidden}'
    template["afmt"] = "{{FrontSide}}<hr>" + field + another
    template["qfmt"] += "<script>void '" + field + "'</script>"
    models.add_template(model, template)
    models.add(model)
    try:
        note = col.new_note(model)
        note[first] = note[second] = query
        variants = _template_variants(col, note, template, query)
        card = note.ephemeral_card(0, custom_template=template)
        result = {}
        for side, html, count in (("Question", card.question(), 1), ("Answer", card.answer(), 3)):
            shown = _aqt.gui_hooks.card_will_show(html, card, "clayout" + side)
            assert shown.count("data-atk-pitch=") == count, shown
            assert f'<i title="{query}"><span class="anki-toolkit-pitch"' in shown
            assert "</i>" + query in shown
            assert "<script>void '" + query + "'</script>" in shown
            result[side] = count
        unsupported = dict(template, qfmt="{{type:" + first + "}}")
        typed = note.ephemeral_card(0, custom_template=unsupported)
        raw = typed.question()
        assert _aqt.gui_hooks.card_will_show(raw, typed, "clayoutQuestion") == raw
        for value in (
            "текст",
            "a{b}",
            "{未知未知未知}",
            "{眉毛}",
            "*{眉毛}",
            "まゆげ,まゆけ{眉毛}",
        ):
            note[first] = value
            test_card = note.ephemeral_card(0, custom_template=template)
            raw = test_card.question()
            shown = _aqt.gui_hooks.card_will_show(raw, test_card, "clayoutQuestion")
            if value in ("текст", "a{b}"):
                assert shown == raw
            elif value == "{未知未知未知}":
                assert ">未知未知未知</i>" in shown
            else:
                assert "data-atk-pitch=" in shown
        note[first] = "まゆげ,まゆけ{眉毛}"
        note[second] = "あいうえお{未知未知未知}"
        sample = dict(template, qfmt="<p>Чтения</p>" + field + "<p>Без акцента</p>" + another)
        card = note.ephemeral_card(0, custom_template=sample)
        shown = _aqt.gui_hooks.card_will_show(card.question(), card, "clayoutQuestion")
        if trace := active_trace.get():
            latest = trace.show.get()
            assert latest
            surface.evaluate(f"document.documentElement.dataset.toolkitShow={literal(latest[1])}")
        surface.evaluate(f"document.querySelector('#qa').innerHTML = {literal(shown)}")
        surface.wait("!!document.querySelector('#qa .atk-contour-line path')")
        surface.wait("document.querySelector('#qa').innerText.includes('あいうえお')")
        _capture_card(_aqt.mw, reports / "pitch-multiple.png", surface)
        _audio_fixture(surface, reports, model, template, field, another)
        return {
            "query": query,
            "fields": [first, second, empty],
            "counts": result,
            "variants": variants,
            "timings": _card_timings(note, template, first, query),
        }
    finally:
        models.remove(model["id"])


def _pitch_in_other_hosts(original: Any, settings: dict[str, Any], reports: Path) -> dict[str, Any]:
    mw = _aqt.mw
    expected = settings["pitch_count"]
    result: dict[str, Any] = {}
    layout_type = import_module("aqt.clayout").CardLayout
    layout = layout_type(mw, original.note(), original.ord)
    try:
        layout.resize(*settings["viewport"])
        layout_surface = QtSurface(layout.preview_web)
        layout_surface.wait("document.documentElement.dataset.toolkitSide === 'clayoutQuestion'")
        result["layout_front"] = _position(layout_surface, settings, "front")
        _capture_card(layout, reports / "pitch-layout-front.png", layout_surface)
        _qtest.mouseClick(layout.pform.preview_back, _qt.Qt.MouseButton.LeftButton)
        layout_surface.wait("document.documentElement.dataset.toolkitSide === 'clayoutAnswer'")
        result["layout_back"] = _position(layout_surface, settings, "back")
        _capture_card(layout, reports / "pitch-layout-back.png", layout_surface)
    finally:
        layout.reject()

    temporary_note_id = None
    temporary_deck_id = None
    try:
        # Выбранная карта может находиться в колоде без доступных повторений.
        mw.col.decks.select(original.did)
        if not mw.col.sched.get_queued_cards().cards:
            for deck in mw.col.decks.all_names_and_ids():
                mw.col.decks.select(deck.id)
                if mw.col.sched.get_queued_cards().cards:
                    break
        if not mw.col.sched.get_queued_cards().cards:
            temporary_deck_id = mw.col.decks.add_normal_deck_with_name(
                f"Anki Toolkit E2E {uuid4().hex}"
            ).id
            note_type = mw.col.models.current()
            note = mw.col.new_note(note_type)
            for field in note_type["flds"]:
                note[field["name"]] = uuid4().hex
            mw.col.add_note(note, temporary_deck_id)
            temporary_note_id = note.id
            mw.col.decks.select(temporary_deck_id)
            assert mw.col.sched.get_queued_cards().cards, "Временная карта не попала в очередь."
        mw.resize(*settings["viewport"])
        mw.raise_()
        mw.activateWindow()
        mw.moveToState("review")
        reviewer = mw.reviewer
        # Очередь может начать с другой карты. Та же реальная карта нужна для проверки кэша.
        assert mw.state == "review", (mw.state, original.did, mw.col.decks.selected())
        reviewer.card = original
        assert reviewer._v3 is not None
        # После подмены карты состояния очереди больше не подходят для кнопок ответа.
        reviewer._v3.states = mw.col._backend.get_scheduling_states(original.id)
        original.start_timer()
        reviewer._showQuestion()
        review_surface = QtSurface(reviewer.web)
        review_surface.wait("document.documentElement.dataset.toolkitSide === 'reviewQuestion'")
        result["reviewer_front"] = _position(review_surface, settings, "front")
        _capture_card(mw, reports / "pitch-reviewer-front.png", review_surface)
        cached = original.render_output()
        reviewer._showAnswer()
        review_surface.wait("document.documentElement.dataset.toolkitSide === 'reviewAnswer'")
        result["reviewer_back"] = _position(review_surface, settings, "back")
        _capture_card(mw, reports / "pitch-reviewer-back.png", review_surface)
        assert original.render_output() is cached

        if repeats := settings.get("review_repeats"):
            trace = active_trace.get()
            assert trace
            # При повторе не дублируем содержимое карточки и SQL каждой итерации.
            review_surface.evaluate("window.atkEvents.length=0")
            trace.detailed = False
            try:
                for number in range(repeats):
                    with operation("reviewer", "repeat", str(number), source="anki"):
                        reviewer._showQuestion()
                        review_surface.wait(
                            "document.documentElement.dataset.toolkitSide === 'reviewQuestion'"
                        )
                        reviewer._showAnswer()
                        review_surface.wait(
                            "document.documentElement.dataset.toolkitSide === 'reviewAnswer'"
                        )
                        shown = _pitch_metrics(review_surface, expected)
                        assert [c["data"] for c in shown] == [
                            c["data"] for c in result["reviewer_back"]
                        ]
                        latest = trace.show.get()
                        assert (
                            latest
                            and review_surface.evaluate(
                                "document.documentElement.dataset.toolkitShow"
                            )
                            == latest[1]
                        )
                        assert not review_surface.evaluate("window.atkOverflow")
                        failures = review_surface.evaluate(
                            "window.atkEvents.filter(e => e.name === 'error'"
                            " || e.name === 'unhandledrejection')"
                        )
                        assert not failures, failures
                        trace.event(
                            "reviewer",
                            "shown",
                            source="webview",
                            show_id=latest[1],
                            instances=len(shown),
                        )
                        review_surface.evaluate("window.atkEvents.length=0")
                        assert original.render_output() is cached
            finally:
                trace.detailed = True
            result["review_repeats"] = repeats

        manager = mw.addonManager
        stored = manager.getConfig(_module)
        disabled = Config.from_mapping(stored).to_mapping()
        disabled["pitch_accent"]["enabled"] = False
        manager.writeConfig(_module, disabled)
        try:
            reviewer._showQuestion()
            review_surface.wait("document.documentElement.dataset.toolkitSide === 'reviewQuestion'")
            reviewer._showAnswer()
            review_surface.wait("document.documentElement.dataset.toolkitSide === 'reviewAnswer'")
            _pitch_metrics(review_surface, 0)
            _capture_card(mw, reports / "pitch-disabled.png", review_surface)
            assert review_surface.evaluate(
                f"document.querySelector('#qa').innerText.includes({literal(settings['source_query'])})"
            )
            reviewer._showQuestion()
            review_surface.wait("document.documentElement.dataset.toolkitSide === 'reviewQuestion'")
            assert original.render_output() is cached
        finally:
            manager.writeConfig(_module, stored)
        reviewer._showAnswer()
        review_surface.wait("document.documentElement.dataset.toolkitSide === 'reviewAnswer'")
        refreshed = _pitch_metrics(review_surface, expected)
        assert all(
            {key: value for key, value in before.items() if key != "id"}
            == {key: value for key, value in after.items() if key != "id"}
            for before, after in zip(result["reviewer_back"], refreshed, strict=True)
        )
        result["same_card_settings_refresh"] = True
        if settings.get("pitch_mutations"):
            result["dictionary_mutations"] = _pitch_mutations(
                reviewer,
                review_surface,
                original.note()[settings["pitch_field"]],
                settings["viewport"],
                expected,
            )
        result["ephemeral"] = _field_fixture(review_surface, reports)
        result["type_answer"] = _typed_fixture(
            review_surface, reports, result["ephemeral"]["query"]
        )
    finally:
        try:
            mw.moveToState("deckBrowser")
        finally:
            if temporary_note_id is not None:
                mw.col.remove_notes([temporary_note_id])
            if temporary_deck_id is not None:
                mw.col.decks.remove([temporary_deck_id])
            mw.col.decks.select(original.did)

    return result


def _card(col: Any, card_ids: list[int], settings: dict[str, Any], reports: Path) -> list[dict]:
    selected = settings.get("card_index", 0)
    assert type(selected) is int and 0 <= selected < len(card_ids)
    original = col.get_card(sorted(card_ids)[selected])
    if settings.get("pitch_field"):
        with _external_html(original.nid):
            return _capture_sides(original, settings, reports, selected)
    return _capture_sides(original, settings, reports, selected)


def _capture_sides(
    original: Any, settings: dict[str, Any], reports: Path, selected: int
) -> list[dict]:
    col = _aqt.mw.col
    before = _composition(original)
    cached = original.render_output()
    question_audio = cached.question_av_tags.copy()
    answer_audio = cached.answer_av_tags.copy()
    module = import_module("aqt.browser.previewer")

    class Preview(module.MultiCardPreviewer):
        def card(self) -> Any:
            return original

        def card_changed(self) -> bool:
            return False

    preview = Preview(None, _aqt.mw, lambda: None)
    output = []
    pitch_field = settings.get("pitch_field")
    if pitch_field:
        settings["source_query"] = original.note()[pitch_field]
        assert settings["source_query"]

    def mark_rendered(html: str, card: Any, context: str) -> str:
        trace = active_trace.get()
        selected_card = card.id == original.id or (
            context.startswith("clayout") and card.note().mid == original.note().mid
        )
        if context not in {
            "previewQuestion",
            "previewAnswer",
            "clayoutQuestion",
            "clayoutAnswer",
            "reviewQuestion",
            "reviewAnswer",
        }:
            return html
        if trace and (selected_card or context.startswith("review")):
            latest = trace.show.get()
            assert latest and latest[0] == context
            html = (
                f"<script>{OBSERVE};document.documentElement.dataset.toolkitShow="
                f"{literal(latest[1])}</script>" + html
            )
        if selected_card:
            if pitch_field:
                assert _PREFIX in html and html.endswith(_SUFFIX)
            html += (
                "<script>onShownHook.push(() => {"
                f"document.documentElement.dataset.toolkitSide = {literal(context)};"
                "});</script>"
            )
        return html

    _aqt.gui_hooks.card_will_show.append(mark_rendered)
    try:
        started = perf_counter()
        preview.open()
        preview.resize(*settings["viewport"])
        preview.move(preview.screen().availableGeometry().center() - preview.rect().center())
        surface = QtSurface(preview._web)
        trace = active_trace.get()
        if trace:
            surface.evaluate(OBSERVE)
        rendered = "document.documentElement.dataset.toolkitSide"
        surface.wait(f"{rendered} === 'previewQuestion'")
        for side in ("front", "back"):
            scenario = f"card-{side}"
            if scenario not in settings["scenarios"]:
                continue
            if side == "back":
                assert preview._next.isEnabled()
                started = perf_counter()
                _qtest.mouseClick(preview._next, _qt.Qt.MouseButton.LeftButton)
                surface.wait(f"{rendered} === 'previewAnswer'")
            assert preview.state() == ("question" if side == "front" else "answer")
            surface.wait(
                "Array.from(document.querySelectorAll('#qa img')).every(img => img.complete)"
            )
            assert surface.evaluate(
                "Array.from(document.querySelectorAll('#qa img')).every(img => img.naturalWidth)"
            ), "На исходной карточке не загрузилось изображение."
            pitch = {}
            requested = {"card_index": selected, "side": side}
            if pitch_field:
                contours = _position(surface, settings, side)
                pitch = {
                    "pitch_field": pitch_field,
                    "contours": contours,
                    "render_seconds": perf_counter() - started,
                }
                requested.update(
                    pitch_field=pitch_field,
                    pitch_input_sha256=sha256(original.note()[pitch_field].encode()).hexdigest(),
                    composition_sha256=before,
                )
            surface.frame_ready()
            file = reports / f"{scenario}-{settings['theme']}.png"
            _capture_card(preview, file, surface)
            output.append(
                {
                    "scenario": scenario,
                    "file": file.name,
                    "sha256": _hash(file),
                    "request_sha256": request_sha256(scenario, settings["query"]),
                    "requested": requested,
                    "card_index": selected,
                    "card_id": original.id,
                    "side": preview.state(),
                    # Ожидаемая локаль хоста отдельно от наблюдаемой в payload:
                    # у стороны без контура наблюдаемой локали нет.
                    "locale": next(
                        (item["data"]["locale"] for item in pitch.get("contours", [])), None
                    ),
                    "locale_expected": host_locale(),
                    "effective_theme": surface.evaluate(
                        "document.documentElement.classList.contains('night-mode')"
                        " ? 'dark' : 'light'"
                    ),
                    "viewport": surface.evaluate("[innerWidth, innerHeight]"),
                    "dpr": surface.evaluate("devicePixelRatio"),
                    "dpi": surface.evaluate("devicePixelRatio * 96"),
                    "font": surface.evaluate(
                        "getComputedStyle(document.querySelector('#qa')).fontFamily"
                    ),
                    "glyph_family": _qt.QFontInfo(_qt.QFont("Noto Sans CJK JP")).family(),
                    "images": surface.evaluate("document.querySelectorAll('#qa img').length"),
                    "missing_images": surface.evaluate(
                        "Array.from(document.querySelectorAll('#qa img'))"
                        ".filter(x => !x.naturalWidth).length"
                    ),
                    **pitch,
                }
            )
    finally:
        _aqt.gui_hooks.card_will_show.remove(mark_rendered)
        preview.close()
    if pitch_field:
        _aqt.gui_hooks.card_will_show.append(mark_rendered)
        try:
            hosts = _pitch_in_other_hosts(original, settings, reports)
        finally:
            _aqt.gui_hooks.card_will_show.remove(mark_rendered)
        after = _composition(col.get_card(original.id))
        assert before == after
        hosts.update(before=before, after=after)
        (reports / "pitch-native-hosts.json").write_text(
            json.dumps(hosts, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    current = original.render_output()
    assert cached.question_av_tags == question_audio
    assert cached.answer_av_tags == answer_audio
    assert current.question_av_tags == question_audio
    assert current.answer_av_tags == answer_audio
    return output


def _cancel_request(surface: QtSurface, dialog: Any, _ready: float) -> None:
    entered, release = Event(), Event()
    original = dialog.model.run

    def delayed(action: str, *args: Any) -> Any:
        if entered.is_set():
            return original(action, *args)
        entered.set()
        assert active_trace.get() is not None
        assert release.wait(10)
        return original(action, *args)

    surface.evaluate("""(() => {
        window.atkReplies = {};
        window.addEventListener('anki-toolkit:reply', ({detail:r}) =>
            window.atkReplies[r.id] = r.ok ? 'ok' : r.error.kind);
    })()""")
    section(surface, "analysis")
    surface.click('label[data-mode="raw"]')
    shown(surface, "#analysis-input")
    write(surface, "#analysis-input", "まゆげ{眉毛}")
    with patch.object(dialog.model, "run", delayed):
        try:
            button(surface, ui(surface, "check"))
            deadline = perf_counter() + 5
            while not entered.is_set() and perf_counter() < deadline:
                _qtest.qWait(20)
            assert entered.is_set()
            old = dialog.last_id
            write(surface, "#analysis-input", "?")
            button(surface, ui(surface, "check"))
            result = element("[data-testid=analysis-result]")
            invalid = f"{result}?.dataset.status === 'invalid_input'"
            surface.wait(invalid)
            assert old in dialog.jobs
        finally:
            release.set()
        surface.wait(f"window.atkReplies[{old}] === 'ok'")
        surface.frame_ready()
        assert old not in dialog.jobs and surface.evaluate(invalid)
        accepted = surface.evaluate(
            "document.querySelector('[data-testid=analysis-result]')?.dataset.request"
        )
        assert accepted and int(accepted) == old + 1, (
            "Показан результат другого запроса.",
            accepted,
            old,
        )
        trace = active_trace.get()
        assert trace
        trace.event(
            "bridge",
            "observed",
            "applied",
            window=dialog.window_id,
            rid=int(accepted),
            source="webview",
        )
        trace.event(
            "bridge",
            "observed",
            "stale_ignored",
            window=dialog.window_id,
            rid=old,
            source="webview",
        )
    source = next(
        item.source.id
        for item in dialog.model.service.list()
        if "pitch" in item.source.capabilities
    )
    before = surface.evaluate("document.body.innerText")
    for action, args, expected in (("sources", {}, "ok"), ("verify", {"id": source}, "cancelled")):
        entered.clear()
        release.clear()
        rid = dialog.last_id + 1
        with patch.object(dialog.model, "run", delayed):
            try:
                for number, name, data in ((rid, action, args), (rid + 1, "cancel", {"id": rid})):
                    payload = json.dumps(dict(id=number, action=name, args=data))
                    surface.evaluate(f"window.pycmd({literal('anki-toolkit:' + payload)})")
                    deadline = perf_counter() + 5
                    signal = entered if number == rid else dialog.jobs[rid][1]
                    while not signal.is_set() and perf_counter() < deadline:
                        _qtest.qWait(20)
                    assert signal.is_set() and rid in dialog.jobs
            finally:
                release.set()
            surface.wait(f"window.atkReplies[{rid}] !== undefined")
            assert surface.evaluate(f"window.atkReplies[{rid}]") == expected
            assert rid not in dialog.jobs
            surface.frame_ready()
            assert surface.evaluate("document.body.innerText") == before
            trace = active_trace.get()
            assert trace
            trace.event(
                "bridge",
                "observed",
                expected,
                window=dialog.window_id,
                rid=rid,
                source="webview",
                unchanged=True,
            )


def _memory(trace: Trace) -> None:
    # В контейнере стенда отдельное пространство PID. RSS может включать общие страницы.
    anki = None
    engines = []
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if process.name != str(os.getpid()) and not (process / "comm").read_text().startswith(
                "QtWebEngine"
            ):
                continue
            rows = (process / "status").read_text().splitlines()
            rss = next(int(row.split()[1]) for row in rows if row.startswith("VmRSS:"))
            if process.name == str(os.getpid()):
                anki = rss
            else:
                engines.append(rss)
        except (OSError, ValueError, StopIteration, IndexError):
            continue
    trace.event("memory", "rss", source="anki", anki=anki, webengine=engines or None, unit="KiB")


def _check_trace(trace: Trace, settings: dict, frames: list[dict]) -> None:
    assert not trace.dropped and not trace.pending
    assert trace.counts["reviewer.shown"] == settings["review_repeats"]
    if "analysis" not in settings["scenarios"]:
        return
    events = [json.loads(line) for line in trace.data.splitlines()]
    frame = next(
        row
        for row in events
        if row["component"] == "frame" and row["fields"]["geometry"] == "analysis-geometry.json"
    )
    request = frame["fields"]["request"]
    assert request, "Кадр анализа не связан с принятым запросом."
    start = next(
        row
        for row in events
        if row["component"] == "bridge" and row["name"] == "start" and row["request_id"] == request
    )
    assert start["fields"]["window"] == frame["fields"]["show_id"], "Кадр относится к другому окну."
    assert start["fields"]["group"] == "analysis", "Кадр относится к другой операции."
    stages = {(row["component"], row["name"]) for row in events if row["request_id"] == request}
    assert {
        ("bridge", "request"),
        ("bridge", "worker"),
        ("pitch", "parse"),
        ("sql", "execute"),
        ("pitch", "variant"),
        ("bridge", "finish"),
    } <= stages, "Неполная трасса анализа."
    shown = next(item for item in frames if item["file"] == frame["fields"]["file"])
    assert shown.get("request") == request, "Кадр манифеста относится к другому запросу."
    result = next(
        row
        for row in events
        if row["request_id"] == request and row["component"] == "pitch" and row["name"] == "result"
    )
    assert result["outcome"] == shown["result"]["analysis_status"], (
        "Кадр относится не к принятому результату.",
        result["outcome"],
        shown["result"]["analysis_status"],
    )
    observed = {
        row["outcome"]
        for row in events
        if row["component"] == "bridge" and row["name"] == "observed"
    }
    assert {"ok", "cancelled", "stale_ignored", "applied"} <= observed
    applied = next(
        row
        for row in events
        if row["component"] == "bridge"
        and row["name"] == "observed"
        and row["outcome"] == "applied"
    )
    assert applied["request_id"] != next(
        row["request_id"]
        for row in events
        if row["component"] == "bridge"
        and row["name"] == "observed"
        and row["outcome"] == "stale_ignored"
    ), "Принятый и устаревший ответы не различены."


def capture(config: dict[str, Any], col: Any, card_ids: list[int]) -> dict[str, Any]:
    if not config["visual"].get("inspect"):
        return _capture(config, col, card_ids)
    trace = Trace(detailed=True, size=16 * 1024**2, limit=50000)
    timer = _qt.QTimer()
    timer.timeout.connect(lambda: _memory(trace))

    def observe(content: Any, _context: Any) -> None:
        if 'name="anki-toolkit-host"' in content.head:
            content.head = f"<script>{OBSERVE}</script>" + content.head

    _aqt.gui_hooks.webview_will_set_content.append(observe)
    token = active_trace.set(trace)
    try:
        _memory(trace)
        timer.start(1000)
        with operation("native", "capture", source="anki"):
            result = _capture(config, col, card_ids)
            _memory(trace)
        _check_trace(trace, config["visual"], result["frames"])
    except BaseException:
        trace.incomplete = True
        raise
    finally:
        timer.stop()
        _aqt.gui_hooks.webview_will_set_content.remove(observe)
        active_trace.reset(token)
        path = Path(config["reports"]) / "trace.jsonl"
        trace.save(path)
        # В контейнере файл создаёт пользователь root, а проверяет владелец каталога на хосте.
        if (
            chown := getattr(os, "chown", None)
        ) and path.stat().st_uid != path.parent.stat().st_uid:
            chown(path, path.parent.stat().st_uid, -1, follow_symlinks=False)
    return result


def _capture(config: dict[str, Any], col: Any, card_ids: list[int]) -> dict[str, Any]:
    settings = config["visual"]
    reports = Path(config["reports"])
    manager = _aqt.mw.addonManager
    dark = bool(import_module("aqt.theme").theme_manager.night_mode)
    language = import_module("anki.lang").current_lang
    assert host_locale() == locale_for(settings.get("language", "ru_RU")), language
    assert dark == bool(settings.get("anki_dark")), "Тема Anki не совпала с заданной."
    if "language" in settings:
        assert language == import_module("anki.lang").lang_to_disk_lang(settings["language"])
    previous = Config.from_mapping(manager.getConfig(_module)).to_mapping()
    assert not previous["dictionaries"]["data_dir"]
    isolated_config = json.loads(json.dumps(previous))
    isolated_config["appearance"]["theme"] = "light" if dark else "dark"
    isolated_config["dictionaries"]["check_for_updates"] = False
    manager.writeConfig(_module, isolated_config)
    results = []
    try:
        for scenario in settings["scenarios"]:
            if scenario in {"card-front", "card-back"}:
                continue

            def exercise(
                surface: QtSurface, dialog: Any, ready: float, case: str = scenario
            ) -> None:
                started = perf_counter()
                theme = settings["theme"]
                file = reports / f"{case}-{theme}.png"
                assert surface.evaluate("""Boolean(window.pycmd && document.querySelector(
                    'meta[name=anki-toolkit-host]') && Array.from(document.styleSheets)
                    .some(sheet => sheet.href?.endsWith('/configuration.css')))"""), (
                    "Не загружены обязательные ресурсы окна Anki."
                )
                trace = active_trace.get()
                if trace:
                    surface.evaluate(OBSERVE)
                    surface.evaluate(
                        f"document.documentElement.dataset.toolkitShow={literal(dialog.window_id)}"
                    )
                native_metrics: dict = {}
                request = None
                if case == "file-dialog":
                    section(surface, "dictionaries")
                    native_metrics = _file_dialog(surface, None, file)
                    requested = {}
                else:
                    assert case not in NATIVE_SCENARIOS, case
                    requested = perform(surface, case, theme, settings["query"])
                    surface.frame_ready()
                    if case.removeprefix("style-").startswith("analysis"):
                        accepted = surface.evaluate(
                            "document.querySelector('[data-testid=analysis-result]')"
                            "?.dataset.request"
                        )
                        assert accepted and str(accepted).isdigit(), (
                            "Принятый результат анализа не связан с номером запроса."
                        )
                        assert int(accepted) == dialog.last_id, (
                            "Показан результат другого запроса.",
                            accepted,
                            dialog.last_id,
                        )
                        request = f"{dialog.window_id}/{accepted}"
                    assert_window_width(surface)
                    _screenshot(dialog, file, surface)
                    if trace:
                        _inspect(dialog, file, surface, case, dialog.window_id, request)
                japanese = has_japanese(case) or (
                    case == "words"
                    and surface.evaluate("Boolean(document.querySelector('tbody tr'))")
                )
                metrics = frame_metrics(surface, japanese=japanese)
                assert metrics["locale"] == host_locale()
                assert metrics["effective_theme"] == ("dark" if dark else "light")
                if case == "file-dialog":
                    metrics.update(native_metrics, effective_theme="dark" if dark else "light")
                results.append(
                    {
                        "scenario": case,
                        "file": file.name,
                        "sha256": _hash(file),
                        "request_sha256": request_sha256(case, settings["query"]),
                        "request": request,
                        "requested": requested,
                        "ready_seconds": ready,
                        "interaction_and_capture_seconds": perf_counter() - started,
                        **metrics,
                        "glyph_family": _qt.QFontInfo(_qt.QFont("Noto Sans CJK JP")).family(),
                    }
                )

            if scenario in ISOLATED_SCENARIOS:
                with TemporaryDirectory() as work:
                    data = Path(work) / "dictionaries"
                    digest = prepare_isolated(scenario, data)
                    isolated_config["dictionaries"]["data_dir"] = str(data)
                    manager.writeConfig(_module, isolated_config)
                    try:
                        _open(exercise, settings["viewport"])
                        results[-1]["isolated_fixture"] = digest
                    finally:
                        isolated_config["dictionaries"]["data_dir"] = None
                        manager.writeConfig(_module, isolated_config)
            else:
                _open(
                    exercise,
                    settings["viewport"],
                    reports / "toolbar.png" if scenario == "appearance" else None,
                )
        if settings.get("inspect") and "analysis" in settings["scenarios"]:
            _open(_cancel_request, settings["viewport"])
        if set(settings["scenarios"]) & {"card-front", "card-back"}:
            with patch.object(import_module("aqt.sound").av_player, "play_tags"):
                results.extend(_card(col, card_ids, settings, reports))

    finally:
        manager.writeConfig(_module, previous)
    bundle = resources_dir() / "configuration"
    card_bundle = resources_dir() / "card-pitch"
    return {
        "mode": "native",
        "theme": settings["theme"],
        "viewport": settings["viewport"],
        "dpi": settings["dpi"],
        "frames": results,
        "package_sha256": _hash(Path(config["package"])),
        "wheel_sha256": config["wheel_sha256"],
        "bundle": {
            name: _hash(bundle / name) for name in ("configuration.css", "configuration.js")
        },
        "card_bundle": {name: _hash(card_bundle / name) for name in ASSET_NAMES},
        "product": __version__,
        "os": platform.platform(),
        "locale": host_locale(),
        "host_language": language,
        "host_theme": "dark" if dark else "light",
        "anki": _aqt.appVersion,
        "python": sys.version,
        "qt": _qt.QT_VERSION_STR,
        "pyqt": _qt.PYQT_VERSION_STR,
        "webengine": _qt.qWebEngineVersion(),
        "chromium": _qt.qWebEngineChromiumVersion(),
    }


def configuration(data_dir: Path, fixture: Path) -> dict[str, Any]:
    manager = _aqt.mw.addonManager
    previous = Config.from_mapping(manager.getConfig(_module)).to_mapping()
    with TemporaryDirectory() as work:
        root = Path(work)
        isolated = root / "dictionaries"
        copytree(data_dir, isolated)
        service = DictionaryService(isolated)
        for item in service.user_entries():
            if item.key[0] == "工場":
                service.remove_user_entry(item)
        original = service.user_entries()
        config = json.loads(json.dumps(previous))
        config["dictionaries"].update(data_dir=str(isolated), check_for_updates=False)
        manager.writeConfig(_module, config)
        try:
            outcome = _exercise(service, root, fixture)
        finally:
            manager.writeConfig(_module, previous)
        assert service.user_entries() == original
    return outcome


def _exercise(service: DictionaryService, root: Path, historical: Path) -> dict[str, Any]:
    with ZipFile(historical) as fixture:
        fixture.extractall(
            root, [name for name in fixture.namelist() if name.startswith("data-3/")]
        )
    history = DictionaryService(root / "data-3")
    history.set_user_contour_semantics(history.verify("user").archive.sha256, "legacy")
    (legacy,) = history.user_entries()
    manager = _aqt.mw.addonManager
    assert legacy.positions == ("HL", "LLH", "LLL")
    saved: list[float] = []

    def failing_exercise(_surface: QtSurface, _dialog: Any, _ready: float) -> None:
        raise ValueError("Искусственный отказ сценария")

    action = manager.configAction(_module)
    manager.setConfigAction(_module, lambda: None)
    try:
        try:
            _open(failing_exercise, [430, 390])
        except AssertionError as error:
            assert "не завершило сценарий" in str(error)
        else:
            raise AssertionError("Возврат без окна принят за успешный запуск.")
    finally:
        manager.setConfigAction(_module, action)
    try:
        _open(failing_exercise, [430, 390])
    except AssertionError as error:
        assert "Искусственный отказ сценария" in str(error)
    else:
        raise AssertionError("Отказ сценария принят за успех.")

    def exercise(surface: QtSurface, dialog: Any, ready: float) -> None:
        saved.append(ready)
        numeric(surface, "width", "4.125")
        button(surface, "Сохранить")
        contains(surface, ".notice", "Настройки сохранены")
        assert manager.getConfig(_module)["display"]["outline_width"] == 4.125
        button(surface, "По умолчанию")
        button(surface, "По умолчанию", "[role=alertdialog] button")
        surface.click('footer button[aria-label="Отменить правки"]')
        shown(surface, "[role=alertdialog]")
        button(surface, "Отменить правки")
        assert surface.evaluate("document.documentElement.dataset.theme") == (
            "dark" if import_module("aqt.theme").theme_manager.night_mode else "light"
        )
        rows = service.list()
        section(surface, "dictionaries")
        shown(surface, ".sources")
        source = root / "source.xml"
        source.write_text(
            "<JMdict><entry><ent_seq>1</ent_seq><r_ele><reb>ご</reb></r_ele>"
            "<sense><gloss>word</gloss></sense></entry></JMdict>",
            encoding="utf-8",
        )
        _file_dialog(surface, source)
        shown(surface, "[role=alertdialog]")
        button(surface, "Отмена", "[role=alertdialog] button")
        contains(surface, ".notice", "отменена")
        assert service.list() == rows
        _dictionary_workflow(surface, service, root)

        result = analysis(surface, "工場", "invalid_input", "raw")
        contains(surface, result, "{написание}")
        analysis(surface, "工場", "found", "auto")
        analysis(surface, "工場", "found", "single", readings="こうば")
        analysis(surface, "工場", "found", "all")
        analysis(surface, "こうじょう,こうば{工場}", "found")
        for reading in ("こうじょう", "こうば"):
            shown(surface, f'[data-reading] [role="img"][aria-label^="{reading}."]')
        contains(surface, ".analysis-results", "じょ")
        analysis(surface, "こうじょう,ぬ{工場}", "partial", "raw")
        analysis(surface, "ぬ{工場}", "reading_mismatch", "raw")
        added = service.save_user_entry("工場", "こうば", ("HHHL",))
        try:
            analysis(surface, "{工場}", "found")
            contains(surface, ".analysis-results", "Изменить мой вариант")
            shown(surface, '[data-reading] [role="img"][aria-label^="こうば."]')
        finally:
            service.remove_user_entry(added)

        term = "来客"
        while any(item.term == term for item in service.user_entries()):
            term += "〇"
        draft(surface, term)
        assert surface.evaluate(
            "document.querySelectorAll('.tone-point[aria-pressed=true]').length === 0"
        )
        button(surface, "Сохранить запись")
        contains(surface, '[data-variant] [role="alert"]', "каждой моры")
        assert not any(item.term == term for item in service.user_entries())
        surface.click('.tone-point[aria-label="1. きゃ — низкий"]')
        surface.click('.tone-point[aria-label="2. く — низкий"]')
        button(surface, "Высокий", '[data-variant] [role="group"] button')
        button(surface, "Добавить вариант")
        assert surface.evaluate(
            "document.querySelectorAll('[data-variant]:nth-of-type(2) "
            "[aria-pressed=true].tone-point').length === 0"
        )
        surface.click('[data-variant]:nth-of-type(2) .tone-point[aria-label="1. きゃ — высокий"]')
        surface.click('[data-variant]:nth-of-type(2) .tone-point[aria-label="2. く — низкий"]')
        button(surface, "Сохранить запись")
        shown(surface, '[data-testid="word-count"]')
        contains(surface, ".notice", "Запись сохранена")
        first = next(item for item in service.user_entries() if item.term == term)
        assert first.positions == ("LLH", "HL")
        search = 'input[aria-label="Поиск по написанию или чтению"]'
        surface.fill(search, "不存在〇")
        contains(surface, ".empty", "ничего не найдено")
        surface.fill(search, "キャク")
        shown(surface, f'button[aria-label="Изменить {term} — きゃく"]')
        for query in ("不存在〇", "キャク", term):
            surface.fill(search, query)
        surface.click(f'button[aria-label="Изменить {term} — きゃく"]')
        surface.click('[data-variant] .tone-point[aria-label="1. きゃ — высокий"]')
        button(surface, "Низкий", '[data-variant] [role="group"] button')
        button(surface, "Сохранить запись")
        shown(surface, '[data-testid="word-count"]')
        contains(surface, ".notice", "Запись сохранена")
        assert next(item for item in service.user_entries() if item.term == term).positions == (
            "HLL",
            "HL",
        )
        menu(surface, f"Действия: {term} — きゃく")
        button(surface, "Удалить запись…", '[role="menuitem"]')
        button(surface, "Удалить", "[role=alertdialog] button")
        surface.wait(f"!{element(f'button[aria-label="Изменить {term} — きゃく"]')}")
        remaining = service.user_entries()
        expected = f"Найдено 0 из {len(remaining)}"
        contains(surface, '[data-testid="word-count"]', expected)
        assert not any(item.term == term for item in remaining)
        # Удаление выполняется тем же сервисом, что и при обычной работе окна.
        local = service.import_archive(root / "local-accent.zip", source_id="close-test")
        close_title = local.installation.source.title
        entered, release = Event(), Event()
        remove = dialog.model.service.remove

        def delayed_remove(identifier: str) -> Any:
            entered.set()
            assert release.wait(20), "Не получено разрешение завершить удаление."
            return remove(identifier)

        with patch.object(dialog.model.service, "remove", delayed_remove):
            try:
                section(surface, "dictionaries")
                menu(surface, f"Действия: {close_title}")
                button(surface, "Удалить…", '[role="menuitem"]')
                button(surface, "Удалить", "[role=alertdialog] button")
                deadline = perf_counter() + 5
                while not entered.is_set() and perf_counter() < deadline:
                    _qtest.qWait(20)
                assert entered.is_set()
                button(surface, "Закрыть", "footer button")
                contains(surface, "[role=alertdialog]", "после завершения операции")
                assert "отмен" not in surface.evaluate(
                    "document.querySelector('[data-slot=alert-dialog-description]').textContent"
                )
                button(surface, "Закрыть", "[role=alertdialog] button")
                assert dialog.isVisible() and "close-test" in service.priority()
            finally:
                release.set()
            deadline = perf_counter() + 5
            while dialog.isVisible() and perf_counter() < deadline:
                _qtest.qWait(20)
            assert not dialog.isVisible() and "close-test" not in service.priority()

    _open(exercise, [1100, 760])
    _identical_card_faces(root)

    def reopen(surface: QtSurface, dialog: Any, ready: float) -> None:
        saved.append(ready)
        assert surface.evaluate("document.documentElement.dataset.theme") == (
            "dark" if import_module("aqt.theme").theme_manager.night_mode else "light"
        )
        button(surface, "Закрыть", "footer button")

    resources = []
    for _ in range(5):
        _open(reopen, [1100, 760])
        _qt.QApplication.sendPostedEvents(None, _qt.QEvent.Type.DeferredDelete)
        resources.append(
            {
                "configuration_windows": sum(
                    item.windowTitle() == "Anki Toolkit"
                    for item in _qt.QApplication.topLevelWidgets()
                ),
                "open_fds": len(list(Path("/proc/self/fd").iterdir())),
                "threads": len(list(Path("/proc/self/task").iterdir())),
            }
        )
    assert not any(item["configuration_windows"] for item in resources), resources
    return dict.fromkeys(
        (
            "native_config_action",
            "native_action_failures_rejected",
            "noncancellable_close_waited",
            "identical_card_faces",
            "import_confirmation",
            "multi_reading_analysis",
            "user_reading_priority",
            "strict_input",
            "filter",
            "create",
            "required_tones",
            "edit",
            "remove",
        ),
        True,
    ) | {
        "window_ready_seconds": saved,
        "historical_positions": legacy.positions,
        "resources": resources,
    }


def _identical_card_faces(root: Path) -> None:
    collection = import_module("anki.collection").Collection(str(root / "same-faces.anki2"))
    try:
        note_type = collection.models.current()
        template = note_type["tmpls"][0]
        template["qfmt"] = template["afmt"] = "<div>{{Front}}</div>"
        collection.models.update_dict(note_type)
        note = collection.new_note(note_type)
        note["Front"] = "Одинаковое содержимое"
        collection.add_note(note, 1)
        card = note.cards()[0]
        assert card.question() == card.answer()
        for sides in (["front"], ["back"], ["front", "back"]):
            output = root / "-".join(sides)
            output.mkdir()
            frames = _card(
                collection,
                [card.id],
                {
                    "scenarios": [f"card-{side}" for side in sides],
                    "viewport": [430, 390],
                    "theme": "inherit",
                    "query": "",
                },
                output,
            )
            assert [frame["side"] for frame in frames] == [
                {"front": "question", "back": "answer"}[side] for side in sides
            ]
    finally:
        collection.close()


def _dictionary_workflow(surface: QtSurface, service: DictionaryService, root: Path) -> None:
    archive_path = root / "local-accent.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(
            "index.json",
            json.dumps({"title": "Проверка локального словаря", "format": 3, "revision": "1"}),
        )
        archive.writestr(
            "term_meta_bank_1.json",
            json.dumps([["語", "pitch", {"reading": "ご", "pitches": [{"position": 0}]}]]),
        )
    before = service.priority()
    _file_dialog(surface, archive_path)
    contains(surface, ".notice", "Словарь импортирован")
    local = next(item for item in service.list() if item.source.id not in before)
    title = local.source.title
    contains(surface, ".sources", title)
    selector = f'li.source-row:has(button[aria-label="Действия: {title}"])'
    button(surface, "Проверить", f"{selector} button")
    contains(surface, ".notice", "Целостность словаря подтверждена")
    surface.click("details.priority summary")
    surface.click(f'button[aria-label="Выше: {title}"]')
    shown(surface, f'button[aria-label="Ниже: {title}"]:enabled')
    assert service.priority()[-2] == local.source.id
    menu(surface, f"Действия: {title}")
    button(surface, "Проверить обновления", '[role="menuitem"]')
    contains(surface, selector, "Обновляется из файла")
    menu(surface, f"Действия: {title}")
    button(surface, "Восстановить словарь", '[role="menuitem"]')
    contains(surface, ".notice", "Словарь восстановлен")
    menu(surface, f"Действия: {title}")
    button(surface, "Удалить…", '[role="menuitem"]')
    button(surface, "Удалить", "[role=alertdialog] button")
    surface.wait(f"!{element(selector)}")
    assert service.priority() == before
