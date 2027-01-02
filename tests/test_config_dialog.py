import json
import re
import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from queue import Queue
from threading import Event, Thread
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from anki_toolkit import default_config
from anki_toolkit.anki.ui_model import UiModel
from anki_toolkit.core.diagnostics import Trace
from anki_toolkit.dictionaries import DictionaryError, ErrorKind
from anki_toolkit.dictionaries.model import Operation


@pytest.fixture
def dialog_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    for name in ("aqt", "aqt.qt", "aqt.webview", "aqt.theme", "aqt.utils"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    qt = sys.modules["aqt.qt"]

    class Dialog:
        def __init__(self, parent: Any) -> None:
            self.parent = parent
            self.setWindowTitle = Mock()
            self.setMinimumSize = Mock()
            self.resize = Mock()
            self.palette = Mock()
            self.setPalette = Mock()

        def done(self, result: int) -> None:
            self.result = result

        def parentWidget(self) -> Any:
            return getattr(self, "parent", None)

    monkeypatch.setattr(qt, "QPalette", Mock(), raising=False)
    monkeypatch.setattr(qt, "QColor", Mock(), raising=False)
    monkeypatch.setattr(qt, "QDialog", Dialog, raising=False)
    spec = spec_from_file_location(
        "anki_toolkit.anki.config_dialog",
        Path(__file__).parents[1] / "src/anki_toolkit/anki/config_dialog.py",
    )
    assert spec is not None
    assert spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Window:
    def __init__(self, *, visible: bool = True, enabled: bool = True) -> None:
        self.visible = visible
        self.enabled = enabled
        self.parent: _Window | None = None
        self.editor: Any = None

    def isVisible(self) -> bool:
        return self.visible

    def isEnabled(self) -> bool:
        return self.enabled

    def setEnabled(self, enabled: bool) -> None:
        self.enabled = enabled

    def parentWidget(self) -> "_Window | None":
        return self.parent


def test_local_clipboard_license_file_and_external_link(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    dialog.locale = "ru"
    clipboard = Mock()
    monkeypatch.setattr(
        module._qt, "QApplication", SimpleNamespace(clipboard=lambda: clipboard), raising=False
    )
    picker = Mock()
    picker.getSaveFileName.return_value = (str(tmp_path / "license"), "Text (*.txt)")
    picker.getOpenFileName.return_value = ("", "")
    monkeypatch.setattr(module._qt, "QFileDialog", picker, raising=False)
    opened = []
    monkeypatch.setattr(
        module._qt,
        "QDesktopServices",
        SimpleNamespace(openUrl=lambda url: opened.append(url.toString()) or True),
        raising=False,
    )
    monkeypatch.setattr(
        module._qt, "QUrl", lambda value: SimpleNamespace(toString=lambda: value), raising=False
    )
    assert dialog._local("copyText", {"text": "Лицензия"}) is None
    clipboard.setText.assert_called_once_with("Лицензия")
    assert dialog._local("saveText", {"text": "Лицензия", "name": "../terms"}) == str(
        tmp_path / "license.txt"
    )
    assert (tmp_path / "license.txt").read_text(encoding="utf8") == "Лицензия"
    picker.getSaveFileName.assert_called_once_with(
        dialog, "Сохранить текст", "terms", "Текстовый файл (*.txt)"
    )
    assert dialog._local("openUrl", {"url": "https://hub.aivis-project.com/aivm-models/x"}) is None
    assert dialog._local("audioFile", {"model": True}) == ""
    picker.getOpenFileName.assert_called_with(dialog, "Выберите файл AIVMX", "", "*.aivmx")
    assert dialog._local("audioFile", {"model": False}) == ""
    picker.getOpenFileName.assert_called_with(dialog, "Выберите файл AivisSpeech Engine")
    assert opened == ["https://hub.aivis-project.com/aivm-models/x"]
    for action, args in (
        ("copyText", {"text": 1}),
        ("saveText", {"text": "x", "name": 1}),
        ("openUrl", {"url": "http://example.org"}),
        ("openUrl", {"url": "javascript:alert(1)"}),
    ):
        with pytest.raises(ValueError):
            dialog._local(action, args)


def test_save_text_localizes_dialog_and_confirms_appended_suffix_overwrite(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    dialog.locale = "en"
    picker = Mock()
    picker.getSaveFileName.return_value = (str(tmp_path / "terms.old"), "")
    monkeypatch.setattr(module._qt, "QFileDialog", picker, raising=False)
    existing = tmp_path / "terms.old.txt"
    existing.write_text("old", encoding="utf8")
    question = Mock(return_value=0)
    box = SimpleNamespace(
        StandardButton=SimpleNamespace(Yes=1, No=0),
        question=question,
    )
    monkeypatch.setattr(module._qt, "QMessageBox", box, raising=False)
    assert dialog._local("saveText", {"text": "new", "name": "terms.txt"}) is None
    assert existing.read_text(encoding="utf8") == "old"
    picker.getSaveFileName.assert_called_once_with(
        dialog, "Save text", "terms.txt", "Text file (*.txt)"
    )
    question.assert_called_once_with(
        dialog,
        "Save text",
        "The file already exists. Replace it?\nterms.old.txt",
        1,
        0,
    )
    question.return_value = 1
    assert dialog._local("saveText", {"text": "new", "name": "terms.txt"}) == str(existing)
    assert existing.read_text(encoding="utf8") == "new"


def _top_level(monkeypatch: pytest.MonkeyPatch, module: ModuleType, *windows: Any) -> None:
    monkeypatch.setattr(
        module._qt,
        "QApplication",
        SimpleNamespace(topLevelWidgets=lambda: list(windows)),
        raising=False,
    )


def _pending_fill(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, rid: int, group: str = "fill"
) -> tuple[Any, _Window, _Window, list[Callable[[], None]], Any]:
    dialog = object.__new__(module.ConfigDialog)
    dialog.alive = True
    dialog.window_id = "window"
    dialog.locale = "ru"
    dialog.plan = None
    dialog.jobs = {}
    dialog.import_confirmation = None
    dialog.blocked_windows = []
    dialog.pending_fill = None
    callbacks: list[Callable[[], None]] = []
    editor = SimpleNamespace(note=object(), call_after_note_saved=callbacks.append)
    browser = _Window()
    browser.editor = editor
    other = _Window()
    _top_level(monkeypatch, module, browser, other)
    dialogs = SimpleNamespace(getInstance=lambda name: browser if name == "Browser" else None)
    monkeypatch.setattr(module._aqt, "dialogs", dialogs, raising=False)
    taskman = SimpleNamespace(run_in_background=Mock())
    monkeypatch.setattr(module._aqt, "mw", SimpleNamespace(taskman=taskman), raising=False)
    dialog._send = Mock()
    dialog._start(rid, group, lambda op: None)
    assert not browser.enabled
    assert not other.enabled
    assert dialog.pending_fill == rid
    assert len(callbacks) == 1
    return dialog, browser, other, callbacks, taskman


def test_native_language_and_theme_lifetime(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = dialog_module
    hooks = SimpleNamespace(theme_did_change=[], av_player_will_play=[])
    monkeypatch.setattr(module._aqt, "gui_hooks", hooks, raising=False)
    monkeypatch.setattr(module._aqt, "mw", Mock(), raising=False)
    monkeypatch.setattr(module._qt, "QVBoxLayout", Mock(), raising=False)
    monkeypatch.setattr(module._webview, "AnkiWebView", Mock(), raising=False)
    monkeypatch.setattr(module._theme, "theme_manager", Mock(night_mode=True), raising=False)
    language = ModuleType("anki.lang")
    monkeypatch.setattr(language, "current_lang", "zh_CN", raising=False)
    monkeypatch.setitem(sys.modules, "anki.lang", language)
    picker = Mock()
    picker.getOpenFileName.return_value = ("", "")
    monkeypatch.setattr(module._qt, "QFileDialog", picker, raising=False)
    dialog = module.ConfigDialog("addon", "assets", tmp_path, default_config(), lambda: False)
    head = dialog.web.stdHtml.call_args.kwargs["head"]
    assert 'dataset.theme="dark"' in head
    dialog.web.page().setBackgroundColor.assert_called_once()
    assert 'name="anki-toolkit-locale" content="zh-Hans"' in head
    assert hooks.theme_did_change == [dialog._theme_changed]
    hooks.theme_did_change[0]()
    script = dialog.web.eval.call_args.args[0]
    assert "anki-toolkit:theme" in script
    assert "detail:true" in script
    module._theme.theme_manager.night_mode = False
    hooks.theme_did_change[0]()
    script = dialog.web.eval.call_args.args[0]
    assert "detail:false" in script
    assert module._qt.QColor.call_args_list[-1].args == ("#ffffff",)
    assert dialog.web.page().setBackgroundColor.call_count == 3
    assert dialog.setPalette.call_count == 3
    result = dialog._bridge('anki-toolkit:{"id":1,"action":"import","args":{}}')
    assert result == {"ok": True, "value": None}
    picker.getOpenFileName.assert_called_once_with(
        dialog,
        "选择词典压缩包、JMdict XML 或词频 TSV 文件",
        "",
        "词典 (*.zip *.xml *.gz *.jmdict *.tsv);;所有文件 (*)",
    )
    assert dialog._local("audioFile", {"model": True}) == ""
    assert dialog._local("audioFile", {"model": False}) == ""
    assert "profile" in dialog._local("initialize", {})
    hooks.av_player_will_play[0](None)
    assert "interruptPreview" in dialog.web.eval.call_args.args[0]
    player = SimpleNamespace(current_player=object())
    monkeypatch.setitem(sys.modules, "aqt.sound", SimpleNamespace(av_player=player))
    assert not dialog._local("canPreview", {})
    player.current_player = None
    assert dialog._local("canPreview", {})
    module._aqt.mw.addonManager.addonsFolder.return_value = str(tmp_path)
    dialog._start = Mock()
    assert (
        dialog._dispatch('anki-toolkit:{"id":2,"action":"audio","args":{"operation":"stats"}}')
        is None
    )
    assert dialog._start.call_args.args[:2] == (2, "audio")
    assert module._failure(module.AudioError("voice", "Сбой"))["error"]["kind"] == "audio.voice"
    reasoned = module._failure(module.AudioError("model", "Сбой", reason="audioHubChanged"))
    assert reasoned["error"]["reason"] == "audioHubChanged"
    dialog.done(0)
    dialog.done(1)
    assert dialog.result == 0
    assert not hooks.theme_did_change
    dialog.web.cleanup.assert_called_once()


def test_localized_open_warnings(
    dialog_module: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    warning = Mock()
    monkeypatch.setattr(module._aqt, "mw", Mock(), raising=False)
    monkeypatch.setattr(module._utils, "showWarning", warning, raising=False)
    monkeypatch.setattr(module, "_ASSETS", tmp_path)
    monkeypatch.setattr(module, "host_locale", lambda: "en")
    assert module._config_for_window(default_config) is None
    warning.assert_called_once_with(
        "The installed package is missing window resources.", parent=module._aqt.mw
    )
    assert module._config_for_window(Mock(side_effect=ValueError("ошибка"))) is None
    warning.assert_called_with("Anki could not read the add-on settings.", parent=module._aqt.mw)
    assert (
        module._config_for_window(
            lambda: module.Config.from_mapping({"display": {"outline_width": -1}})
        )
        is None
    )
    warning.assert_called_with(
        "display.outline_width: The value must be between 0.0 and 8.0.", parent=module._aqt.mw
    )
    for name in module._ASSET_NAMES:
        (tmp_path / name).touch()
    assert module._config_for_window(default_config) == default_config()


@pytest.mark.parametrize("stage", ["write", "publish", "concurrent"])
def test_initial_config_is_published_once(
    tmp_path: Path, dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    destination = tmp_path / "config.json"
    if stage == "concurrent":
        link = Path.hardlink_to

        def concurrent(path: Path, candidate: Path) -> None:
            path.write_text("Пользовательская конфигурация", "utf-8")
            link(path, candidate)

        with monkeypatch.context() as patch:
            patch.setattr(Path, "hardlink_to", concurrent)
            dialog_module._initialize_defaults(destination)
        dialog_module._initialize_defaults(destination)
        assert destination.read_text("utf-8") == "Пользовательская конфигурация"
    else:

        def failed_write(_: Any, stream: Any, **_kwargs: Any) -> None:
            stream.write("{")
            raise OSError("Искусственный сбой записи")

        def failed_link(_path: Path, _candidate: Path) -> None:
            raise OSError("Искусственный сбой публикации")

        with monkeypatch.context() as patch:
            if stage == "write":
                patch.setattr(json, "dump", failed_write)
            else:
                patch.setattr(Path, "hardlink_to", failed_link)
            with pytest.raises(OSError, match="Искусственный сбой"):
                dialog_module._initialize_defaults(destination)
        assert not list(tmp_path.iterdir())
        dialog_module._initialize_defaults(destination)
        assert json.loads(destination.read_text("utf-8")) == default_config().to_mapping()
    assert list(tmp_path.iterdir()) == [destination]


def test_projection_failure_still_answers_the_window(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    replies: list[tuple[str, dict]] = []
    dialog._send = lambda event, data: replies.append((event, data))
    dialog.alive = True
    dialog.locale = "en"
    dialog.jobs = {}
    dialog.last_id = 0

    def broken(reply: dict, _locale: str) -> dict:
        # Сбой посреди проекции: часть полей уже заменена.
        reply["value"]["sources"][0]["title"] = "Переведено"
        raise ValueError("Каталог недоступен")

    monkeypatch.setattr(module, "localize", broken)
    done: Future = Future()
    done.set_result({"sources": [{"id": "user", "title": "Пользовательский словарь"}]})
    dialog._finish(7, Event(), None, done)
    assert replies == [
        (
            "reply",
            {
                "id": 7,
                "ok": True,
                "value": {"sources": [{"id": "user", "title": "Пользовательский словарь"}]},
            },
        )
    ]
    assert dialog._bridge('anki-toolkit:{"id":1,"action":"nope","args":{}}') == {
        "ok": False,
        "error": {"kind": "invalid_input", "message": "Неизвестная операция."},
    }
    assert not dialog.jobs


def test_finish_while_stopped_records_trace_without_reply(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anki_toolkit.anki.lifetime import Lifetime

    life = Lifetime()
    assert life.stop()
    monkeypatch.setattr(dialog_module, "lifetime", life)
    dialog = object.__new__(dialog_module.ConfigDialog)
    dialog.alive = True
    dialog.window_id = 1
    dialog.jobs = {7: ("mutation", Event())}
    replies = []
    dialog._send = lambda event, data: replies.append((event, data))
    trace = Trace()
    trace.event("bridge", "start", window=1, rid=7, group="mutation")
    done: Future = Future()
    done.set_result("ok")
    dialog._finish(7, Event(), trace, done)
    assert replies == []
    assert not trace.pending
    assert not dialog.jobs


def test_import_job_resolves_only_its_own_confirmation_and_reports_commit(
    dialog_module: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = tmp_path / "dictionary.xml"

    def write(gloss: str) -> None:
        archive.write_text(
            "<JMdict><entry><ent_seq>1</ent_seq><r_ele><reb>ご</reb></r_ele>"
            f"<sense><gloss>{gloss}</gloss></sense></entry></JMdict>",
            "utf-8",
        )

    model = UiModel(tmp_path / "data")
    write("first")
    original = model.service.import_archive(archive).installation.archive.sha256
    write("second")
    dialog = object.__new__(dialog_module.ConfigDialog)
    replies: list[tuple[str, dict]] = []
    dialog._send = lambda event, data: replies.append((event, data))
    dialog.model = model
    dialog.plan = None
    dialog.alive = True
    dialog.locale = "ru"
    dialog.jobs = {}
    dialog.import_confirmation = None

    queue: Queue[Callable[[], None]] = Queue()
    with ThreadPoolExecutor(max_workers=1) as pool:
        jobs: list[Future] = []

        def background(execute: Callable, finish: Callable, *, uses_collection: bool) -> None:
            assert not uses_collection
            future = pool.submit(execute)
            jobs.append(future)
            future.add_done_callback(lambda result: queue.put(lambda: finish(result)))

        monkeypatch.setattr(
            dialog_module._aqt,
            "mw",
            SimpleNamespace(
                taskman=SimpleNamespace(run_on_main=queue.put, run_in_background=background)
            ),
            raising=False,
        )

        def dispatch_until(event: str, rid: int) -> dict:
            while not any(kind == event and data["id"] == rid for kind, data in replies):
                queue.get(timeout=5)()
            return next(data for kind, data in replies if kind == event and data["id"] == rid)

        def start(rid: int) -> None:
            dialog._start(
                rid, "mutation", lambda operation: dialog._import(rid, archive, None, operation)
            )
            assert dispatch_until("confirmImport", rid)["source"] == "jmdict"

        start(1)
        try:
            with pytest.raises(ValueError, match="текущей операции"):
                dialog._start(2, "mutation", lambda op: None)
            dialog._local("cancel", {"id": 2})
            assert dialog._busy("mutation")
            assert not jobs[0].done()
        finally:
            dialog._local("cancel", {"id": 1})
        assert dispatch_until("reply", 1)["error"]["kind"] == "cancelled"
        assert not dialog._busy("mutation")
        assert model.service.verify("jmdict").archive.sha256 == original

        start(3)
        try:
            with pytest.raises(ValueError, match="Нет ожидающего подтверждения"):
                dialog._local("importDecision", {"id": 1, "confirmed": True})
            assert not jobs[1].done()
        finally:
            dialog._local("importDecision", {"id": 3, "confirmed": True})
        jobs[1].result(timeout=5)
        dialog._local("cancel", {"id": 3})
        assert dispatch_until("reply", 3)["ok"]
        assert not dialog._busy("mutation")
        assert model.service.verify("jmdict").archive.sha256 != original

        archive = tmp_path / "jpn.tsv"
        archive.write_text("1\tjpn\t雪が降る。\n", encoding="utf-8")
        model.service.import_archive(archive, source_id="tatoeba-jpn")
        archive.write_text("2\tjpn\t雨が降る。\n", encoding="utf-8")
        dialog._start(4, "mutation", lambda op: dialog._import(4, archive, None, op))
        try:
            origin = dispatch_until("confirmImport", 4)
            assert origin == {"id": 4, "source": "jpn.tsv", "origin": True}
            replies.clear()
            decision = {"id": 4, "confirmed": True, "origin": True}
            dialog._local("importDecision", decision)
            replacement = dispatch_until("confirmImport", 4)
            assert replacement == {"id": 4, "source": "tatoeba-jpn", "origin": False}
            with pytest.raises(ValueError, match="Нет ожидающего подтверждения"):
                dialog._local("importDecision", decision)
            dialog._local("importDecision", {**decision, "origin": False})
            assert dispatch_until("reply", 4)["ok"]
        finally:
            dialog._local("cancel", {"id": 4})


def test_register_card_assets_and_live_config(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    manager = Mock()
    manager.addonFromModule.return_value = "пакет"
    manager.addonsFolder.return_value = str(tmp_path)
    manager.getConfig.return_value = default_config().to_mapping()
    monkeypatch.setattr(
        dialog_module._aqt, "mw", SimpleNamespace(addonManager=manager), raising=False
    )
    monkeypatch.setattr(dialog_module, "resources_dir", lambda: tmp_path / "resources")
    assets = tmp_path / "resources" / "configuration"
    assets.mkdir(parents=True)
    for name in dialog_module._ASSET_NAMES:
        (assets / name).touch()
    monkeypatch.setattr(dialog_module, "_ASSETS", assets)
    register = Mock()
    monkeypatch.setattr(dialog_module.card_pitch, "register", register)
    links: list[str] = []
    hooks = SimpleNamespace(top_toolbar_did_init_links=[], addon_manager_will_install_addon=[])
    monkeypatch.setattr(dialog_module._aqt, "gui_hooks", hooks, raising=False)
    dialog_module.register("test")
    toolbar = Mock()
    toolbar.create_link.return_value = "link"
    hooks.top_toolbar_did_init_links[0](links, toolbar)
    assert links == ["link"]
    timer = Mock()
    monkeypatch.setattr(dialog_module._qt, "QTimer", timer, raising=False)
    monkeypatch.setattr(
        dialog_module._qt,
        "Qt",
        SimpleNamespace(WindowModality=SimpleNamespace(WindowModal=0)),
        raising=False,
    )
    callback = toolbar.create_link.call_args.args[2]
    callback()
    timer.singleShot.assert_called_once_with(0, manager.setConfigAction.call_args.args[1])
    toolbar.create_link.assert_called_once_with(
        "anki-toolkit-config",
        "Anki Toolkit",
        callback,
        id="anki-toolkit-config",
    )
    addon, pattern = manager.setWebExports.call_args.args
    assert addon == "пакет"
    assert re.fullmatch(pattern, "resources/card-pitch/card-pitch.js")
    assert re.fullmatch(pattern, "resources/card-pitch/card-pitch.css")
    assert not re.fullmatch(pattern, "resources/card-pitch/configuration.js")
    assert not re.fullmatch(pattern, "resources/card-pitch/card-pitch.js.map")
    get_config, get_path, url, assets = register.call_args.args
    assert url.endswith("/resources/card-pitch")
    assert assets == tmp_path / "resources/card-pitch"
    assert get_path(get_config()) == dialog_module.dictionary_directory(tmp_path)
    manager.getConfig.return_value["dictionaries"]["data_dir"] = str(tmp_path / "personal")
    assert get_path(get_config()) == tmp_path / "personal"
    dialog = Mock()
    monkeypatch.setattr(dialog_module, "ConfigDialog", dialog)
    open_window = manager.setConfigAction.call_args.args[1]
    dialog.return_value.exec.side_effect = open_window
    open_window()
    dialog.assert_called_once()
    dialog.return_value.raise_.assert_called_once()
    dialog.return_value.activateWindow.assert_called_once()
    dialog.return_value.setWindowModality.assert_called_once_with(0)
    dialog.return_value.exec.assert_called_once()
    dialog.return_value.deleteLater.assert_called_once()
    claim = dialog.call_args.args[-1]
    clock = iter((0, 3599, 3600))
    monkeypatch.setattr(dialog_module, "monotonic", lambda: next(clock))
    assert claim()
    dialog.return_value.exec.side_effect = None
    open_window()
    assert dialog.call_count == 2
    assert not dialog.call_args.args[-1]()
    assert dialog.call_args.args[-1]()
    manager.getConfig.return_value = None
    with pytest.raises(ValueError):
        get_config()


def test_install_waits_for_resources_and_stays_retired():
    from anki_toolkit.anki.lifetime import Lifetime

    life = Lifetime()
    cancel = Event()
    with life.use(cancel) as admitted:
        assert admitted
        assert not life.stop(timeout=0)
        assert cancel.is_set()
    assert life.stop(timeout=0)
    with life.use() as admitted:
        assert not admitted


def test_install_guard_retries_only_own_addon(dialog_module, monkeypatch):
    manager = Mock()
    hooks = []
    monkeypatch.setattr(
        dialog_module._aqt,
        "gui_hooks",
        SimpleNamespace(addon_manager_will_install_addon=hooks),
        raising=False,
    )
    life = Mock()
    life.stop.side_effect = [False, True]
    monkeypatch.setattr(dialog_module, "lifetime", life)
    mw = Mock()
    monkeypatch.setattr(dialog_module._aqt, "mw", mw, raising=False)
    current = Mock()
    dialog_module._guard_install(manager, "123", current)
    (hook,) = hooks
    hook(manager, "456")
    hook(Mock(), "123")
    life.stop.assert_not_called()
    mw.taskman.run_on_main.assert_not_called()
    with pytest.raises(TimeoutError):
        hook(manager, "123")
    mw.taskman.run_on_main.assert_called_once()
    close = mw.taskman.run_on_main.call_args.args[0]
    current.assert_not_called()
    close()
    current.return_value.done.assert_called_once_with(0)
    current.return_value = None
    close()
    hooks.remove(hook)
    (retry,) = hooks
    retry(manager, "123")
    assert life.stop.call_count == 2


def test_install_guard_restores_hook_while_native_playback_stops(dialog_module, monkeypatch):
    manager = Mock()
    hooks = []
    monkeypatch.setattr(
        dialog_module._aqt,
        "gui_hooks",
        SimpleNamespace(addon_manager_will_install_addon=hooks),
        raising=False,
    )
    life = Mock()
    life.stop.return_value = True
    monkeypatch.setattr(dialog_module, "lifetime", life)
    mw = Mock()
    monkeypatch.setattr(dialog_module._aqt, "mw", mw, raising=False)
    current = Mock()
    playing = [True]

    def stop_audio():
        return False if playing[0] else None

    dialog_module._guard_install(manager, "123", current, stop_audio)
    (hook,) = hooks
    with pytest.raises(TimeoutError, match="остановку воспроизведения"):
        hook(manager, "123")
    hooks.remove(hook)
    assert hooks == [hook]
    life.stop.assert_not_called()
    current.assert_not_called()
    mw.taskman.run_on_main.assert_not_called()

    playing[0] = False
    hook(manager, "123")
    life.stop.assert_called_once()
    close = mw.taskman.run_on_main.call_args.args[0]
    close()
    current.return_value.done.assert_called_once_with(0)


def test_install_guard_waits_for_background_stop_result(dialog_module, monkeypatch):
    manager = Mock()
    hooks = []
    monkeypatch.setattr(
        dialog_module._aqt,
        "gui_hooks",
        SimpleNamespace(addon_manager_will_install_addon=hooks),
        raising=False,
    )
    life = Mock()
    life.stop.return_value = True
    monkeypatch.setattr(dialog_module, "lifetime", life)
    monkeypatch.setattr(dialog_module, "current_thread", lambda: object())
    monkeypatch.setattr(dialog_module, "main_thread", lambda: object())
    mw = Mock()
    mw.taskman.run_on_main.side_effect = lambda callback: callback()
    monkeypatch.setattr(dialog_module._aqt, "mw", mw, raising=False)
    current = Mock()
    playing = [True]

    def stop_audio():
        return False if playing[0] else None

    dialog_module._guard_install(manager, "123", current, stop_audio)
    (hook,) = hooks
    with pytest.raises(TimeoutError, match="остановку воспроизведения"):
        hook(manager, "123")
    assert hooks == [hook, hook]
    life.stop.assert_not_called()
    mw.taskman.run_on_main.assert_called_once()
    hooks.remove(hook)
    assert hooks == [hook]

    mw.taskman.run_on_main.reset_mock()
    playing[0] = False
    hook(manager, "123")
    life.stop.assert_called_once()
    assert mw.taskman.run_on_main.call_count == 2
    current.return_value.done.assert_called_once_with(0)


def test_install_guard_bounds_background_stop_wait(dialog_module, monkeypatch):
    manager = Mock()
    hooks = []
    monkeypatch.setattr(
        dialog_module._aqt,
        "gui_hooks",
        SimpleNamespace(addon_manager_will_install_addon=hooks),
        raising=False,
    )
    life = Mock()
    monkeypatch.setattr(dialog_module, "lifetime", life)
    monkeypatch.setattr(dialog_module, "_INSTALL_STOP_TIMEOUT", 0.05)
    monkeypatch.setattr(dialog_module, "current_thread", lambda: object())
    monkeypatch.setattr(dialog_module, "main_thread", lambda: object())
    mw = Mock()
    monkeypatch.setattr(dialog_module._aqt, "mw", mw, raising=False)
    stop_audio = Mock(return_value=None)
    dialog_module._guard_install(manager, "123", Mock(), stop_audio)
    (hook,) = hooks
    with pytest.raises(TimeoutError, match="остановку воспроизведения"):
        hook(manager, "123")
    assert hook in hooks
    stop_audio.assert_not_called()
    life.stop.assert_not_called()
    mw.taskman.run_on_main.assert_called_once()


def test_install_guard_cancels_expired_stop_and_keeps_audio_usable(dialog_module, monkeypatch):
    manager = Mock()
    hooks = []
    monkeypatch.setattr(
        dialog_module._aqt,
        "gui_hooks",
        SimpleNamespace(addon_manager_will_install_addon=hooks),
        raising=False,
    )
    life = Mock()
    life.stop.return_value = True
    monkeypatch.setattr(dialog_module, "lifetime", life)
    monkeypatch.setattr(dialog_module, "_INSTALL_STOP_TIMEOUT", 0.05)
    monkeypatch.setattr(dialog_module, "current_thread", lambda: object())
    monkeypatch.setattr(dialog_module, "main_thread", lambda: object())
    mw = Mock()
    monkeypatch.setattr(dialog_module._aqt, "mw", mw, raising=False)
    current = Mock()
    current.return_value = None
    audio = SimpleNamespace(enabled=True)

    def shutdown():
        if not audio.enabled:
            return False
        audio.enabled = False
        return True

    stop_audio = Mock(wraps=shutdown)
    dialog_module._guard_install(manager, "123", current, stop_audio)
    (hook,) = hooks
    with pytest.raises(TimeoutError, match="остановку воспроизведения"):
        hook(manager, "123")
    assert hook in hooks
    assert audio.enabled
    stop_audio.assert_not_called()
    life.stop.assert_not_called()

    callback = mw.taskman.run_on_main.call_args.args[0]
    callback()
    assert audio.enabled
    stop_audio.assert_not_called()
    hooks.remove(hook)
    mw.taskman.run_on_main.side_effect = lambda callback: callback()
    hook(manager, "123")
    assert not audio.enabled
    stop_audio.assert_called_once()
    life.stop.assert_called_once()


def test_install_guard_waits_for_started_background_stop(dialog_module, monkeypatch):
    manager = Mock()
    hooks = []
    monkeypatch.setattr(
        dialog_module._aqt,
        "gui_hooks",
        SimpleNamespace(addon_manager_will_install_addon=hooks),
        raising=False,
    )
    life = Mock()
    life.stop.return_value = True
    monkeypatch.setattr(dialog_module, "lifetime", life)
    monkeypatch.setattr(dialog_module, "_INSTALL_STOP_TIMEOUT", 0.05)
    monkeypatch.setattr(dialog_module, "current_thread", lambda: object())
    monkeypatch.setattr(dialog_module, "main_thread", lambda: object())
    mw = Mock()
    monkeypatch.setattr(dialog_module._aqt, "mw", mw, raising=False)
    threads = []

    def schedule(callback):
        thread = Thread(target=callback)
        thread.start()
        threads.append(thread)

    mw.taskman.run_on_main.side_effect = schedule
    current = Mock()
    current.return_value = None
    started = Event()
    release = Event()

    def shutdown():
        started.set()
        assert release.wait(5)
        return True

    stop_audio = Mock(wraps=shutdown)
    dialog_module._guard_install(manager, "123", current, stop_audio)
    (hook,) = hooks
    errors = []

    def invoke():
        try:
            hook(manager, "123")
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=invoke)
    worker.start()
    try:
        assert started.wait(5)
        worker.join(0.2)
        assert worker.is_alive()
    finally:
        release.set()
        worker.join(5)
        for thread in threads:
            thread.join(5)
    assert not worker.is_alive()
    assert errors == []
    stop_audio.assert_called_once()
    life.stop.assert_called_once()


def test_import_interrupted_before_gui_reply(dialog_module):
    pending = Future()
    assert not dialog_module._answer(pending, dialog_module.Operation(cancelled=lambda: True))
    assert not pending.done()


def test_launcher_restores_path_and_rejects_duplicate(dialog_module, monkeypatch):
    launcher = Path(__file__).parents[1] / "src/anki_toolkit/anki/launcher.py"
    spec = spec_from_file_location("123", launcher)
    assert spec is not None
    assert spec.loader is not None
    with pytest.raises(ImportError, match="дубликаты"):
        spec.loader.exec_module(module_from_spec(spec))
    register = Mock()
    monkeypatch.setattr(dialog_module, "register", register)
    monkeypatch.setitem(sys.modules, "anki_toolkit.anki.config_dialog", dialog_module)
    monkeypatch.delitem(sys.modules, "anki_toolkit")
    original = list(sys.path)
    monkeypatch.setattr(sys, "path", list(original))
    spec.loader.exec_module(module_from_spec(spec))
    register.assert_called_once_with("123")
    assert sys.path == original


@pytest.mark.parametrize("command", ["x" * 256001, "{}", '{"id":0,"action":"close","args":{}}'])
def test_bridge_rejects_invalid_envelope(dialog_module, command):
    with pytest.raises(ValueError):
        dialog_module._request(command, 0)


@pytest.mark.parametrize("event", ["reject", "bridge"])
def test_retired_window_closes_without_dispatch(dialog_module, monkeypatch, event):
    from anki_toolkit.anki.lifetime import Lifetime

    life = Lifetime()
    monkeypatch.setattr(dialog_module, "lifetime", life)
    dialog = object.__new__(dialog_module.ConfigDialog)
    dialog.ready = True
    dialog.done = Mock()
    dialog._dispatch = Mock()
    dialog.alive = True
    dialog.web = Mock()
    assert life.stop()
    dialog._send("theme", True)
    dialog.web.eval.assert_not_called()
    if event == "reject":
        dialog.reject()
    else:
        assert dialog._bridge('anki-toolkit:{"id":2,"action":"save","args":{}}') is None
    dialog.done.assert_called_once_with(0)
    dialog._dispatch.assert_not_called()


def test_save_waits_for_background_install(dialog_module, monkeypatch):
    dialog = object.__new__(dialog_module.ConfigDialog)
    dialog.addon = "123"
    dialog.jobs = {}
    dialog.config = default_config()
    data = dialog.config.to_mapping()
    data["display"]["padding"] = 13.0
    mw = Mock()
    monkeypatch.setattr(dialog_module._aqt, "mw", mw, raising=False)
    mw.progress.busy.return_value = 1
    with pytest.raises(ValueError, match="Дождитесь"):
        dialog._local("saveConfig", {"config": data})
    mw.addonManager.writeConfig.assert_not_called()
    mw.progress.busy.return_value = 0
    mw.addonManager.getConfig.return_value = data
    assert dialog._local("saveConfig", {"config": data}) == data
    mw.addonManager.writeConfig.assert_called_once_with("123", data)
    assert dialog.config.to_mapping() == data


def test_import_tatoeba_uses_explicit_source_choice_from_window(
    dialog_module: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "jpn.tsv"
    path.write_bytes("1\tjpn\t雪が降る。\n".encode())
    dialog = object.__new__(dialog_module.ConfigDialog)
    dialog.alive = True
    dialog.last_id = 0
    dialog.jobs = {}
    dialog.locale = "ru"
    dialog.model = UiModel(tmp_path / "data")

    def decline(event: str, data: dict) -> None:
        assert event == "confirmImport"
        assert data == {"id": 1, "source": path.name, "origin": True}
        dialog._local("importDecision", {"id": 1, "origin": True, "confirmed": False})

    monkeypatch.setattr(
        dialog_module._aqt,
        "mw",
        SimpleNamespace(taskman=SimpleNamespace(run_on_main=lambda callback: callback())),
        raising=False,
    )
    dialog._send = decline
    with pytest.raises(DictionaryError) as failure:
        dialog._import(1, path, None, Operation())
    assert failure.value.kind == ErrorKind.CANCELLED

    picker = SimpleNamespace(getOpenFileName=lambda *args: (str(path), ""))
    monkeypatch.setattr(dialog_module._qt, "QFileDialog", picker, raising=False)
    started: dict[str, Any] = {}
    dialog._start = lambda rid, group, execute: started.update(execute=execute)
    assert (
        dialog._dispatch('anki-toolkit:{"id":2,"action":"import","args":{"id":"tatoeba-jpn"}}')
        is None
    )
    result = started["execute"](Operation())
    source = result["installation"]["source"]
    assert source["id"] == "tatoeba-jpn"
    assert source["origin"] == "https://tatoeba.org/en/downloads"
    assert source["license"] == "CC BY 2.0 FR"
    assert source["attribution"] == "Tatoeba contributors"
    assert dialog.model.service.verify("tatoeba-jpn").source.id == "tatoeba-jpn"


def test_note_types_and_rule_validation_use_the_active_collection(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    model = {
        "id": 10,
        "name": "Японский",
        "flds": [
            {"id": 101, "name": "Слово"},
            {"id": 102, "name": "Чтение"},
            {"id": 103, "name": "Частотность"},
        ],
    }
    mw = SimpleNamespace(
        col=SimpleNamespace(
            crt=123,
            models=SimpleNamespace(all=lambda: [model]),
            decks=SimpleNamespace(
                all_names_and_ids=lambda **kw: [SimpleNamespace(id=7, name="日本語")]
            ),
            db=SimpleNamespace(all=lambda *_: [(7, 10)]),
        ),
        pm=SimpleNamespace(profileFolder=lambda: r"C:\profiles\study"),
    )
    monkeypatch.setattr(module._aqt, "mw", mw, raising=False)
    context = module._note_types()
    (note_type,) = context["types"]
    assert context == module._note_types()
    assert note_type["model"] == "10"
    assert note_type["fields"] == ["Слово", "Чтение", "Частотность"]
    scope = context["collection"]
    raw = {
        "collection": scope,
        "deck": "7",
        "model": "10",
        "name": "Японский",
        "schema": note_type["schema"],
        "source": "Слово",
        "targets": ["Частотность"],
        "prefix": "Частотность",
    }
    old = default_config()
    saved = module.Config.from_mapping({"frequency": {"rules": [raw], "overwrite": True}})
    module._validate_rules(old, saved)
    module._validate_rules(saved, old)
    unknown_rule = module.Config.from_mapping({"frequency": {"rules": [raw | {"model": "99"}]}})
    with pytest.raises(ValueError, match="Тип заметки или его поля изменились"):
        module._validate_rules(old, unknown_rule)
    foreign = module.Config.from_mapping(
        {"frequency": {"rules": [raw | {"collection": "other-profile"}]}}
    )
    with pytest.raises(ValueError, match="другой коллекции"):
        module._validate_rules(old, foreign)
    renamed = module.Config.from_mapping({"frequency": {"rules": [raw | {"name": "Старое имя"}]}})
    with pytest.raises(ValueError, match="Тип заметки или его поля изменились"):
        module._validate_rules(old, renamed)
    model["flds"] = [{"id": 101, "name": "Слово"}, {"id": 103, "name": "Частотность"}]
    with pytest.raises(ValueError, match="Тип заметки или его поля изменились"):
        module._validate_rules(old, saved)
    module._validate_rules(saved, old)


def test_rule_validation_accepts_deck_without_current_cards(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    model = {
        "id": 10,
        "name": "Японский",
        "flds": [{"id": 101, "name": "Слово"}, {"id": 102, "name": "Частотность"}],
    }
    mw = SimpleNamespace(
        col=SimpleNamespace(
            crt=123,
            models=SimpleNamespace(all=lambda: [model]),
            decks=SimpleNamespace(
                all_names_and_ids=lambda **kw: [SimpleNamespace(id=7, name="日本語")]
            ),
            db=SimpleNamespace(all=lambda *_: []),
        ),
        pm=SimpleNamespace(profileFolder=lambda: r"C:\profiles\study"),
    )
    monkeypatch.setattr(module._aqt, "mw", mw, raising=False)
    context = module._note_types()
    assert context["decks"] == [{"id": "7", "name": "日本語", "models": []}]
    saved = module.Config.from_mapping(
        {
            "frequency": {
                "rules": [
                    {
                        "collection": context["collection"],
                        "deck": "7",
                        "model": "10",
                        "name": "Японский",
                        "schema": context["types"][0]["schema"],
                        "source": "Слово",
                        "targets": ["Частотность"],
                        "prefix": None,
                    }
                ]
            }
        }
    )
    module._validate_rules(default_config(), saved)


def test_note_types_dispatch_runs_in_background(dialog_module) -> None:
    dialog = object.__new__(dialog_module.ConfigDialog)
    dialog.alive = True
    dialog.last_id = 0
    dialog.jobs = {}
    started: dict[str, Any] = {}
    dialog._start = lambda rid, group, execute: started.update(
        rid=rid, group=group, execute=execute
    )
    assert dialog._dispatch('anki-toolkit:{"id":1,"action":"noteTypes","args":{}}') is None
    assert started["rid"] == 1
    assert started["group"] == "noteTypes"


def test_decks_dispatch_runs_in_background(dialog_module) -> None:
    dialog = object.__new__(dialog_module.ConfigDialog)
    dialog.alive = True
    dialog.last_id = 0
    dialog.jobs = {}
    started: dict[str, Any] = {}
    dialog._start = lambda rid, group, execute: started.update(
        rid=rid, group=group, execute=execute
    )
    assert dialog._dispatch('anki-toolkit:{"id":1,"action":"decks","args":{}}') is None
    assert started["rid"] == 1
    assert started["group"] == "decks"


def test_batch_bridge_owns_write_plan(dialog_module, monkeypatch, tmp_path):
    from contextlib import nullcontext

    from anki_toolkit.dictionaries.user import validated
    from anki_toolkit.modules.frequency import Analyzer

    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    dialog.plan = None
    dialog.jobs = {}
    dialog.locale = "ru"
    dialog.addon = "demo"
    dialog.alive = True
    dialog.model = UiModel(tmp_path)
    service = dialog.model.service
    service.save_user_entries([validated("学校", "", (), 0)])
    mw = Mock()
    monkeypatch.setattr(module._aqt, "mw", mw, raising=False)
    mw.col.crt = 1
    mw.col.decks.all_names_and_ids.return_value = [SimpleNamespace(id=7, name="日本語")]
    mw.col.db.all.return_value = [(7, 1)]
    model = dict(
        id=1, name="Тест", type=0, req=[[0, "any", [0]]], flds=[dict(name="表"), dict(name="裏")]
    )
    mw.col.models.all.return_value = [model]
    mw.col.models.get.return_value = model
    context = module._note_types()
    rule = dict(
        collection=context["collection"],
        deck="7",
        model="1",
        name="Тест",
        schema=context["types"][0]["schema"],
        source="表",
        targets=["裏"],
        prefix=None,
    )
    dialog.config = module.Config.from_mapping({"frequency": {"rules": [rule]}})
    mw.addonManager.getConfig.return_value = dialog.config.to_mapping()
    mw.col.db.first.return_value = (2, 2)
    rows = [(1, "", "学校", "", 1), (2, "", "学校", "0", 1)]

    def db_all(query, *_args):
        if "SELECT DISTINCT coalesce" in query and "JOIN notes" in query:
            return [(7, 1)]
        if "WHERE mid=?" in query:
            return rows
        if "FROM cards" in query:
            return [(1, 0), (2, 0)]
        if "FROM notes WHERE id IN" in query:
            return [(1, "学校\x1f", ""), (2, "学校\x1f0", "")]
        return rows

    mw.col.db.all.side_effect = db_all
    mw.taskman.run_on_main.side_effect = lambda fn: fn()

    def schedule(fn, callback, *, uses_collection):
        assert uses_collection
        future = Future()
        future.set_result(fn())
        callback(future)

    mw.taskman.run_in_background.side_effect = schedule
    monkeypatch.setitem(sys.modules, "anki.utils", SimpleNamespace(strip_html=str))
    monkeypatch.setattr(module.morphology, "installed", lambda: True)
    dialog._start = lambda rid, group, fn: fn(Operation())
    with service.frequency_snapshot() as view:
        monkeypatch.setattr(module.morphology, "series", lambda *_: nullcontext(Analyzer(view)))
        dialog._batch(1, "scan", {})
    plan = dialog.plan
    assert plan is not None
    page = dialog._batch(2, "batchPage", {"id": plan.id})["value"]
    assert page["counts"]["ready"] == page["counts"]["same"] == 1
    assert page["rows"][0]["result"]["score"] == 0
    mw.col.update_notes.assert_not_called()
    args = {"id": plan.id, "confirmed": True}
    for bad in (args | {"id": "other"}, args | {"score": 90}, args | {"confirmed": 1}):
        with pytest.raises(ValueError):
            dialog._batch(3, "fill", bad)
    dialog.jobs[5] = ("mutation", Event())
    with pytest.raises(ValueError):
        dialog._batch(6, "scan", {})
    dialog.jobs.clear()
    mw.addonManager.getConfig.return_value = default_config().to_mapping()
    with pytest.raises(ValueError):
        dialog._check_plan(plan)
    mw.addonManager.getConfig.return_value = dialog.config.to_mapping()
    service.save_user_entries([validated("記憶", "", (), 12)])
    with pytest.raises(ValueError):
        dialog._batch(7, "fill", args)
    assert not plan.valid
    mw.col.update_notes.assert_not_called()
    dialog._forget()


def test_batch_review_modes_and_dispatch(dialog_module, monkeypatch):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    plan = Mock()
    plan.id = "plan"
    plan.state = "scanning"
    dialog.plan = plan
    dialog.jobs = {}
    dialog._start = Mock()
    row_for = Mock()
    monkeypatch.setattr(module.resolution, "row_for", row_for)
    with pytest.raises(ValueError):
        dialog._batch(1, "reviewPage", {"id": "plan", "after": 0, "category": ""})
    plan.state = "scanned"
    for action, args in (
        ("reviewUnknown", {}),
        ("reviewEdit", {"id": "plan"}),
        ("reviewPage", {"id": "plan", "after": 0, "category": "", "extra": 1}),
        ("reviewApply", {"id": "plan", "actions": [], "confirmed": False}),
    ):
        with pytest.raises(ValueError):
            dialog._batch(1, action, args)
    dialog._batch(2, "reviewPage", {"id": "plan", "after": 0, "category": "ambiguous"})
    assert dialog._start.call_args.args[:2] == (2, "reviewPage")
    dialog._start.reset_mock()
    scheduled = []
    monkeypatch.setattr(
        module._qt,
        "QTimer",
        SimpleNamespace(singleShot=lambda _ms, fn: scheduled.append(fn)),
        raising=False,
    )
    dialog._edit_note = Mock()
    assert dialog._batch(3, "reviewEdit", {"id": "plan", "note": 9}) == {
        "ok": True,
        "value": None,
    }
    assert row_for.call_args.args == (plan, 9)
    assert len(scheduled) == 1
    scheduled[0]()
    dialog._edit_note.assert_called_once_with(plan, 9)
    dialog._batch(4, "reviewApply", {"id": "plan", "actions": [{"a": 1}], "confirmed": True})
    assert dialog._start.call_args.args[:2] == (4, "fill")


def test_review_worker_and_snapshot_checks(dialog_module, monkeypatch):
    from contextlib import nullcontext

    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    plan = Mock()
    plan.generations = {"dict": "1"}
    plan.revisions = {"bccwj": ("1", "2"), "sudachi": module.morphology.VERSIONS}
    dialog.plan = plan
    dialog.model = SimpleNamespace(service=Mock())
    dialog.locale = "ru"
    dialog.alive = True
    check = Mock()
    sources = Mock()
    dialog._check_plan = check
    dialog._sources_current = sources
    view = SimpleNamespace(generations=lambda: {"dict": "1"})
    view.revisions = lambda: {"bccwj": ("1", "2")}
    op = Operation()
    calls = []

    def page(*args, **kwargs):
        calls.append(("page", args))
        kwargs["check"]()
        return {"cases": []}

    def apply(*args):
        calls.append(("apply", args))
        return {"finished": {}, "state": "done"}

    monkeypatch.setattr(module.resolution, "page", page)
    monkeypatch.setattr(
        module.resolution,
        "apply",
        apply,
    )
    monkeypatch.setattr(module.morphology, "installed", lambda: True)
    dialog.model.service.frequency_snapshot.return_value = nullcontext(view)
    assert dialog._review(plan, {"id": "plan", "after": 0, "category": "ambiguous"}, op) == {
        "cases": []
    }
    assert check.call_count == 2
    assert sources.call_count == 2
    name, args = calls[0]
    assert name == "page"
    assert args[0] is plan
    assert args[1] is view
    assert args[2:] == (0, "ambiguous", op)
    check.reset_mock()
    sources.reset_mock()
    assert dialog._review(plan, {"id": "plan", "actions": []}, op) == {
        "finished": {},
        "state": "done",
    }
    assert check.call_count == 1
    assert sources.call_count == 1
    name, args = calls[1]
    assert name == "apply"
    assert args[0] is plan
    assert args[1] == []
    assert callable(args[3])
    for broken in (
        SimpleNamespace(generations=lambda: {"dict": "other"}, revisions=view.revisions),
        SimpleNamespace(generations=view.generations, revisions=lambda: {"bccwj": ("1", "other")}),
    ):
        dialog.model.service.frequency_snapshot.return_value = nullcontext(broken)
        with pytest.raises(ValueError, match="Данные изменились"):
            dialog._review(plan, {"id": "plan", "after": 0, "category": ""}, op)


def test_edit_note_opens_browser_on_card(dialog_module, monkeypatch, caplog):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    plan = Mock()
    card = SimpleNamespace(id=77)
    note = SimpleNamespace(cards=lambda: [card])
    plan.col.get_note.return_value = note
    dialog.plan = plan
    dialog.alive = True
    dialog.locale = "ru"
    dialog._check_plan = Mock()
    row_for = Mock()
    monkeypatch.setattr(module.resolution, "row_for", row_for)
    warning = Mock()
    monkeypatch.setattr(module._utils, "showWarning", warning, raising=False)
    dialogs = SimpleNamespace(open=Mock())
    mw = Mock()
    monkeypatch.setattr(module._aqt, "dialogs", dialogs, raising=False)
    monkeypatch.setattr(module._aqt, "mw", mw, raising=False)
    stale = module.translate(module.batch.STALE, "ru")
    failed = "Не удалось открыть заметку в Anki Browser."
    dialog.alive = False
    dialog._edit_note(plan, 1)
    dialogs.open.assert_not_called()
    dialog.alive = True
    dialog._edit_note(Mock(), 1)
    dialogs.open.assert_not_called()
    dialog._check_plan.assert_not_called()
    dialog._check_plan.side_effect = ValueError("stale")
    dialog._edit_note(plan, 1)
    warning.assert_called_once_with(stale, parent=dialog)
    dialogs.open.assert_not_called()
    dialog._check_plan.side_effect = None
    warning.reset_mock()
    row_for.side_effect = ValueError("stale")
    dialog._edit_note(plan, 1)
    warning.assert_called_once_with(stale, parent=dialog)
    dialogs.open.assert_not_called()
    row_for.side_effect = None
    warning.reset_mock()
    dialog._edit_note(plan, 5)
    row_for.assert_called_with(plan, 5)
    plan.col.get_note.assert_called_with(5)
    dialogs.open.assert_called_once_with("Browser", mw, card=card, search=("nid:5",))
    warning.assert_not_called()
    dialogs.open.reset_mock()
    plan.col.get_note.side_effect = RuntimeError("boom")
    with caplog.at_level("ERROR", logger="anki_toolkit.anki.config_dialog"):
        dialog._edit_note(plan, 5)
    warning.assert_called_once_with(failed, parent=dialog)
    dialogs.open.assert_not_called()
    assert any(record.exc_info for record in caplog.records)
    assert "Traceback" in caplog.text
    assert "RuntimeError: boom" in caplog.text


def test_finish_job_closes_finished_undo_change(dialog_module, monkeypatch):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    plan = Mock()
    plan.changes = Mock()
    plan.col = Mock()
    dialog.plan = plan
    dialog.alive = True
    dialog.jobs = {5: ("fill", Event())}
    dialog.pending_fill = None
    window = _Window(enabled=False)
    dialog.blocked_windows = [window]
    mw = SimpleNamespace(col=plan.col)
    monkeypatch.setattr(module._aqt, "mw", mw, raising=False)
    operations = SimpleNamespace(on_op_finished=Mock())
    monkeypatch.setitem(sys.modules, "aqt.operations", operations)
    done: Future = Future()
    done.set_result("ok")
    change = plan.changes
    dialog._finish_job(5, done)
    assert plan.changes is None
    operations.on_op_finished.assert_called_once_with(mw, change, None)
    assert window.enabled
    assert not dialog.blocked_windows


def test_write_flushes_browser_and_blocks_other_windows(dialog_module, monkeypatch):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    dialog.alive = True
    dialog.window_id = "window"
    dialog.locale = "ru"
    dialog.plan = None
    cancelled = Event()
    dialog.jobs = {7: ("fill", cancelled)}
    dialog.import_confirmation = None
    dialog.pending_fill = None
    dialog.blocked_windows = []
    main = _Window()
    dialog.parent = main
    callbacks = []
    editor = SimpleNamespace(note=object(), call_after_note_saved=callbacks.append)
    browser = _Window()
    browser.editor = editor
    other = _Window()
    hidden = _Window(visible=False)
    disabled = _Window(enabled=False)
    _top_level(monkeypatch, module, main, browser, other, hidden, disabled)
    dialogs = SimpleNamespace(getInstance=lambda name: browser if name == "Browser" else None)
    monkeypatch.setattr(module._aqt, "dialogs", dialogs, raising=False)
    taskman = SimpleNamespace(run_in_background=Mock())
    monkeypatch.setattr(module._aqt, "mw", SimpleNamespace(taskman=taskman), raising=False)
    dialog._send = Mock()
    dialog._submit(7, lambda op: None, cancelled, None)
    assert not browser.enabled
    assert not other.enabled
    assert main.enabled
    assert hidden.enabled
    assert not disabled.enabled
    assert dialog.blocked_windows == [browser, other]
    assert len(callbacks) == 1
    taskman.run_in_background.assert_not_called()
    callbacks[0]()
    taskman.run_in_background.assert_called_once()
    assert taskman.run_in_background.call_args.kwargs["uses_collection"] is True
    assert not browser.enabled
    assert dialog._local("cancel", {"id": 7}) is None
    assert not browser.enabled
    assert not other.enabled
    assert 7 in dialog.jobs
    done: Future = Future()
    done.set_result(None)
    dialog._finish(7, cancelled, None, done)
    assert browser.enabled
    assert other.enabled
    assert main.enabled
    assert hidden.enabled
    assert not disabled.enabled
    assert not dialog.blocked_windows
    dialog._send.assert_called_once()


def test_write_without_browser_submits_immediately(dialog_module, monkeypatch):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    dialog.alive = True
    dialog.window_id = "window"
    dialog.locale = "ru"
    dialog.plan = None
    cancelled = Event()
    dialog.jobs = {8: ("fill", cancelled)}
    dialog.pending_fill = None
    dialog.blocked_windows = []
    browser = _Window()
    _top_level(monkeypatch, module, browser)
    dialogs = SimpleNamespace(getInstance=lambda name: None)
    monkeypatch.setattr(module._aqt, "dialogs", dialogs, raising=False)
    taskman = SimpleNamespace(run_in_background=Mock())
    monkeypatch.setattr(module._aqt, "mw", SimpleNamespace(taskman=taskman), raising=False)
    dialog._send = Mock()
    dialog._submit(8, lambda op: None, cancelled, None)
    assert not browser.enabled
    taskman.run_in_background.assert_called_once()
    done: Future = Future()
    done.set_result(None)
    dialog._finish(8, cancelled, None, done)
    assert browser.enabled
    assert not dialog.blocked_windows


def test_write_failure_never_starts_and_restores_windows(dialog_module, monkeypatch, caplog):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    dialog.alive = True
    dialog.window_id = "window"
    dialog.locale = "ru"
    dialog.plan = None
    dialog.jobs = {}
    dialog.pending_fill = None
    dialog.blocked_windows = []
    callbacks = []

    def fail_save(callback: Callable[[], None]) -> None:
        callbacks.append(callback)
        raise RuntimeError("сбой сохранения")

    editor = SimpleNamespace(note=object(), call_after_note_saved=fail_save)
    browser = _Window()
    browser.editor = editor
    _top_level(monkeypatch, module, browser)
    dialogs = SimpleNamespace(getInstance=lambda name: browser if name == "Browser" else None)
    monkeypatch.setattr(module._aqt, "dialogs", dialogs, raising=False)
    taskman = SimpleNamespace(run_in_background=Mock())
    monkeypatch.setattr(module._aqt, "mw", SimpleNamespace(taskman=taskman), raising=False)
    dialog._send = Mock()
    with (
        caplog.at_level("ERROR", logger="anki_toolkit.anki.config_dialog"),
        pytest.raises(RuntimeError, match="сбой сохранения"),
    ):
        dialog._start(10, "fill", lambda op: None)
    assert not dialog.jobs
    assert browser.enabled
    assert not dialog.blocked_windows
    taskman.run_in_background.assert_not_called()
    assert "Не удалось сохранить правки редактора перед записью." in caplog.text
    assert any(record.exc_info for record in caplog.records)
    callbacks[0]()
    taskman.run_in_background.assert_not_called()


def test_cancel_before_resume_unblocks_and_ignores_late_callback(dialog_module, monkeypatch):
    module = dialog_module
    dialog, browser, other, callbacks, taskman = _pending_fill(module, monkeypatch, 11)
    assert dialog._local("cancel", {"id": 11}) is None
    assert browser.enabled
    assert other.enabled
    assert not dialog.blocked_windows
    assert dialog.pending_fill is None
    assert not dialog.jobs
    taskman.run_in_background.assert_not_called()
    dialog._send.assert_called_once()
    event, reply = dialog._send.call_args.args
    assert event == "reply"
    assert reply["id"] == 11
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "cancelled"
    callbacks[0]()
    taskman.run_in_background.assert_not_called()
    assert browser.enabled
    assert other.enabled
    assert dialog._send.call_count == 1


def test_done_with_pending_resume_unblocks_and_ignores_late_callback(dialog_module, monkeypatch):
    module = dialog_module
    dialog, browser, other, callbacks, taskman = _pending_fill(module, monkeypatch, 12)
    hooks = SimpleNamespace(theme_did_change=[dialog._theme_changed])
    monkeypatch.setattr(module._aqt, "gui_hooks", hooks, raising=False)
    dialog.web = Mock()
    dialog.done(0)
    assert not dialog.alive
    assert browser.enabled
    assert other.enabled
    assert not dialog.blocked_windows
    assert dialog.pending_fill is None
    assert not dialog.jobs
    taskman.run_in_background.assert_not_called()
    callbacks[0]()
    taskman.run_in_background.assert_not_called()
    assert browser.enabled


def test_done_keeps_windows_blocked_until_running_write_finishes(dialog_module, monkeypatch):
    module = dialog_module
    dialog, browser, other, callbacks, taskman = _pending_fill(module, monkeypatch, 13)
    callbacks[0]()
    taskman.run_in_background.assert_called_once()
    assert not browser.enabled
    assert dialog.pending_fill is None
    hooks = SimpleNamespace(theme_did_change=[dialog._theme_changed])
    monkeypatch.setattr(module._aqt, "gui_hooks", hooks, raising=False)
    dialog.web = Mock()
    dialog.done(0)
    assert not dialog.alive
    assert not browser.enabled
    assert not other.enabled
    assert dialog.blocked_windows == [browser, other]
    assert 13 in dialog.jobs
    finish = taskman.run_in_background.call_args.args[1]
    done: Future = Future()
    done.set_result(None)
    finish(done)
    assert browser.enabled
    assert other.enabled
    assert not dialog.blocked_windows
    assert not dialog.jobs


def test_finish_job_reloads_new_editor(dialog_module, monkeypatch):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    plan = Mock()
    plan.changes = Mock()
    plan.col = Mock()
    dialog.plan = plan
    dialog.alive = True
    dialog.jobs = {9: ("fill", Event())}
    dialog.pending_fill = None
    window = _Window(enabled=False)
    dialog.blocked_windows = [window]
    mw = SimpleNamespace(col=plan.col)
    monkeypatch.setattr(module._aqt, "mw", mw, raising=False)
    reload_note = Mock()
    browser = SimpleNamespace(editor=SimpleNamespace(note=object(), reload_note=reload_note))
    no_note_reload = Mock()
    missing_note = SimpleNamespace(editor=SimpleNamespace(reload_note=no_note_reload))
    legacy = SimpleNamespace(editor=SimpleNamespace(note=object()))
    instances = {
        "Browser": browser,
        "NewEditCurrent": missing_note,
        "EditCurrent": legacy,
    }
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=instances.get),
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "aqt.operations", SimpleNamespace(on_op_finished=Mock()))
    done: Future = Future()
    done.set_result("ok")
    dialog._finish_job(9, done)
    reload_note.assert_called_once_with()
    no_note_reload.assert_not_called()
    assert window.enabled
    assert not dialog.blocked_windows


@pytest.mark.parametrize("failure", [False, True])
@pytest.mark.parametrize("current", ["NewEditCurrent", "EditCurrent"])
def test_finish_job_reloads_all_editors_and_logs_one_failure(
    dialog_module, monkeypatch, caplog, current, failure
):
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    plan = Mock()
    plan.changes = Mock()
    plan.col = Mock()
    dialog.plan = plan
    dialog.alive = True
    dialog.jobs = {9: ("fill", Event())}
    dialog.pending_fill = None
    window = _Window(enabled=False)
    dialog.blocked_windows = [window]
    monkeypatch.setattr(module._aqt, "mw", SimpleNamespace(col=plan.col), raising=False)
    browser_reload = Mock(side_effect=RuntimeError("сбой перечитывания") if failure else None)
    browser = SimpleNamespace(
        editor=SimpleNamespace(note=SimpleNamespace(id=41), reload_note=browser_reload)
    )
    second_reload = Mock()
    second_editor = (
        SimpleNamespace(note=SimpleNamespace(id=41), reload_note=second_reload)
        if current == "EditCurrent"
        else SimpleNamespace(nid=41, reload_note=second_reload)
    )
    second = SimpleNamespace(editor=second_editor)
    instances = {"Browser": browser, current: second}
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=instances.get),
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "aqt.operations", SimpleNamespace(on_op_finished=Mock()))
    done: Future = Future()
    done.set_result("ok")
    with caplog.at_level("ERROR", logger="anki_toolkit.anki.config_dialog"):
        dialog._finish_job(9, done)
    browser_reload.assert_called_once_with()
    second_reload.assert_called_once_with()
    assert plan.changes is None
    assert window.enabled
    assert not dialog.blocked_windows
    errors = [record for record in caplog.records if record.levelname == "ERROR"]
    if failure:
        assert len(errors) == 1
        assert errors[0].exc_info is not None
        assert "Не удалось перечитать заметку 41 в редакторе " in errors[0].getMessage()
        assert "RuntimeError: сбой перечитывания" in caplog.text
    else:
        assert not errors


def _fill_dialog_with_plan(
    module: ModuleType, monkeypatch: pytest.MonkeyPatch, plan: Any = None
) -> tuple[Any, SimpleNamespace]:
    dialog = object.__new__(module.ConfigDialog)
    dialog.alive = True
    dialog.window_id = "window"
    dialog.locale = "ru"
    dialog.plan = plan
    dialog.jobs = {}
    dialog.import_confirmation = None
    dialog.pending_fill = None
    dialog.blocked_windows = []
    taskman = SimpleNamespace(run_in_background=Mock())
    monkeypatch.setattr(
        module._aqt,
        "mw",
        SimpleNamespace(taskman=taskman, col=getattr(plan, "col", None)),
        raising=False,
    )
    dialog._send = Mock()
    return dialog, taskman


def test_new_edit_current_saves_before_fill_and_reloads_after(dialog_module, monkeypatch):
    module = dialog_module
    plan = Mock()
    plan.changes = Mock()
    plan.col = Mock()
    dialog, taskman = _fill_dialog_with_plan(module, monkeypatch, plan)
    callbacks: list[Callable[[], None]] = []
    reload_note = Mock()
    current = _Window()
    current.editor = SimpleNamespace(
        nid=1,
        call_after_note_saved=callbacks.append,
        reload_note=reload_note,
    )
    _top_level(monkeypatch, module, current)
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=lambda name: current if name == "NewEditCurrent" else None),
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "aqt.operations", SimpleNamespace(on_op_finished=Mock()))
    dialog._start(20, "fill", lambda op: None)
    assert not current.enabled
    assert dialog.pending_fill == 20
    assert len(callbacks) == 1
    taskman.run_in_background.assert_not_called()
    callbacks[0]()
    taskman.run_in_background.assert_called_once()
    done: Future = Future()
    done.set_result("ok")
    dialog._finish_job(20, done)
    reload_note.assert_called_once_with()
    assert current.enabled
    assert not dialog.blocked_windows


def test_write_waits_for_browser_and_new_edit_current_then_reloads_both(dialog_module, monkeypatch):
    module = dialog_module
    plan = Mock()
    plan.changes = Mock()
    plan.col = Mock()
    dialog, taskman = _fill_dialog_with_plan(module, monkeypatch, plan)
    browser_callbacks: list[Callable[[], None]] = []
    current_callbacks: list[Callable[[], None]] = []
    browser_reload = Mock()
    current_reload = Mock()
    browser = _Window()
    browser.editor = SimpleNamespace(
        note=object(),
        call_after_note_saved=browser_callbacks.append,
        reload_note=browser_reload,
    )
    current = _Window()
    current.editor = SimpleNamespace(
        nid=2,
        call_after_note_saved=current_callbacks.append,
        reload_note=current_reload,
    )
    _top_level(monkeypatch, module, browser, current)
    instances = {"Browser": browser, "NewEditCurrent": current}
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=instances.get),
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "aqt.operations", SimpleNamespace(on_op_finished=Mock()))
    dialog._start(21, "fill", lambda op: None)
    assert not browser.enabled
    assert not current.enabled
    assert len(browser_callbacks) == 1
    assert len(current_callbacks) == 1
    browser_callbacks[0]()
    taskman.run_in_background.assert_not_called()
    current_callbacks[0]()
    taskman.run_in_background.assert_called_once()
    done: Future = Future()
    done.set_result("ok")
    dialog._finish_job(21, done)
    browser_reload.assert_called_once_with()
    current_reload.assert_called_once_with()
    assert browser.enabled
    assert current.enabled


@pytest.mark.parametrize("mode", ["error", "cancel"])
def test_new_edit_current_failure_or_cancel_never_starts_worker(
    dialog_module, monkeypatch, caplog, mode
):
    module = dialog_module
    rid = 23 if mode == "cancel" else 22
    dialog, taskman = _fill_dialog_with_plan(module, monkeypatch)
    browser_callbacks: list[Callable[[], None]] = []
    current_callbacks: list[Callable[[], None]] = []
    browser = _Window()
    browser.editor = SimpleNamespace(note=object(), call_after_note_saved=browser_callbacks.append)
    current = _Window()

    def save_or_fail(callback: Callable[[], None]) -> None:
        current_callbacks.append(callback)
        if mode == "error":
            raise RuntimeError("сбой сохранения")

    current.editor = SimpleNamespace(note=object(), call_after_note_saved=save_or_fail)
    _top_level(monkeypatch, module, browser, current)
    instances = {"Browser": browser, "NewEditCurrent": current}
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=instances.get),
        raising=False,
    )
    if mode == "error":
        with (
            caplog.at_level("ERROR", logger="anki_toolkit.anki.config_dialog"),
            pytest.raises(RuntimeError, match="сбой сохранения"),
        ):
            dialog._start(rid, "fill", lambda op: None)
        assert not dialog.jobs
        assert dialog.pending_fill is None
        assert browser.enabled
        assert current.enabled
        assert not dialog.blocked_windows
        taskman.run_in_background.assert_not_called()
        assert len(browser_callbacks) == 1
        browser_callbacks[0]()
        current_callbacks[0]()
        taskman.run_in_background.assert_not_called()
        assert "Не удалось сохранить правки редактора перед записью." in caplog.text
    else:
        dialog._start(rid, "fill", lambda op: None)
        assert dialog.pending_fill == rid
        assert len(browser_callbacks) == 1
        assert len(current_callbacks) == 1
        browser_callbacks[0]()
        taskman.run_in_background.assert_not_called()
        assert dialog._local("cancel", {"id": rid}) is None
        assert not dialog.jobs
        assert dialog.pending_fill is None
        assert browser.enabled
        assert current.enabled
        assert not dialog.blocked_windows
        taskman.run_in_background.assert_not_called()
        current_callbacks[0]()
        browser_callbacks[0]()
        taskman.run_in_background.assert_not_called()
        event, reply = dialog._send.call_args.args
        assert event == "reply"
        assert reply["id"] == rid
        assert reply["error"]["kind"] == "cancelled"


def test_legacy_edit_current_saves_before_write_and_unblocks(dialog_module, monkeypatch):
    module = dialog_module
    dialog, taskman = _fill_dialog_with_plan(module, monkeypatch)
    callbacks: list[Callable[[], None]] = []
    legacy = _Window()
    legacy.editor = SimpleNamespace(note=object(), call_after_note_saved=callbacks.append)
    _top_level(monkeypatch, module, legacy)
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=lambda name: legacy if name == "EditCurrent" else None),
        raising=False,
    )
    dialog._start(24, "fill", lambda op: None)
    assert not legacy.enabled
    assert dialog.pending_fill == 24
    assert len(callbacks) == 1
    taskman.run_in_background.assert_not_called()
    callbacks[0]()
    taskman.run_in_background.assert_called_once()
    done: Future = Future()
    done.set_result("ok")
    dialog._finish_job(24, done)
    assert legacy.enabled
    assert not dialog.blocked_windows


def _scan_dialog(module: ModuleType, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Any]:
    dialog = object.__new__(module.ConfigDialog)
    dialog.alive = True
    dialog.window_id = "window"
    dialog.locale = "ru"
    dialog.plan = None
    dialog.jobs = {}
    dialog.import_confirmation = None
    dialog.blocked_windows = []
    dialog.pending_fill = None
    dialog._send = Mock()
    taskman = SimpleNamespace(run_in_background=Mock())
    monkeypatch.setattr(module._aqt, "mw", SimpleNamespace(taskman=taskman), raising=False)
    return dialog, taskman


def test_note_types_include_all_descendants_and_exclude_prefix_neighbours(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    models = [
        {"id": mid, "name": f"Тип {mid}", "flds": [{"id": mid, "name": "Слово"}]}
        for mid in (10, 20, 30)
    ]
    decks = [
        SimpleNamespace(id=7, name="Родитель"),
        SimpleNamespace(id=8, name="Родитель::Ребёнок"),
        SimpleNamespace(id=9, name="Родитель::Ребёнок::Внук"),
        SimpleNamespace(id=10, name="Родитель2"),
        SimpleNamespace(id=11, name="Другая"),
    ]
    direct = [(8, 10), (9, 20), (10, 30), (11, 10)]
    mw = SimpleNamespace(
        col=SimpleNamespace(
            crt=123,
            models=SimpleNamespace(all=lambda: models),
            decks=SimpleNamespace(all_names_and_ids=lambda **kw: decks),
            db=SimpleNamespace(all=lambda *_: direct),
        ),
        pm=SimpleNamespace(profileFolder=lambda: r"C:\profiles\study"),
    )
    monkeypatch.setattr(module._aqt, "mw", mw, raising=False)
    context = module._note_types()
    by_id = {deck["id"]: deck["models"] for deck in context["decks"]}
    assert by_id == {
        "7": ["10", "20"],
        "8": ["10", "20"],
        "9": ["20"],
        "10": ["30"],
        "11": ["10"],
    }
    assert {deck["id"]: deck["models"] for deck in module._note_types(discover=False)["decks"]} == {
        deck["id"]: [] for deck in context["decks"]
    }


def test_scan_waits_for_all_open_editors_to_save_before_reading(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    dialog, taskman = _scan_dialog(module, monkeypatch)
    state = {"value": "старое"}
    browser_callbacks: list[Callable[[], None]] = []
    current_callbacks: list[Callable[[], None]] = []
    browser = _Window()
    browser.editor = SimpleNamespace(note=object(), call_after_note_saved=browser_callbacks.append)
    current = _Window()
    current.editor = SimpleNamespace(nid=2, call_after_note_saved=current_callbacks.append)
    other = _Window()
    _top_level(monkeypatch, module, browser, current, other)
    instances = {"Browser": browser, "NewEditCurrent": current}
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=instances.get),
        raising=False,
    )
    seen: list[tuple[str, bool]] = []

    def schedule(
        work: Callable[[], Any], finish: Callable[[Future[Any]], None], *, uses_collection: bool
    ):
        seen.append((state["value"], uses_collection))
        future: Future[Any] = Future()
        future.set_result(work())
        finish(future)

    taskman.run_in_background.side_effect = schedule
    dialog._start(30, "scan", lambda op: state["value"])
    assert seen == []
    assert dialog.pending_fill == 30
    assert len(browser_callbacks) == len(current_callbacks) == 1
    assert not browser.enabled
    assert not current.enabled
    assert not other.enabled
    state["value"] = "сохранено из браузера"
    browser_callbacks[0]()
    assert seen == []
    assert dialog.pending_fill == 30
    state["value"] = "сохранено из текущего редактора"
    current_callbacks[0]()
    assert seen == [("сохранено из текущего редактора", False)]
    assert browser.enabled
    assert current.enabled
    assert other.enabled
    assert dialog.pending_fill is None
    assert not dialog.jobs
    event, reply = dialog._send.call_args.args
    assert event == "reply"
    assert reply["id"] == 30
    assert reply["ok"] is True


@pytest.mark.parametrize("group", ["scan", "reviewPage"])
def test_read_without_open_editors_starts_immediately_without_blocking(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch, group: str
) -> None:
    module = dialog_module
    dialog, taskman = _scan_dialog(module, monkeypatch)
    browser = _Window()
    browser.editor = SimpleNamespace(note=None, nid=None)
    other = _Window()
    _top_level(monkeypatch, module, browser, other)
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=lambda name: browser if name == "Browser" else None),
        raising=False,
    )
    dialog._start(31, group, lambda op: None)
    taskman.run_in_background.assert_called_once()
    assert taskman.run_in_background.call_args.kwargs["uses_collection"] == (group == "reviewPage")
    assert browser.enabled
    assert other.enabled
    assert dialog.pending_fill is None


def test_scan_pending_save_cancel_unblocks_and_ignores_late_callback(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    dialog, taskman = _scan_dialog(module, monkeypatch)
    callbacks: list[Callable[[], None]] = []
    browser = _Window()
    browser.editor = SimpleNamespace(note=object(), call_after_note_saved=callbacks.append)
    other = _Window()
    _top_level(monkeypatch, module, browser, other)
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=lambda name: browser if name == "Browser" else None),
        raising=False,
    )
    dialog._start(32, "scan", lambda op: None)
    assert dialog.pending_fill == 32
    assert dialog._local("cancel", {"id": 32}) is None
    assert browser.enabled
    assert other.enabled
    assert not dialog.blocked_windows
    assert dialog.pending_fill is None
    assert not dialog.jobs
    taskman.run_in_background.assert_not_called()
    event, reply = dialog._send.call_args.args
    assert event == "reply"
    assert reply["id"] == 32
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "cancelled"
    callbacks[0]()
    taskman.run_in_background.assert_not_called()
    assert browser.enabled
    assert other.enabled
    assert dialog._send.call_count == 1


def test_scan_pending_save_done_unblocks_and_ignores_late_callback(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    dialog, taskman = _scan_dialog(module, monkeypatch)
    plan = Mock()
    plan.changes = None
    plan.col = Mock()
    dialog.plan = plan
    callbacks: list[Callable[[], None]] = []
    browser = _Window()
    browser.editor = SimpleNamespace(note=object(), call_after_note_saved=callbacks.append)
    other = _Window()
    _top_level(monkeypatch, module, browser, other)
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=lambda name: browser if name == "Browser" else None),
        raising=False,
    )
    dialog._start(33, "scan", lambda op: None)
    hooks = SimpleNamespace(theme_did_change=[dialog._theme_changed])
    monkeypatch.setattr(module._aqt, "gui_hooks", hooks, raising=False)
    dialog.web = Mock()
    dialog.done(0)
    assert not dialog.alive
    assert browser.enabled
    assert other.enabled
    assert not dialog.blocked_windows
    assert dialog.pending_fill is None
    assert not dialog.jobs
    assert dialog.plan is None
    taskman.run_in_background.assert_not_called()
    callbacks[0]()
    taskman.run_in_background.assert_not_called()


def test_scan_save_registration_failure_restores_windows_and_does_not_start(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    module = dialog_module
    dialog, taskman = _scan_dialog(module, monkeypatch)

    def fail_save(_callback: Callable[[], None]) -> None:
        raise RuntimeError("сбой сохранения")

    browser = _Window()
    browser.editor = SimpleNamespace(note=object(), call_after_note_saved=fail_save)
    other = _Window()
    _top_level(monkeypatch, module, browser, other)
    monkeypatch.setattr(
        module._aqt,
        "dialogs",
        SimpleNamespace(getInstance=lambda name: browser if name == "Browser" else None),
        raising=False,
    )
    with (
        caplog.at_level("ERROR", logger="anki_toolkit.anki.config_dialog"),
        pytest.raises(RuntimeError, match="сбой сохранения"),
    ):
        dialog._start(34, "scan", lambda op: None)
    assert not dialog.jobs
    assert dialog.pending_fill is None
    assert browser.enabled
    assert other.enabled
    assert not dialog.blocked_windows
    taskman.run_in_background.assert_not_called()
    assert "Не удалось сохранить правки редактора перед записью." in caplog.text


def test_finish_scan_job_keeps_plan_on_success_and_forgets_on_error(
    dialog_module: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = dialog_module
    dialog = object.__new__(module.ConfigDialog)
    plan = Mock()
    plan.changes = None
    plan.col = Mock()
    dialog.plan = plan
    dialog.alive = True
    dialog.pending_fill = None
    window = _Window(enabled=False)
    dialog.blocked_windows = [window]
    dialog.jobs = {35: ("scan", Event())}
    done: Future[Any] = Future()
    done.set_result({"id": "plan"})
    dialog._finish_job(35, done)
    assert dialog.plan is plan
    assert window.enabled
    assert not dialog.blocked_windows
    dialog.jobs = {36: ("scan", Event())}
    window.enabled = False
    dialog.blocked_windows = [window]
    failed: Future[Any] = Future()
    failed.set_exception(RuntimeError("сбой сканирования"))
    dialog._finish_job(36, failed)
    assert dialog.plan is None
    assert window.enabled


def test_bulk_audio_bridge(dialog_module, monkeypatch, tmp_path):
    module = dialog_module
    dialog, taskman = _scan_dialog(module, monkeypatch)
    dialog.path = tmp_path
    dialog.config = default_config()
    dialog.addon = "toolkit"
    dialog.last_id = 0
    mw = module._aqt.mw
    mw.addonManager = Mock()
    mw.addonManager.addonsFolder.return_value = str(tmp_path)
    mw.addonManager.getConfig.return_value = dialog.config.to_mapping()
    mw.col = Mock()
    mw.col.decks.all_names_and_ids.return_value = [SimpleNamespace(id=1, name="Колода")]
    mw.col.db.all.return_value = []
    taskman.run_on_main = lambda callback: callback()

    def submit(task, done, uses_collection):
        future = Future()
        future.set_result(task())
        done(future)

    taskman.run_in_background.side_effect = submit
    from anki_toolkit.audio import runtime

    monkeypatch.setattr(runtime, "root", lambda: tmp_path / "audio")
    args = dict(operation="scan", deck="1", mode="all", replace=False, token="")

    def send(rid):
        return dialog._dispatch(
            module._PREFIX + json.dumps(dict(id=rid, action="bulkAudio", args=args))
        )

    assert send(1) is None
    reply = dialog._send.call_args.args[1]
    assert reply["ok"]
    assert not reply["value"]["found"]
    assert not dialog.jobs
    args["replace"] = "false"
    assert not send(2)["ok"]
    dialog.jobs[84] = ("bulkAudio", Event())
    assert not send(3)["ok"]
    with pytest.raises(ValueError):
        dialog._save_config({})


def test_bulk_audio_flushes_editors_and_unblocks_before_work(dialog_module, monkeypatch):
    module = dialog_module
    dialog, browser, other, callbacks, taskman = _pending_fill(module, monkeypatch, 31, "bulkAudio")
    assert dialog.pending_fill == 31
    assert not browser.enabled
    assert not other.enabled
    callbacks[0]()
    taskman.run_in_background.assert_called_once()
    assert dialog.pending_fill is None
    assert browser.enabled
    assert other.enabled


def test_export_audio_keeps_windows_blocked_until_finish(dialog_module, monkeypatch):
    module = dialog_module
    dialog, browser, other, callbacks, taskman = _pending_fill(
        module, monkeypatch, 32, "exportAudio"
    )
    callbacks[0]()
    taskman.run_in_background.assert_called_once()
    assert not browser.enabled
    assert not other.enabled
    dialog.audio_work = SimpleNamespace(changes=None, col=None)
    done: Future[Any] = Future()
    done.set_result(None)
    dialog._finish_job(32, done)
    assert browser.enabled
    assert other.enabled


def test_cancel_bulk_audio_before_editors_saved(dialog_module, monkeypatch):
    module = dialog_module
    dialog, browser, other, callbacks, taskman = _pending_fill(module, monkeypatch, 33, "bulkAudio")
    assert dialog._local("cancel", {"id": 33}) is None
    assert browser.enabled
    assert other.enabled
    assert dialog.pending_fill is None
    assert not dialog.jobs
    taskman.run_in_background.assert_not_called()
    callbacks[0]()
    taskman.run_in_background.assert_not_called()
