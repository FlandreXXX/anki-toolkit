"""Приёмка настоящего окна и захват видимой поверхности Qt на Xvfb."""

import json
import platform
import sys
import traceback
from collections.abc import Callable
from hashlib import file_digest
from importlib import import_module
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from zipfile import ZipFile

from anki_toolkit import Config, __version__
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryService

from .visual_scenarios import (
    NATIVE_SCENARIOS,
    analysis,
    button,
    contains,
    draft,
    element,
    literal,
    perform,
    section,
    select,
    shown,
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
            _qtest.qWait(20)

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


def _open(exercise: Callable[[QtSurface, Any, float], None], viewport: list[int]) -> None:
    manager = _aqt.mw.addonManager
    action = manager.configAction(_module)
    assert action is not None
    failure: list[str] = []
    started = perf_counter()

    def visible(attempt: int = 0) -> None:
        dialog = _qt.QApplication.activeModalWidget()
        if dialog is None and attempt < 100:
            _qt.QTimer.singleShot(20, lambda: visible(attempt + 1))
            return
        try:
            assert dialog is not None and dialog.windowTitle() == "Anki Toolkit"
            dialog.resize(*viewport)
            dialog.raise_()
            surface = QtSurface(dialog.web)
            shown(surface, "[data-ready]")
            surface.frame_ready()
            exercise(surface, dialog, perf_counter() - started)
        except Exception:
            failure.append(traceback.format_exc())
        finally:
            if dialog is not None and dialog.isVisible():
                dialog.done(0)

    _qt.QTimer.singleShot(0, visible)
    action()
    assert not failure, "\n".join(failure)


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


def _file_dialog(surface: QtSurface, path: Path | None, frame: Path | None = None) -> None:
    captured: list[bool] = []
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
                captured.append(True)
            if path:
                filename = widget.findChild(_qt.QLineEdit, "fileNameEdit")
                assert filename is not None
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
        button(surface, "Импортировать файл…")
        surface.wait("!document.querySelector('.operation')")
    finally:
        timer.stop()
    assert not failures, "\n".join(failures)
    assert not frame or captured, "Нативный выбор файла не был показан."


def _card(col: Any, card_ids: list[int], settings: dict[str, Any], reports: Path) -> list[dict]:
    selected = settings.get("card_index", 0)
    assert type(selected) is int and 0 <= selected < len(card_ids)
    original = col.get_card(sorted(card_ids)[selected])
    module = import_module("aqt.browser.previewer")

    class Preview(module.MultiCardPreviewer):
        def card(self) -> Any:
            return original

        def card_changed(self) -> bool:
            return False

    preview = Preview(None, _aqt.mw, lambda: None)
    output = []

    def mute_preview(tags: list[Any], _side: str, context: Any) -> None:
        if context is preview:
            tags.clear()

    _aqt.gui_hooks.av_player_will_play_tags.append(mute_preview)
    try:
        preview.open()
        preview.resize(*settings["viewport"])
        preview.move(preview.screen().availableGeometry().center() - preview.rect().center())
        surface = QtSurface(preview._web)
        surface.wait("Boolean(document.querySelector('#qa')?.innerHTML.trim())")
        question = surface.evaluate("document.querySelector('#qa').innerHTML")
        for side in ("front", "back"):
            scenario = f"card-{side}"
            if side == "back":
                assert preview._next.isEnabled()
                _qtest.mouseClick(preview._next, _qt.Qt.MouseButton.LeftButton)
                surface.wait(f"document.querySelector('#qa').innerHTML !== {literal(question)}")
            if scenario not in settings["scenarios"]:
                continue
            surface.wait(
                "Array.from(document.querySelectorAll('#qa img')).every(img => img.complete)"
            )
            surface.frame_ready()
            file = reports / f"{scenario}-{settings['theme']}.png"
            _screenshot(preview, file, surface)
            output.append(
                {
                    "scenario": scenario,
                    "file": file.name,
                    "card_index": selected,
                    "card_id": original.id,
                    "side": preview.state(),
                    "effective_theme": surface.evaluate(
                        "document.documentElement.classList.contains('night-mode')"
                        " ? 'dark' : 'light'"
                    ),
                    "images": surface.evaluate("document.querySelectorAll('#qa img').length"),
                    "missing_images": surface.evaluate(
                        "Array.from(document.querySelectorAll('#qa img'))"
                        ".filter(x => !x.naturalWidth).length"
                    ),
                }
            )
    finally:
        _aqt.gui_hooks.av_player_will_play_tags.remove(mute_preview)
        preview.close()
    return output


def capture(config: dict[str, Any], col: Any, card_ids: list[int]) -> dict[str, Any]:
    settings = config["visual"]
    reports = Path(config["reports"])
    manager = _aqt.mw.addonManager
    previous = Config.from_mapping(manager.getConfig(_module)).to_mapping()
    assert not previous["dictionaries"]["data_dir"]
    isolated_config = json.loads(json.dumps(previous))
    isolated_config["dictionaries"]["check_for_updates"] = False
    manager.writeConfig(_module, isolated_config)
    results = []
    try:
        if set(settings["scenarios"]) & {"card-front", "card-back"}:
            results.extend(_card(col, card_ids, settings, reports))
        for scenario in settings["scenarios"]:
            if scenario in {"card-front", "card-back"}:
                continue

            def exercise(
                surface: QtSurface, dialog: Any, ready: float, case: str = scenario
            ) -> None:
                started = perf_counter()
                theme = settings["theme"]
                file = reports / f"{case}-{theme}.png"
                if case == "file-dialog":
                    section(surface, "Словари")
                    _file_dialog(surface, None, file)
                else:
                    assert case not in NATIVE_SCENARIOS, case
                    perform(surface, case, theme, settings.get("query", "まゆげ{眉毛}"))
                    surface.frame_ready()
                    assert surface.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    _screenshot(dialog, file, surface)
                results.append(
                    {
                        "scenario": case,
                        "file": file.name,
                        "ready_seconds": ready,
                        "interaction_and_capture_seconds": perf_counter() - started,
                        "effective_theme": surface.evaluate(
                            "document.documentElement.dataset.theme"
                        ),
                        "dpr": surface.evaluate("devicePixelRatio"),
                        "viewport": surface.evaluate("[innerWidth, innerHeight]"),
                        "font": surface.evaluate("getComputedStyle(document.body).fontFamily"),
                        "glyph_family": _qt.QFontInfo(_qt.QFont("Noto Sans CJK JP")).family(),
                    }
                )

            _open(exercise, settings["viewport"])
    finally:
        manager.writeConfig(_module, previous)
    bundle = resources_dir() / "configuration"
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
        "product": __version__,
        "platform": platform.platform(),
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

    def exercise(surface: QtSurface, dialog: Any, ready: float) -> None:
        saved.append(ready)
        select(surface, 'select[aria-label="Тема оформления"]', "dark")
        button(surface, "Сохранить")
        contains(surface, ".notice", "Настройки сохранены")
        assert manager.getConfig(_module)["appearance"]["theme"] == "dark"
        button(surface, "По умолчанию")
        button(surface, "Отмена", "footer button")
        shown(surface, "[role=alertdialog]")
        button(surface, "Отменить правки")
        assert surface.evaluate("document.documentElement.dataset.theme === 'dark'")
        rows = service.list()
        section(surface, "Словари")
        shown(surface, ".sources")
        source = root / "source.xml"
        source.write_text(
            "<JMdict><entry><ent_seq>1</ent_seq><r_ele><reb>ご</reb></r_ele>"
            "<sense><gloss>word</gloss></sense></entry></JMdict>",
            encoding="utf-8",
        )
        from unittest.mock import patch

        with patch.object(_qt.QFileDialog, "getOpenFileName", return_value=(str(source), "")):
            button(surface, "Импортировать файл…")
        shown(surface, "[role=alertdialog]")
        button(surface, "Отмена", "[role=alertdialog] button")
        contains(surface, ".notice", "отменена")
        assert service.list() == rows
        _dictionary_workflow(surface, service, root)

        analysis(surface, "工場", "invalid_input")
        contains(surface, ".result-summary", "{написание}")
        analysis(surface, "こうじょう,こうば{工場}", "found")
        contains(surface, ".analysis-results", "こうじょう")
        contains(surface, ".analysis-results", "こうば")
        contains(surface, ".analysis-results", "じょ")
        added = service.save_user_entry("工場", "こうば", ("HHHL",))
        try:
            analysis(surface, "{工場}", "found")
            contains(surface, ".analysis-results", "Изменить мой вариант")
            contains(surface, ".analysis-results", "こうば")
        finally:
            service.remove_user_entry(added)

        term = "来客"
        while any(item.term == term for item in service.user_entries()):
            term += "〇"
        draft(surface)
        surface.fill(".editor-fields label:first-child input", term)
        assert surface.evaluate(
            "document.querySelectorAll('.tone-point[aria-pressed=true]').length === 0"
        )
        button(surface, "Сохранить запись")
        contains(surface, ".variant .error", "каждой моры")
        assert not any(item.term == term for item in service.user_entries())
        surface.click('.tone-point[aria-label="1. きゃ — низкий"]')
        surface.click('.tone-point[aria-label="2. く — низкий"]')
        button(surface, "Высокий", ".variant button")
        button(surface, "Добавить вариант")
        assert surface.evaluate(
            "document.querySelectorAll('.variant:nth-of-type(2) "
            "[aria-pressed=true].tone-point').length === 0"
        )
        surface.click('.variant:nth-of-type(2) .tone-point[aria-label="1. きゃ — высокий"]')
        surface.click('.variant:nth-of-type(2) .tone-point[aria-label="2. く — низкий"]')
        button(surface, "Сохранить запись")
        shown(surface, '[data-testid="word-count"]')
        contains(surface, ".notice", "Запись сохранена")
        first = next(item for item in service.user_entries() if item.term == term)
        assert first.positions == ("LLH", "HL")
        search = ".search input"
        surface.fill(search, "不存在〇")
        contains(surface, ".empty", "ничего не найдено")
        surface.fill(search, "キャク")
        contains(surface, ".clean-list", term)
        for query in ("不存在〇", "キャク", term):
            surface.fill(search, query)
        contains(surface, ".word-pair", term)
        button(surface, "Изменить", ".word-row button")
        surface.click('.variant .tone-point[aria-label="1. きゃ — высокий"]')
        button(surface, "Низкий", ".variant button")
        button(surface, "Сохранить запись")
        shown(surface, '[data-testid="word-count"]')
        contains(surface, ".notice", "Запись сохранена")
        assert next(item for item in service.user_entries() if item.term == term).positions == (
            "HLL",
            "HL",
        )
        shown(surface, ".word-row")
        surface.click('.word-row button[aria-label^="Удалить"]')
        button(surface, "Удалить", "[role=alertdialog] button")
        contains(surface, ".empty", "ничего не найдено")
        assert not any(item.term == term for item in service.user_entries())
        button(surface, "Закрыть", "footer button")

    _open(exercise, [1100, 760])

    def reopen(surface: QtSurface, dialog: Any, ready: float) -> None:
        saved.append(ready)
        assert surface.evaluate("document.documentElement.dataset.theme === 'dark'")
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
            "import_confirmation",
            "multi_reading_analysis",
            "user_reading_priority",
            "strict_input",
            "filter",
            "create",
            "preview",
            "edit",
            "remove",
        ),
        True,
    ) | {
        "window_ready_seconds": saved,
        "historical_positions": legacy.positions,
        "resources": resources,
    }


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
    from unittest.mock import patch

    before = service.priority()
    with patch.object(_qt.QFileDialog, "getOpenFileName", return_value=(str(archive_path), "")):
        button(surface, "Импортировать файл…")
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
    surface.click(f'button[aria-label="Действия: {title}"]')
    button(surface, "Проверить обновления", f"{selector} button")
    contains(surface, selector, "Обновляется из файла")
    surface.click(f'button[aria-label="Действия: {title}"]')
    button(surface, "Восстановить словарь", f"{selector} button")
    contains(surface, ".notice", "Словарь восстановлен")
    surface.click(f'button[aria-label="Действия: {title}"]')
    button(surface, "Удалить…", f"{selector} button")
    button(surface, "Удалить", "[role=alertdialog] button")
    surface.wait(f"!{element(selector)}")
    assert service.priority() == before
