import json
import re
import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from queue import Queue
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from anki_toolkit import default_config
from anki_toolkit.anki.ui_model import UiModel


@pytest.fixture
def dialog_module(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    for name in ("aqt", "aqt.qt", "aqt.webview", "aqt.theme", "aqt.utils"):
        monkeypatch.setitem(sys.modules, name, ModuleType(name))
    qt = sys.modules["aqt.qt"]
    monkeypatch.setattr(qt, "QDialog", object, raising=False)
    spec = spec_from_file_location(
        "anki_toolkit.anki.config_dialog",
        Path(__file__).parents[1] / "src/anki_toolkit/anki/config_dialog.py",
    )
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
            assert dialog._busy("mutation") and not jobs[0].done()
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
    register = Mock()
    monkeypatch.setattr(dialog_module.card_pitch, "register", register)
    links: list[str] = []
    hooks = SimpleNamespace(top_toolbar_did_init_links=[])
    monkeypatch.setattr(dialog_module._aqt, "gui_hooks", hooks, raising=False)
    dialog_module.register("test")
    toolbar = Mock()
    toolbar.create_link.return_value = "link"
    hooks.top_toolbar_did_init_links[0](links, toolbar)
    assert links == ["link"]
    timer = Mock()
    monkeypatch.setattr(dialog_module._qt, "QTimer", timer, raising=False)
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
    manager.getConfig.return_value = None
    with pytest.raises(ValueError):
        get_config()
