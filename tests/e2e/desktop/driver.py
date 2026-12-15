"""Контрольный аддон стенда. Сеть заменена только на границе HTTP."""

import hashlib
import html
import json
import os
import re
import sqlite3
import subprocess
import sys
import traceback
from contextlib import closing, contextmanager, suppress
from functools import partial
from importlib import import_module
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

aqt = import_module("aqt")
addons = import_module("aqt.addons")
fixtures = import_module(str(__package__) + ".fixtures")
output = Path(os.environ["TOOLKIT_RESULT"])
scenario = output.stem
revision = int(os.environ["TOOLKIT_REVISION"])
qt = import_module("aqt.qt")
package = os.environ["TOOLKIT_ID"]
archive = Path(os.environ["TOOLKIT_ARCHIVE"])
expected_priority = tuple(os.environ["TOOLKIT_PRIORITY"].split(","))
write_priority = tuple(os.environ["TOOLKIT_WRITE_PRIORITY"].split(","))
PHASE = Path("phase.txt")


def record_phase(name: str) -> None:
    with suppress(OSError):
        PHASE.write_text(name, "utf8")


def trace_call(owner, attribute: str, stage: str) -> None:
    original = getattr(owner, attribute)

    def wrapped(*args, **kwargs):
        record_phase(stage)
        result = original(*args, **kwargs)
        record_phase(stage + "-done")
        return result

    with suppress(AttributeError, TypeError):
        setattr(owner, attribute, wrapped)


def install(manager, dialog=None):
    lower, upper = json.loads(os.environ["TOOLKIT_LIMITS"])
    if package.isdecimal():
        item = import_module("anki.collection").AddonInfo(id=int(package), modified=revision)
        if scenario != "clean":
            assert manager.get_updated_addons([item]) == [item]
        response = SimpleNamespace(
            status_code=200,
            headers={"content-disposition": "attachment; filename=Toolkit.ankiaddon"},
            url=f"https://example.invalid/?t={revision}&minpt={lower}&maxpt={upper}&bidx=0",
        )
        client = SimpleNamespace(
            get=lambda url: response, stream_content=lambda resp: archive.read_bytes()
        )
        if dialog is None:
            _, result = addons.download_and_install_addon(manager, client, int(package))
        else:
            result = background_install(manager, dialog, client)
        assert not manager.get_updated_addons([item])
    else:
        result = manager.install(str(archive))
    assert isinstance(result, addons.InstallOk) and result.compatible, result
    meta = manager.addon_meta(package)
    assert (meta.min_version, meta.max_version) == (lower, upper)
    assert meta.compatible()


def dictionary_path(folder):
    return (
        output.parent / "внешняя база"
        if package.isdecimal()
        else folder / "user_files" / "dictionaries"
    )


def check_data(manager, folder):
    dictionary = import_module("anki_toolkit.dictionaries")
    data = folder / "user_files"
    marker = data / "личное.txt"
    path = dictionary_path(folder)
    service = dictionary.DictionaryService(path)
    if scenario in {"upgrade", "seed"}:
        data.mkdir(exist_ok=True)
        marker.write_text("данные", encoding="utf8")
        config = manager.getConfig(package)
        if package.isdecimal():
            config["dictionaries"]["data_dir"] = str(path)
        config["display"]["padding"] = 13.0
        config["dictionaries"]["check_for_updates"] = False
        (output.parent / "expected.json").write_text(json.dumps(config), "utf8")
        if os.environ["TOOLKIT_PROBE"] == "A":
            # Имитация старой схемы без одного необязательного параметра оформления.
            del config["display"]["corner_radius"]
        manager.writeConfig(package, config)
        service.import_archive(
            fixtures.archive(
                output.parent / "pitch.zip",
                fixtures.index("a"),
                [fixtures.pitch(1)]
                + [fixtures.pitch(0, term=f"語{i}", reading="ご") for i in range(5000)],
            ),
            source_id="sample",
        )
        service.import_archive(fixtures.jmdict_file(output.parent / "JMdict.gz"))
        service.save_user_entry("雨", "あめ", (1,))
        service.save_user_entry("花", "はな", (2,))
        service.priority(expected_priority)
        col = aqt.mw.col
        note = col.new_note(col.models.current())
        note.fields[:2] = ["あめ{雨}", "もんく{文句}"]
        col.add_note(note, 1)
    assert marker.read_text("utf8") == "данные"
    config_type = import_module("anki_toolkit.core.config").Config
    expected = json.loads((output.parent / "expected.json").read_text("utf8"))
    assert config_type.from_mapping(manager.getConfig(package)) == config_type.from_mapping(
        expected
    )
    assert sorted((e.term, e.reading, e.positions) for e in service.user_entries()) == [
        ("花", "はな", (2,)),
        ("雨", "あめ", (1,)),
    ]
    assert service.priority() == expected_priority
    assert {i.source.id: i.state for i in service.list()} == dict.fromkeys(
        service.priority(), "installed"
    )
    for identifier, filename in (("sample", "pitch.zip"), ("jmdict", "JMdict.gz")):
        assert (
            service.verify(identifier).archive.sha256
            == hashlib.sha256((output.parent / filename).read_bytes()).hexdigest()
        )
    for term, reading, source, pitch in (
        ("文句", "もんく", "sample", 1),
        ("語4999", "ご", "sample", 0),
        ("雨", "あめ", "user", 1),
    ):
        assert [
            (m.source_id, m.pitch["position"]) for m in service.lookup(term, reading).matches
        ] == [(source, pitch)]
    assert aqt.mw.col.get_note(aqt.mw.col.find_notes("")[0]).fields[:2] == [
        "あめ{雨}",
        "もんく{文句}",
    ]
    col = aqt.mw.col
    (cid,) = col.find_cards("")
    card = col.get_card(cid)
    original = json.dumps(card.template(), sort_keys=True)
    template = output.parent / "template.json"
    if scenario in {"upgrade", "seed"}:
        template.write_text(original, "utf8")
    assert template.read_text("utf8") == original
    for attempt in range(12):
        for side, raw in (("Question", card.question()), ("Answer", card.answer())):
            shown = aqt.gui_hooks.card_will_show(raw, card, "review" + side)
            rows = [
                json.loads(html.unescape(v)) for v in re.findall(r'data-atk-pitch="([^"]+)"', shown)
            ]
            expected_rows = [(["あ", "め"], ["H", "L"])]
            if side == "Answer":
                expected_rows.append((["も", "ん", "く"], ["H", "L", "L"]))
            assert [(r["morae"], r["tones"]) for r in rows] == expected_rows, shown
            if not attempt:
                render(shown, len(rows))
    databases = 0
    for file in path.rglob("*"):
        if file.is_file():
            with file.open("rb") as stream:
                if stream.read(16) == b"SQLite format 3\x00":
                    databases += 1
                    with closing(sqlite3.connect(file)) as db:
                        assert db.execute("pragma integrity_check").fetchall() == [("ok",)]
    assert databases >= 2


def wait_until(predicate):
    timer = qt.QElapsedTimer()
    timer.start()
    while not predicate():
        assert timer.elapsed() < 20000, "Истекло время ожидания Anki"
        loop = qt.QEventLoop()
        qt.QTimer.singleShot(40, loop.quit)
        loop.exec()


def evaluate(web, script):
    results = []
    web.evalWithCallback(script, results.append)
    wait_until(lambda: results)
    return results[0]


def render(shown, count):
    record_phase("render")
    # Без родителя временный WebView может пережить QApplication при выходе.
    web = import_module("aqt.webview").AnkiWebView(parent=aqt.mw)
    web.setWindowFlags(web.windowFlags() | qt.Qt.WindowType.Window)
    try:
        web.stdHtml(f'<div id="qa">{shown}</div>', context=aqt.mw.reviewer)
        web.show()
        script = """Array.from(document.querySelectorAll('[data-atk-pitch]')).filter(
            e=>Array.from(e.querySelectorAll('svg path')).some(p=>
                p.getTotalLength()>0 && p.getBoundingClientRect().width>0)).length"""
        wait_until(lambda: evaluate(web, script) == count)
    finally:
        record_phase("render-cleanup")
        web.cleanup()
        web.close()
    record_phase("render-done")


def concurrent_install(manager, dialog):
    life = import_module("anki_toolkit.anki.lifetime").lifetime
    aqt.gui_hooks.addon_manager_will_install_addon(manager, "unrelated")
    assert not life.stopped.is_set()
    rid = dialog.last_id + 1
    if scenario == "confirm":
        alternate = fixtures.jmdict_file(output.parent / "replacement.gz", date="2026-02-01")
        dialog._start(rid, "mutation", lambda op: dialog._import(rid, alternate, None, op))
        wait_until(lambda: dialog.import_confirmation is not None)
        install(manager)
    else:
        active_transaction(manager, dialog, rid)
    assert life.stopped.is_set()
    content = import_module("aqt.webview").WebContent(body="", head="", css=[], js=[])
    aqt.gui_hooks.webview_will_set_content(content, aqt.mw.reviewer)
    assert not any("card-pitch" in url for url in content.css + content.js)
    wait_until(lambda: not dialog.alive)


def active_transaction(manager, dialog, rid):
    storage = import_module("anki_toolkit.dictionaries.storage")
    writing = scenario == "write"
    boundary = "priorities" if writing else "markers"
    original = getattr(storage, boundary)
    original_transaction = storage.transaction
    ready = Event()
    released = Event()
    checked = Event()
    held = []
    observations = {}

    def record(connection, event, active=None):
        observations.setdefault(id(connection), []).append((event, active))

    @contextmanager
    def observe_transaction(db, *args, **kwargs):
        failed = False
        try:
            with original_transaction(db, *args, **kwargs):
                yield
        except BaseException:
            failed = True
            raise
        finally:
            record(db, "rollback" if failed else "commit", db.in_transaction)

    @contextmanager
    def observe_closing(connection):
        try:
            yield connection
        finally:
            try:
                connection.close()
            finally:
                if held and connection is held[0]:
                    released.set()
            record(connection, "closed")

    def hold(db, *args):
        result = original(db, *args)
        assert db.in_transaction
        assert not held
        held.append(db)
        ready.set()
        assert dialog.jobs[rid][1].wait(12), "Отмена не доставлена"
        record(db, "cancelled", db.in_transaction)
        return result

    def before_replace(owner, name):
        if owner is not manager or name != package:
            return
        assert held, "Операция не началась до замены пакета"
        events = observations.get(id(held[0]), [])
        assert events in (
            [("cancelled", True), ("commit", False), ("closed", None)],
            [("cancelled", True), ("rollback", False), ("closed", None)],
        ), f"Замена началась до освобождения ресурсов операции: {events}"
        checked.set()

    hook = aqt.gui_hooks.addon_manager_will_install_addon
    hook.append(before_replace)
    cancelled = None
    try:
        with (
            patch.object(storage, "transaction", observe_transaction),
            patch.object(storage, "closing", observe_closing),
            patch.object(storage, boundary, hold),
        ):
            try:
                action = "priority" if writing else "sources"
                args = {"order": list(write_priority)} if writing else {}
                dialog._bridge("anki-toolkit:" + json.dumps(dict(id=rid, action=action, args=args)))
                assert ready.wait(8), dialog.jobs
                cancelled = dialog.jobs[rid][1]
                install(manager, dialog)
                assert checked.is_set(), "Граница замены не проверена"
                if writing:
                    dictionary = import_module("anki_toolkit.dictionaries")
                    service = dictionary.DictionaryService(
                        dictionary_path(Path(manager.addonsFolder(package)))
                    )
                    assert service.priority() == write_priority
            finally:
                if not released.is_set():
                    if cancelled is not None:
                        cancelled.set()
                    released.wait(12)
    finally:
        hook.remove(before_replace)


def background_install(manager, dialog, client):
    snapshot = Event()
    resume = Event()
    hooks = aqt.gui_hooks
    before = hooks.addon_manager_will_install_addon

    def pause(owner, name):
        snapshot.set()
        assert resume.wait(8)
        before(owner, name)

    results = []
    downloader = addons.DownloaderInstaller(aqt.mw, manager, client)
    with patch.object(hooks, "addon_manager_will_install_addon", pause):
        downloader.download([int(package)], results.extend)
        try:
            wait_until(snapshot.is_set)
            config = manager.getConfig(package)
            config["display"]["padding"] = 14.0
            try:
                dialog._local("saveConfig", {"config": config})
            except ValueError as error:
                assert "Дождитесь" in str(error)
            else:
                raise AssertionError("Сохранение после снимка метаданных")
        finally:
            resume.set()
        wait_until(lambda: results)
    ((identifier, result),) = results
    assert identifier == int(package)
    return result


def check_window(manager, dialog):
    assert dialog is not None
    web = dialog.findChild(import_module("aqt.webview").AnkiWebView)
    wait_until(
        lambda: evaluate(
            web,
            "document.body.innerText.length>40 && "
            "!!document.querySelector('button:not(:disabled)')",
        )
    )
    assert dialog.grab().save(os.environ["TOOLKIT_FRAME"])
    if scenario in {"read", "write", "confirm"}:
        concurrent_install(manager, dialog)
    else:
        dialog.done(0)


def inspect_window(manager):
    failures = []

    def capture():
        record_phase("window-check")
        dialog = next(
            (
                w
                for w in qt.QApplication.topLevelWidgets()
                if w.windowTitle() == "Anki Toolkit" and w.isVisible()
            ),
            None,
        )
        try:
            check_window(manager, dialog)
        except Exception as error:
            failures.append(error)
            if dialog is not None:
                dialog.done(0)

    record_phase("window-open")
    qt.QTimer.singleShot(2400, capture)
    manager.configAction(package)()
    record_phase("window-closed")
    if failures:
        raise failures[0]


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


def interrupted_install(manager, folder):
    life = import_module("anki_toolkit.anki.lifetime").lifetime
    meta = manager.addonMeta(package)
    marker = folder / "user_files" / "личное.txt"
    launcher = (folder / "__init__.py").read_bytes()
    # Нулевой срок моделирует исчерпание ожидания до первого удаления.
    with life.use() as allowed, patch.object(life, "stop", partial(life.stop, 0)):
        assert allowed
        try:
            install(manager)
        except TimeoutError:
            assert life.stopped.is_set()
        else:
            raise AssertionError("Установка не дождалась освобождения")
    assert manager.addonMeta(package) == meta and (folder / "__init__.py").read_bytes() == launcher
    extract = ZipFile.extract

    def interrupt(source, member, *args, **kwargs):
        if member == "config.json":
            raise InterruptedError
        return extract(source, member, *args, **kwargs)

    with patch.object(ZipFile, "extract", interrupt):
        try:
            install(manager)
        except InterruptedError:
            assert marker.read_text("utf8") == "данные"
            assert not (folder / "meta.json").exists()
            assert (folder / "__init__.py").exists()
        else:
            raise AssertionError("Распаковка не прервана")
    install(manager)
    # Ручное восстановление пользовательских настроек из резервной копии.
    manager.writeConfig(package, meta["config"])


def check():
    manager = aqt.mw.addonManager
    folder = Path(manager.addonsFolder(package))
    if scenario == "clean":
        install(manager)
        return
    meta = manager.addon_meta(package)
    if scenario == "migrate":
        assert not meta.compatible() and "anki_toolkit" not in sys.modules
        if package.isdecimal():
            item = import_module("anki.collection").AddonInfo(
                id=int(package), modified=meta.installed_at
            )
            assert manager.get_updated_addons([item]) == [item]
        install(manager)
        return
    assert meta.compatible()
    assert "anki_toolkit" in sys.modules, "Anki не загрузил дополнение штатным механизмом"
    assert callable(manager.configAction(package)), "Окно настройки не зарегистрировано"
    toolkit = import_module("anki_toolkit")
    assert toolkit.__file__ and Path(toolkit.__file__).is_relative_to(folder)
    probe = folder / "probe.txt"
    expected = os.environ["TOOLKIT_PROBE"]
    if expected:
        assert probe.read_text() == expected
    else:
        assert not probe.exists()
    assert toolkit.__version__ == os.environ["TOOLKIT_VERSION"]
    assert not list(folder.rglob("*.pyd"))
    check_data(manager, folder)
    print("Открытие окна настройки", flush=True)
    inspect_window(manager)
    print("Окно закрыто", flush=True)
    if scenario == "remove":
        manager.toggleEnabled(package, False)
        assert not manager.addon_meta(package).enabled
        manager.toggleEnabled(package, True)
        manager.deleteAddon(package)
        return
    if scenario == "upgrade":
        install(manager)
    elif scenario == "recovery":
        interrupted_install(manager, folder)
    elif scenario == "locked":
        life = import_module("anki_toolkit.anki.lifetime").lifetime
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


def start():
    record_phase("check")
    try:
        check()
        output.write_text("ok", "utf8")
    except Exception:
        output.write_text(traceback.format_exc(), "utf8")
    trace_call(aqt.mw, "cleanupAndExit", "cleanup")
    trace_call(aqt.mw.mediaServer, "shutdown", "media-shutdown")
    trace_call(aqt.mw.backend, "await_backup_completion", "backup-wait")
    trace_call(aqt.mw.app, "exit", "app-exit")
    record_phase("unload-request")
    aqt.mw.unloadProfileAndExit()
    record_phase("unload-returned")


aqt.gui_hooks.profile_did_open.append(lambda: import_module("aqt.qt").QTimer.singleShot(0, start))
