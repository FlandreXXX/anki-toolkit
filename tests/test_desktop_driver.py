"""Проверки контрольного аддона нативной приёмки Anki."""

from __future__ import annotations

import importlib.util
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest


def load_driver(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, qt):
    package_name = "desktop_driver_test"
    package = ModuleType(package_name)
    package.__path__ = []
    helpers = ModuleType(f"{package_name}.web_helpers")

    def wait_until(predicate, seconds=20):
        deadline = time.monotonic() + seconds
        while not predicate():
            if time.monotonic() >= deadline:
                raise TimeoutError("Истекло время ожидания теста")
            time.sleep(0.001)

    helpers.__dict__["wait_until"] = wait_until
    helpers.__dict__["evaluate"] = lambda *_: None
    fixtures = ModuleType(f"{package_name}.fixtures")
    aqt = ModuleType("aqt")
    aqt.__dict__["qt"] = qt
    aqt.__dict__["addons"] = ModuleType("aqt.addons")
    aqt.__dict__["gui_hooks"] = SimpleNamespace(profile_did_open=[])
    monkeypatch.setitem(sys.modules, package_name, package)
    monkeypatch.setitem(sys.modules, f"{package_name}.web_helpers", helpers)
    monkeypatch.setitem(sys.modules, f"{package_name}.fixtures", fixtures)
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    monkeypatch.setitem(sys.modules, "aqt.addons", aqt.addons)
    monkeypatch.setitem(sys.modules, "aqt.qt", qt)
    monkeypatch.setenv("TOOLKIT_RESULT", str(tmp_path / "upgrade.txt"))
    monkeypatch.setenv("TOOLKIT_REVISION", "1")
    monkeypatch.setenv("TOOLKIT_ID", "anki_toolkit_local")
    monkeypatch.setenv("TOOLKIT_ARCHIVE", str(tmp_path / "candidate.ankiaddon"))
    monkeypatch.setenv("TOOLKIT_PRIORITY", "user,sample,jmdict")
    monkeypatch.setenv("TOOLKIT_WRITE_PRIORITY", "jmdict,user,sample")
    path = Path(__file__).parent / "e2e/desktop/driver.py"
    spec = importlib.util.spec_from_file_location(f"{package_name}.driver", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_window_capture_waits_for_ready_content_without_fixed_delay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[str] = []
    scheduled: list[tuple[int, Callable[[], None]]] = []
    frame = tmp_path / "frame.png"

    class Timer:
        @staticmethod
        def singleShot(delay: int, callback: Callable[[], None]) -> None:
            scheduled.append((delay, callback))

    class Web:
        pass

    web = Web()

    class Grab:
        def save(self, path: str) -> bool:
            events.append(f"save:{Path(path).name}")
            return True

    class Dialog:
        def isVisible(self) -> bool:
            return True

        def windowTitle(self) -> str:
            return "Anki Toolkit"

        def findChild(self, kind):
            assert kind is Web
            return web

        def grab(self):
            return Grab()

        def done(self, code: int) -> None:
            events.append(f"done:{code}")

    dialog = Dialog()

    class Application:
        @staticmethod
        def topLevelWidgets():
            return [dialog]

    qt = SimpleNamespace(
        QTimer=Timer,
        QApplication=Application,
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOOLKIT_FRAME", str(frame))
    driver = load_driver(monkeypatch, tmp_path, qt)
    monkeypatch.setitem(sys.modules, "aqt.webview", SimpleNamespace(AnkiWebView=Web))
    checks = iter([False, True])

    def evaluate(_web, script: str) -> bool:
        assert "document.body.innerText.length>40" in script
        value = next(checks)
        events.append(f"ready:{value}")
        return value

    monkeypatch.setattr(driver, "evaluate", evaluate)

    def config_action(module: str):
        assert module == "anki_toolkit_local"

        def open_config() -> None:
            assert scheduled
            assert len(scheduled) == 1
            delay, callback = scheduled.pop()
            assert delay == 0
            callback()

        return open_config

    manager = SimpleNamespace(configAction=config_action)
    driver.inspect_window(manager)

    assert events == ["ready:False", "ready:True", "save:frame.png", "done:0"]
    assert (tmp_path / "phase.txt").read_text("utf-8") == "window-closed"
