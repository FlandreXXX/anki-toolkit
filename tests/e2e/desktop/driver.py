"""Контрольный аддон стенда. Сеть заменена только на границе HTTP."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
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
        note.fields[:2] = ["あめ{雨}", "もんく{文句}"]
        col.add_note(note, 1)
    assert marker.read_text("utf8") == "данные"
    assert manager.getConfig(package) == json.loads(
        (output.parent / "expected.json").read_text("utf8")
    )
    assert service.user_entries()[0].term == "雨"
    assert (
        service.verify("jmdict").archive.sha256
        == hashlib.sha256((output.parent / "JMdict.gz").read_bytes()).hexdigest()
    )
    assert len(service.list()) >= 2
    assert aqt.mw.col.get_note(aqt.mw.col.find_notes("")[0]).fields[:2] == [
        "あめ{雨}",
        "もんく{文句}",
    ]
    col = aqt.mw.col
    (cid,) = col.find_cards("")
    card = col.get_card(cid)
    original = json.dumps(card.template(), sort_keys=True)
    template = output.parent / "template.json"
    if step == 1:
        template.write_text(original, "utf8")
    assert template.read_text("utf8") == original
    for _ in range(12):
        for side, raw in (("Question", card.question()), ("Answer", card.answer())):
            shown = aqt.gui_hooks.card_will_show(raw, card, "review" + side)
            assert "data-atk-pitch=" in shown, shown
    databases = 0
    for file in path.rglob("*"):
        if file.is_file():
            with file.open("rb") as stream:
                if stream.read(16) == b"SQLite format 3\x00":
                    databases += 1
                    with closing(sqlite3.connect(file)) as db:
                        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
    assert databases >= 2
    return service


def inspect_window(manager):
    qt = import_module("aqt.qt")
    frames = []
    dialog_type = import_module("anki_toolkit.anki.config_dialog").ConfigDialog
    elapsed = qt.QElapsedTimer()
    elapsed.start()

    failures = []

    def wait_for_import(dialog):
        if dialog.import_confirmation is not None:
            dialog.done(0)
        elif elapsed.elapsed() >= 25000:
            failures.append("Не получен запрос на замену JMdict")
            dialog.done(0)
        else:
            qt.QTimer.singleShot(50, lambda: wait_for_import(dialog))

    def capture():
        dialog = next(
            (
                w
                for w in qt.QApplication.topLevelWidgets()
                if isinstance(w, dialog_type) and w.isVisible()
            ),
            None,
        )
        if dialog is None or (not dialog.ready and elapsed.elapsed() < 15000):
            qt.QTimer.singleShot(200, capture)
            return
        if getattr(dialog, "ready", False):
            frames.append(dialog.grab().save(os.environ["TOOLKIT_FRAME"]))
        if step == 1 and not package.isdecimal():
            alternate = fixtures.jmdict_file(output.parent / "replacement.gz", date="2026-02-01")
            rid = dialog.last_id + 1
            dialog._start(rid, "mutation", lambda op: dialog._import(rid, alternate, None, op))
            wait_for_import(dialog)
        else:
            dialog.done(0)

    qt.QTimer.singleShot(2400, capture)
    manager.configAction(package)()
    assert not failures, failures
    assert frames == [True], "Окно настройки не загрузилось"


@contextmanager
def external_reader(folder):
    # Останавливаем настоящий CLI внутри транзакции чтения, до возврата списка.
    script = """
import sys
sys.path.insert(0,sys.argv[1])
from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import storage
original=storage.markers
def markers(db):
    result=original(db)
    print("ready",flush=True)
    assert sys.stdin.readline().strip()=="resume"
    return result
storage.markers=markers
raise SystemExit(main(["dictionary","list","--data-dir",sys.argv[2],"--json"]))
"""
    with subprocess.Popen(
        [
            sys.executable,
            "-I",
            "-X",
            "utf8",
            "-c",
            script,
            str(folder / "vendor"),
            str(folder / "user_files" / "dictionaries"),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf8",
    ) as process:
        assert process.stdout and process.stdin
        try:
            assert process.stdout.readline().strip() == "ready"
            yield
        finally:
            process.stdin.write("resume\n")
            process.stdin.flush()
            process.stdin.close()
            result = process.stdout.read()
            assert process.wait(timeout=20) == 0 and json.loads(result)


def check():
    manager = aqt.mw.addonManager
    folder = Path(manager.addonsFolder(package))
    if step == 0:
        install(manager)
        return
    toolkit = import_module("anki_toolkit")
    assert toolkit.__file__ and Path(toolkit.__file__).is_relative_to(folder)
    probe = folder / "probe.txt"
    expected = os.environ["TOOLKIT_PROBE"]
    if expected:
        assert probe.read_text() == expected
    else:
        assert not probe.exists()
    if step >= 2:
        assert toolkit.__version__ == os.environ["TOOLKIT_VERSION"]
    assert callable(manager.configAction(package))
    assert not list(folder.rglob("*.pyd"))
    service = check_data(manager, folder)
    print("Открытие окна настройки", flush=True)
    inspect_window(manager)
    print("Окно закрыто", flush=True)
    if step == 3:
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
            with service.pitch_snapshot() as snapshot:
                snapshot.lookup("文句", "もんく")
                ready.set()
                assert cancel.wait(15)

    if step == 2 and not package.isdecimal():
        marker = folder / "user_files" / "личное.txt"
        with external_reader(folder):
            if os.name != "nt":
                install(manager)
                return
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
            # Как в DownloaderInstaller, цикл Qt продолжает обслуживать главный поток.
            task_install = pool.submit(install, manager)
            qt = import_module("aqt.qt")
            loop = qt.QEventLoop()
            timer = qt.QTimer()
            timer.timeout.connect(lambda: loop.quit() if task_install.done() else None)
            timer.start(50)
            qt.QTimer.singleShot(20000, loop.quit)
            loop.exec()
            timer.stop()
            task_install.result(timeout=0)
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
