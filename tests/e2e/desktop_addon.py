"""Запуск живой проверки в чистом профиле Anki Desktop."""

import json
import os
import sqlite3
import sys
import traceback
from dataclasses import asdict
from hashlib import file_digest, sha256
from importlib import import_module
from importlib.metadata import distributions
from pathlib import Path
from time import perf_counter
from typing import Any

from anki_toolkit import __version__
from anki_toolkit.anki import dictionary_directory
from anki_toolkit.cli.pitch import json_document
from anki_toolkit.core.paths import resources_dir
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


def _run(config: dict[str, Any], phase: str) -> dict[str, Any]:
    col = _AQ.mw.col
    data_dir = Path(config["data_dir"])
    addon = Path(_AQ.mw.addonManager.addonsFolder("anki_toolkit_config"))
    assert dictionary_directory(addon) == data_dir
    reports = Path(config["reports"])
    toolkit = import_module("anki_toolkit")
    installed = [
        item.version
        for item in distributions(path=[config["site_packages"]])
        if (item.metadata.get("Name") or "").lower().replace("_", "-") == "anki-toolkit"
    ]
    assert __version__ == config["version"] and installed == [config["version"]]
    module_file = toolkit.__file__
    assert module_file is not None
    assert Path(module_file).is_relative_to(Path(config["site_packages"]))
    package = Path(config["package"])
    assert package.is_file(), f"Отсутствует APKG: {package}."
    if phase in {"import", "visual"}:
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

    assert col.db.scalar("PRAGMA integrity_check") == "ok"
    original = _collection_state(col)
    media = _files(Path(col.media.dir()))
    dictionary = DictionaryService(data_dir)
    if phase == "configuration":
        from .visual_native import configuration

        outcome = configuration(data_dir, Path(__file__).with_name("historical-storage.zip"))
        assert _collection_state(col) == original and _files(Path(col.media.dir())) == media
        bundle = resources_dir() / "configuration"
        return outcome | {
            "product": __version__,
            "wheel_sha256": config["wheel_sha256"],
            "bundle": {
                name: _sha(bundle / name) for name in ("configuration.css", "configuration.js")
            },
        }
    if phase == "visual":
        from .visual_native import capture

        outcome = capture(config, col, card_ids)
        assert _collection_state(col) == original and _files(Path(col.media.dir())) == media
        return outcome
    entries = read_notes(col, note_ids, config["note_types"])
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
