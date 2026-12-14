"""Контрольный аддон стенда. Сеть заменена только на границе HTTP."""

import json
import os
import sqlite3
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from importlib import import_module
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from zipfile import ZipFile

aqt = import_module("aqt")
addons = import_module("aqt.addons")
fixtures = import_module(str(__package__) + ".fixtures")
output = Path(os.environ["TOOLKIT_RESULT"])
step = int(output.stem)
package = os.environ["TOOLKIT_ID"]
archive = Path(os.environ["TOOLKIT_ARCHIVE"])


def install(manager):
    if package.isdecimal():
        item = import_module("anki.collection").AddonInfo(id=int(package), modified=step + 1)
        if step:
            assert manager.get_updated_addons([item]) == [item]
        with ZipFile(archive) as source:
            point = json.loads(source.read("manifest.json"))["min_point_version"]
        response = SimpleNamespace(
            status_code=200,
            headers={"content-disposition": "attachment; filename=Toolkit.ankiaddon"},
            url=f"https://example.invalid/?t={step + 1}&minpt={point}&maxpt={-point}&bidx=0",
        )
        client = SimpleNamespace(
            get=lambda url: response, stream_content=lambda resp: archive.read_bytes()
        )
        _, result = addons.download_and_install_addon(manager, client, int(package))
        assert not manager.get_updated_addons([item])
    else:
        result = manager.install(str(archive))
    assert isinstance(result, addons.InstallOk) and result.compatible, result


def check_data(manager, folder):
    dictionary = import_module("anki_toolkit.dictionaries")
    data = folder / "user_files"
    marker = data / "личное.txt"
    path = output.parent / "внешняя база" if package.isdecimal() else data / "dictionaries"
    service = dictionary.DictionaryService(path)
    if step == 1:
        data.mkdir(exist_ok=True)
        marker.write_text("данные", encoding="utf8")
        config = manager.getConfig(package)
        if package.isdecimal():
            config["dictionaries"]["data_dir"] = str(path)
        manager.writeConfig(package, config)
        (output.parent / "expected.json").write_text(json.dumps(config), "utf8")
        service.import_archive(
            fixtures.archive(
                output.parent / "pitch.zip",
                fixtures.index("a"),
                [fixtures.pitch(1)]
                + [fixtures.pitch(0, term=f"語{i}", reading="ご") for i in range(5000)],
            )
        )
        service.import_archive(fixtures.jmdict_file(output.parent / "JMdict.gz"))
        service.save_user_entry("雨", "あめ", (1,))
        col = aqt.mw.col
        note = col.new_note(col.models.current())
        note.fields[:2] = ["雨", "あめ"]
        col.add_note(note, 1)
    assert marker.read_text("utf8") == "данные"
    assert manager.getConfig(package) == json.loads(
        (output.parent / "expected.json").read_text("utf8")
    )
    assert service.user_entries()[0].term == "雨"
    assert len(service.list()) >= 2
    assert aqt.mw.col.get_note(aqt.mw.col.find_notes("")[0]).fields[:2] == ["雨", "あめ"]
    for file in path.rglob("*"):
        if file.is_file():
            with file.open("rb") as stream:
                if stream.read(16) == b"SQLite format 3\x00":
                    with closing(sqlite3.connect(file)) as db:
                        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
    return service


def inspect_window(manager):
    qt = import_module("aqt.qt")
    frames = []

    def capture():
        dialog = qt.QApplication.activeModalWidget()
        if dialog is None:
            return
        if getattr(dialog, "ready", False):
            frames.append(dialog.grab().save(os.environ["TOOLKIT_FRAME"]))
        dialog.done(0)

    qt.QTimer.singleShot(2400, capture)
    manager.configAction(package)()
    assert frames == [True], "Окно настройки не загрузилось"


def check():
    manager = aqt.mw.addonManager
    folder = Path(manager.addonsFolder(package))
    if step == 0:
        install(manager)
        return
    toolkit = import_module("anki_toolkit")
    assert toolkit.__file__ and Path(toolkit.__file__).is_relative_to(folder)
    assert callable(manager.configAction(package))
    assert not list(folder.rglob("*.pyd"))
    service = check_data(manager, folder)
    inspect_window(manager)
    if step == 3:
        assert (folder / "probe.txt").read_text() == "C"
        manager.toggleEnabled(package, False)
        assert not manager.addon_meta(package).enabled
        manager.toggleEnabled(package, True)
        manager.deleteAddon(package)
        return
    life = import_module("anki_toolkit.anki.lifetime").lifetime
    aqt.gui_hooks.addon_manager_will_install_addon(manager, "unrelated")
    assert not life.stopped.is_set()
    ready = Event()
    cancel = Event()

    def read():
        with life.use(cancel) as allowed:
            assert allowed
            service.lookup("文句", "もんく")
            with (folder / "user_files" / "личное.txt").open("rb"):
                ready.set()
                assert cancel.wait(15)

    if os.name == "nt" and step == 2 and not package.isdecimal():
        marker = folder / "user_files" / "личное.txt"
        with marker.open("rb"):
            try:
                install(manager)
            except PermissionError:
                assert marker.is_file() and life.stopped.is_set()
            else:
                raise AssertionError("Windows разрешила замену при открытом файле")
        install(manager)
        return
    with ThreadPoolExecutor(max_workers=2) as pool:
        task = pool.submit(read)
        assert ready.wait(10)
        if package.isdecimal():
            pool.submit(install, manager).result(timeout=20)
        else:
            install(manager)
        task.result()
    assert life.stopped.is_set()


def start():
    try:
        check()
        output.write_text("ok", "utf8")
    except Exception:
        output.write_text(traceback.format_exc(), "utf8")
    aqt.mw.unloadProfileAndExit()


aqt.gui_hooks.profile_did_open.append(lambda: import_module("aqt.qt").QTimer.singleShot(0, start))
