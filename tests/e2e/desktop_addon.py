"""Запуск живой проверки в чистом профиле Anki Desktop."""

import json
import os
import sqlite3
import sys
import traceback
from dataclasses import asdict
from hashlib import file_digest, sha256
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from time import perf_counter
from typing import Any

from anki_toolkit import __version__
from anki_toolkit.cli.pitch import json_document
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.pitch_accent import analyze_request

from .deck_reference import read_notes

_AQ = import_module("aqt")
_QT = import_module("aqt.qt")
_COLLECTION = import_module("anki.collection")


def _digest(value: object) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _files(path: Path) -> dict[str, str]:
    return {
        str(file.relative_to(path)): _sha(file)
        for file in sorted(path.rglob("*"))
        if file.is_file()
    }


def _collection_state(col: Any) -> dict[str, str]:
    queries = {
        "notes": "SELECT * FROM notes ORDER BY id",
        "cards": "SELECT * FROM cards ORDER BY id",
        "review_log": "SELECT * FROM revlog ORDER BY id",
        "decks": "SELECT id, name, mtime_secs, usn, hex(common), hex(kind) FROM decks ORDER BY id",
        "note_types": "SELECT id, name, mtime_secs, usn, hex(config) FROM notetypes ORDER BY id",
        "fields": "SELECT ntid, ord, name, hex(config) FROM fields ORDER BY ntid, ord",
        "templates": """
            SELECT ntid, ord, name, mtime_secs, usn, hex(config) FROM templates ORDER BY ntid, ord
        """,
    }
    return {key: _digest(col.db.all(query)) for key, query in queries.items()}


def _resources() -> dict[str, int]:
    with Path("/proc/self/status").open(encoding="utf-8") as stream:
        memory = next(int(line.split()[1]) for line in stream if line.startswith("VmRSS:"))
    return {"rss_kib": memory, "open_fds": len(list(Path("/proc/self/fd").iterdir()))}


def _wait_for_save(dialog: Any) -> None:
    loop = _QT.QEventLoop()
    timer = _QT.QTimer()
    timer.timeout.connect(lambda: loop.quit() if not dialog.busy else None)
    timer.start(20)
    _QT.QTimer.singleShot(5000, loop.quit)
    loop.exec()
    timer.stop()
    assert not dialog.busy, "Словарная запись не сохранилась за пять секунд."


def _configuration(service: DictionaryService) -> dict[str, bool]:
    adapter = import_module("anki_toolkit.anki.config_dialog")
    action = _AQ.mw.addonManager.configAction("anki_toolkit_config")
    assert action is not None
    failures: list[str] = []
    baseline = service.lookup("お嬢さん", "おじょうさん")
    assert baseline.status == "match"
    other = service.save_user_entry("電源を切る", "でんげんをきる", (0,))

    def click(widget: Any, name: str) -> None:
        button = widget.findChild(_QT.QPushButton, name)
        assert button is not None and button.isEnabled(), name
        button.click()

    def edit(*, create: bool) -> None:
        widget = _QT.QApplication.activeModalWidget()
        try:
            assert isinstance(widget, adapter.EntryDialog)
            if create:
                widget.findChild(_QT.QLineEdit, "term").setText("お嬢さん")
                widget.findChild(_QT.QLineEdit, "reading").setText("おじょうさん")
                click(widget, "buildMorae")
            table = widget.findChild(_QT.QTableWidget, "toneTable")
            save = widget.findChild(_QT.QPushButton, "saveEntry")
            preview = widget.findChild(_QT.QTextBrowser, "contourPreview")
            following = table.columnCount() - 1
            if create:
                click(widget, "previewEntry")
                assert not save.isEnabled() and "мор" in preview.toPlainText()
                for col in range(following):
                    if col != 1:
                        table.cellWidget(0, col).setCurrentText("L")
                table.cellWidget(0, following).setCurrentText("H")
                click(widget, "previewEntry")
                assert not save.isEnabled() and "варианта 1" in preview.toPlainText()
                table.cellWidget(0, 1).setCurrentText("L")
                click(widget, "addVariant")
                click(widget, "previewEntry")
                assert not save.isEnabled() and "варианта 2" in preview.toPlainText()
                for col in range(following):
                    table.cellWidget(1, col).setCurrentText("L")
            else:
                click(widget, "previewEntry")
                assert save.isEnabled()
                table.cellWidget(0, 0).setCurrentText("H")
                table.cellWidget(0, following).setCurrentText("L")
            assert not save.isEnabled()
            click(widget, "previewEntry")
            assert "●" in preview.toPlainText()
            click(widget, "saveEntry")
        except Exception:
            failures.append(traceback.format_exc())
            widget.reject()

    def confirm() -> None:
        widget = _QT.QApplication.activeModalWidget()
        try:
            assert isinstance(widget, _QT.QMessageBox)
            widget.button(_QT.QMessageBox.StandardButton.Yes).click()
        except Exception:
            failures.append(traceback.format_exc())
            widget.reject()

    def exercise() -> None:
        dialog = _QT.QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, adapter.ConfigDialog)
            assert {"jmdict", "kanjium", "user"} == set(dialog.ids)
            tabs = dialog.findChild(_QT.QTabWidget)
            tabs.setCurrentWidget(dialog.findChild(_QT.QWidget, "analysisTab"))
            analysis_input = dialog.findChild(_QT.QLineEdit, "analysisInput")
            analysis_input.setText("{工場}")
            click(dialog, "analyze")
            _wait_for_save(dialog)
            rendered = dialog.findChild(_QT.QTextBrowser, "analysisResult").toPlainText()
            assert "こうじょう" in rendered and "こうば" in rendered and "●" in rendered
            analysis_input.setText("工場")
            click(dialog, "analyze")
            _wait_for_save(dialog)
            assert (
                "{написание}" in dialog.findChild(_QT.QTextBrowser, "analysisResult").toPlainText()
            )
            tabs.setCurrentWidget(dialog.findChild(_QT.QWidget, "userTab"))
            user_filter = dialog.findChild(_QT.QLineEdit, "userFilter")
            users = dialog.findChild(_QT.QListWidget, "userEntries")
            user_filter.setText("お嬢")
            assert users.currentItem() is None
            _QT.QTimer.singleShot(20, lambda: edit(create=True))
            click(dialog, "addEntry")
            _wait_for_save(dialog)
            first = next(item for item in service.user_entries() if item != other)
            assert first.positions == ("LLLLLH", "LLLLL")
            assert service.lookup(first.term, first.reading).matches[0].source_id == "user"
            assert users.count() == 2 and users.currentItem().text().startswith("お嬢さん")
            user_filter.setText("デンゲン")
            assert users.currentItem().text().startswith("電源を切る")
            user_filter.setText("オジョウ")
            assert users.currentItem().text().startswith("お嬢さん")
            _QT.QTimer.singleShot(20, lambda: edit(create=False))
            click(dialog, "editEntry")
            _wait_for_save(dialog)
            edited = next(item for item in service.user_entries() if item != other)
            assert edited.positions == ("HLLLLL", "LLLLL")
            _QT.QTimer.singleShot(20, confirm)
            click(dialog, "removeEntry")
            _wait_for_save(dialog)
            assert service.user_entries() == (other,) and users.currentItem() is None
            assert service.lookup("お嬢さん", "おじょうさん").matches == baseline.matches
        except Exception:
            failures.append(traceback.format_exc())
        finally:
            dialog.accept()

    _QT.QTimer.singleShot(20, exercise)
    action()
    service.remove_user_entry(other)
    assert not failures, "\n".join(failures)
    return dict.fromkeys(
        (
            "native_config_action",
            "multi_reading_analysis",
            "strict_input",
            "filter",
            "create",
            "preview",
            "edit",
            "remove",
        ),
        True,
    )


def _run(config: dict[str, Any], phase: str) -> dict[str, Any]:
    col = _AQ.mw.col
    data_dir = Path(config["data_dir"])
    reports = Path(config["reports"])
    toolkit = import_module("anki_toolkit")
    assert __version__ == version("anki-toolkit") == config["version"]
    module_file = toolkit.__file__
    assert module_file is not None
    assert Path(module_file).is_relative_to(Path(config["site_packages"]))
    package = Path(config["package"])
    assert package.is_file(), f"Отсутствует APKG: {package}."
    if phase == "import":
        assert not col.find_notes(""), "Профиль для импорта должен быть пустым."
        col.import_anki_package(
            _COLLECTION.ImportAnkiPackageRequest(
                package_path=str(package),
                options=_COLLECTION.ImportAnkiPackageOptions(
                    with_scheduling=True, with_deck_configs=True
                ),
            )
        )
    note_ids, card_ids = col.find_notes(""), col.find_cards("")
    card_counts = dict(
        col.db.all(
            "SELECT notes.guid, count(*) FROM cards "
            "JOIN notes ON cards.nid = notes.id GROUP BY notes.guid"
        )
    )
    entries = read_notes(col, note_ids, config["note_types"])
    assert col.db.scalar("PRAGMA integrity_check") == "ok"
    original = _collection_state(col)
    media = _files(Path(col.media.dir()))
    dictionary = DictionaryService(data_dir)
    if phase == "configuration":
        outcome = _configuration(dictionary)
        assert _collection_state(col) == original and _files(Path(col.media.dir())) == media
        return outcome
    apkg_hash = _sha(package)
    if phase == "import":
        (reports / "desktop-inputs.json").write_text(
            json.dumps(
                {
                    "notes": len(note_ids),
                    "cards": len(card_ids),
                    "apkg_sha256": apkg_hash,
                    "entries": entries,
                    "edge_inputs": config["edge_inputs"],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    storage_before = _files(data_dir)
    inputs = [
        value
        for item in entries
        if (
            value := item["input"]
            or (item.get("field_value") if item["reason"] == "invalid_input" else None)
        )
        is not None
    ]
    edge_inputs: list[str] = config["edge_inputs"]

    def batch() -> list[Any]:
        return [analyze_request(value, dictionary) for value in inputs + edge_inputs]

    resource_samples = [_resources()]
    started = perf_counter()
    values = batch()
    loops = config["analysis_rounds"]
    assert loops >= 2
    for _ in range(loops - 1):
        assert batch() == values
        resource_samples.append(_resources())
    elapsed = perf_counter() - started
    assert resource_samples[-1]["open_fds"] == resource_samples[0]["open_fds"]
    assert resource_samples[-1]["rss_kib"] - resource_samples[1]["rss_kib"] < 32 * 1024
    assert _collection_state(col) == original, "Анализ изменил таблицы коллекции."
    assert _files(Path(col.media.dir())) == media, "Анализ изменил медиа."
    assert _files(data_dir) == storage_before, "Анализ изменил файлы словаря."
    assert col.db.scalar("PRAGMA integrity_check") == "ok"
    documents = iter(json_document(result) for result in values[: len(inputs)])
    return {
        "anki": import_module("anki.buildinfo").version,
        "executable": sys.executable,
        "python": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "pid": os.getpid(),
        "product": __version__,
        "module": module_file,
        "wheel_sha256": config["wheel_sha256"],
        "apkg_sha256": apkg_hash,
        "notes": len(note_ids),
        "cards": len(card_ids),
        "card_counts": card_counts,
        "media_files": len(media),
        "startup_state": original,
        "media_hash": _digest(media),
        "storage_hashes": storage_before,
        "installations": [asdict(item) for item in dictionary.list()],
        "stress": {
            "rounds": loops,
            "calls": loops * len(values),
            "seconds": elapsed,
            "resources": resource_samples,
        },
        "edge": [json_document(result) for result in values[len(inputs) :]],
        "results": [
            item
            | {
                "analysis": next(documents)
                if item["input"] is not None or item["reason"] == "invalid_input"
                else None
            }
            for item in entries
        ],
    }


def _start() -> None:
    config = json.loads(Path(os.environ["ANKI_PITCH_E2E_CONFIG"]).read_text(encoding="utf-8"))
    phase = os.environ["ANKI_PITCH_E2E_PHASE"]
    output = Path(config["reports"]) / f"desktop-{phase}.json"
    try:
        summary = {"ok": True, **_run(config, phase)}
    except Exception:
        summary = {"ok": False, "error": traceback.format_exc()}
    output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    _AQ.mw.unloadProfileAndExit()


_AQ.gui_hooks.profile_did_open.append(lambda: _QT.QTimer.singleShot(0, _start))
