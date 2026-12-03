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
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from unittest.mock import patch

from anki_toolkit import __version__
from anki_toolkit.anki import dictionary_directory
from anki_toolkit.cli.pitch import json_document
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.dictionaries.user import UserEntry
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


def _contour_rows(view: Any) -> list[tuple[str, ...]]:
    return [
        tuple(
            "".join(
                table.cellAt(row, column).firstCursorPosition().block().text()
                for column in range(1, table.columns())
            )
            for row in (1, 2)
        )
        for table in view.document().rootFrame().childFrames()
        if isinstance(table, _QT.QTextTable)
    ]


def _configuration(service: DictionaryService, data_dir: Path) -> dict[str, bool]:
    adapter = import_module("anki_toolkit.anki.config_dialog")
    action = _AQ.mw.addonManager.configAction("anki_toolkit_config")
    assert action is not None
    failures: list[str] = []
    existing = service.user_entries()
    existing_terms = {item.term for item in existing}
    term = "お嬢さん"
    other_term = "電源を切る"
    while term in existing_terms:
        term += "〇"
    while other_term in existing_terms:
        other_term += "〇"
    baseline = service.lookup(term, "おじょうさん")
    other = service.save_user_entry(other_term, "でんげんをきる", (0,))

    def click(widget: Any, name: str) -> None:
        button = widget.findChild(_QT.QPushButton, name)
        assert button is not None and button.isEnabled(), name
        button.click()

    def edit(*, create: bool) -> None:
        widget = _QT.QApplication.activeModalWidget()
        try:
            assert isinstance(widget, adapter.EntryDialog)
            if create:
                widget.findChild(_QT.QLineEdit, "term").setText(term)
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
            first = ("·····●", "●●●●●·") if create else ("●·····", "·●●●●●")
            assert _contour_rows(preview) == [first, ("······", "●●●●●·")]
            assert "не задан" in preview.toPlainText()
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

    def check_import(dialog: Any) -> None:
        before = service.list()
        messages = []
        timer = _QT.QTimer()

        def decline() -> None:
            widget = _QT.QApplication.activeModalWidget()
            if isinstance(widget, _QT.QMessageBox):
                messages.append(widget.text())
                widget.button(_QT.QMessageBox.StandardButton.No).click()

        timer.timeout.connect(decline)
        with TemporaryDirectory() as work:
            source = Path(work) / "source.data"
            source.write_text(
                "<JMdict><entry><ent_seq>1</ent_seq><r_ele><reb>ご</reb></r_ele>"
                "<sense><gloss>word</gloss></sense></entry></JMdict>",
                encoding="utf-8",
            )
            with (
                patch.object(_QT.QFileDialog, "getOpenFileName", return_value=(str(source), "")),
                patch.object(_QT.QInputDialog, "getText", return_value=("", True)),
            ):
                timer.start(10)
                try:
                    dialog._import()
                    _wait_for_save(dialog)
                finally:
                    timer.stop()
        assert messages == ["Заменить содержимое источника jmdict?"]
        assert service.list() == before

    def exercise() -> None:
        dialog = _QT.QApplication.activeModalWidget()
        try:
            legacy = adapter.EntryDialog(UserEntry("客", "きャく", ("LHLH",)), dialog)
            click(legacy, "previewEntry")
            assert _contour_rows(legacy.view) == [("··●", "●●·")]
            assert legacy.entry.positions == ("LLH",)
            legacy.reject()

            def unexpected_failure() -> None:
                raise RuntimeError("Проверка фонового отказа.")

            dialog._run(unexpected_failure)
            _wait_for_save(dialog)
            assert dialog.isEnabled()
            assert dialog.status.text() == "Словарная операция завершилась с ошибкой."

            assert isinstance(dialog, adapter.ConfigDialog)
            assert dialog.service.user_entries() == (*existing, other)
            assert set(dialog.ids) == {item.source.id for item in service.list()}
            check_import(dialog)
            assert (
                dictionary_directory(Path(_AQ.mw.addonManager.addonsFolder("anki_toolkit_config")))
                == data_dir
            )
            tabs = dialog.findChild(_QT.QTabWidget)
            tabs.setCurrentWidget(dialog.findChild(_QT.QWidget, "analysisTab"))
            analysis_input = dialog.findChild(_QT.QLineEdit, "analysisInput")
            analysis_input.setText("{工場}")
            click(dialog, "analyze")
            _wait_for_save(dialog)
            rendered = dialog.findChild(_QT.QTextBrowser, "analysisResult").toPlainText()
            assert "Альтернативные чтения — こうば" in rendered and "工場 — こうじょう" in rendered
            analysis_input.setText("こうじょう,こうば{工場}")
            click(dialog, "analyze")
            _wait_for_save(dialog)
            result_view = dialog.findChild(_QT.QTextBrowser, "analysisResult")
            rendered = result_view.toPlainText()
            _, sections = rendered.split("工場 — こうじょう", 1)
            first_contour, second_contour = sections.split("工場 — こうば", 1)
            assert "じょ" in first_contour and "ば" in second_contour
            assert _contour_rows(result_view) == [("·●●··", "●··●●"), ("·●●·", "●··●")]
            analysis_input.setText("工場")
            click(dialog, "analyze")
            _wait_for_save(dialog)
            assert (
                "{написание}" in dialog.findChild(_QT.QTextBrowser, "analysisResult").toPlainText()
            )
            tabs.setCurrentWidget(dialog.findChild(_QT.QWidget, "userTab"))
            user_filter = dialog.findChild(_QT.QLineEdit, "userFilter")
            users = dialog.findChild(_QT.QListWidget, "userEntries")
            user_filter.setText(term)
            assert users.currentItem() is None
            _QT.QTimer.singleShot(20, lambda: edit(create=True))
            click(dialog, "addEntry")
            _wait_for_save(dialog)
            first = next(item for item in service.user_entries() if item.term == term)
            assert first.positions == ("LLLLLH", "LLLLL")
            assert service.lookup(first.term, first.reading).matches[0].source_id == "user"
            assert service.user_entries() == (*existing, other, first)
            assert users.currentItem().text().startswith(term)
            assert users.count() == len(existing) + 2
            user_filter.setText("デンゲン")
            assert any(
                users.item(row).text().startswith(other_term) and not users.item(row).isHidden()
                for row in range(users.count())
            )
            user_filter.setText("オジョウ")
            assert any(
                users.item(row).text().startswith(term) and not users.item(row).isHidden()
                for row in range(users.count())
            )
            user_filter.setText(term)
            users.setCurrentRow(
                next(
                    row
                    for row in range(users.count())
                    if users.item(row).text().startswith(f"{term} — ")
                )
            )
            _QT.QTimer.singleShot(20, lambda: edit(create=False))
            click(dialog, "editEntry")
            _wait_for_save(dialog)
            edited = next(item for item in service.user_entries() if item.term == term)
            assert edited.positions == ("HLLLLL", "LLLLL")
            _QT.QTimer.singleShot(20, confirm)
            click(dialog, "removeEntry")
            _wait_for_save(dialog)
            assert service.user_entries() == (*existing, other)
            assert service.lookup(term, "おじょうさん").matches == baseline.matches
        except Exception:
            failures.append(traceback.format_exc())
        finally:
            dialog.accept()

    _QT.QTimer.singleShot(20, exercise)
    action()
    service.remove_user_entry(other)
    assert not failures, "\n".join(failures)
    assert service.user_entries() == existing
    return dict.fromkeys(
        (
            "native_config_action",
            "import_confirmation",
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
    addon = Path(_AQ.mw.addonManager.addonsFolder("anki_toolkit_config"))
    assert dictionary_directory(addon) == data_dir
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
            "SELECT notes.guid, count(cards.id) FROM notes "
            "LEFT JOIN cards ON cards.nid = notes.id GROUP BY notes.guid"
        )
    )
    entries = read_notes(col, note_ids, config["note_types"])
    assert col.db.scalar("PRAGMA integrity_check") == "ok"
    original = _collection_state(col)
    media = _files(Path(col.media.dir()))
    dictionary = DictionaryService(data_dir)
    if phase == "configuration":
        outcome = _configuration(dictionary, data_dir)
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

    requests = inputs + edge_inputs
    resource_samples = [_resources()]
    started = perf_counter()
    values = [analyze_request(value, dictionary) for value in requests]
    resource_samples.append(_resources())
    loops = config["analysis_rounds"]
    assert loops >= 3
    for _ in range(loops - 1):
        for value, expected in zip(requests, values, strict=True):
            assert analyze_request(value, dictionary) == expected
        resource_samples.append(_resources())
    elapsed = perf_counter() - started
    assert resource_samples[-1]["open_fds"] == resource_samples[0]["open_fds"]
    assert resource_samples[-1]["rss_kib"] - resource_samples[1]["rss_kib"] < 32 * 1024, (
        resource_samples
    )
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
