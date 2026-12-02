"""Испытательная точка входа для процесса Anki Desktop в контейнере."""

import json
import os
import sqlite3
import sys
import traceback
from collections import Counter
from dataclasses import asdict
from hashlib import file_digest, sha256
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from zipfile import ZipFile

from anki_toolkit import __version__
from anki_toolkit.cli.pitch import json_document
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.pitch_accent import analyze

from .deck_reference import build_reference, read_notes

_AQ = import_module("aqt")
_QT = import_module("aqt.qt")
_COLLECTION = import_module("anki.collection")


def _digest(value: object) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _files(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for file in sorted(path.rglob("*")):
        if file.is_file():
            with file.open("rb") as stream:
                result[str(file.relative_to(path))] = file_digest(stream, "sha256").hexdigest()
    return result


def _collection_state(col: Any) -> dict[str, str]:
    queries = {
        "notes": "SELECT * FROM notes ORDER BY id",
        "cards": "SELECT * FROM cards ORDER BY id",
        "review_log": "SELECT * FROM revlog ORDER BY id",
        "decks": "SELECT id, name, mtime_secs, usn, hex(common), hex(kind) FROM decks ORDER BY id",
        "note_types": """
            SELECT id, name, mtime_secs, usn, hex(config) FROM notetypes ORDER BY id
        """,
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


def _compare_exports(crowdanki: dict[str, Any], imported: dict[str, Any]) -> dict[str, Any]:
    def by_guid(document: dict[str, Any]) -> dict[str, Any]:
        return {entry["guid"]: entry for entry in document["resolved"] + document["excluded"]}

    crowd, native = by_guid(crowdanki), by_guid(imported)
    shared = native.keys() & crowd.keys()
    exact = {guid for guid in shared if native[guid]["field_hashes"] == crowd[guid]["field_hashes"]}
    crowd_fields = Counter(tuple(sorted(value["field_hashes"].items())) for value in crowd.values())
    native_fields = Counter(
        tuple(sorted(value["field_hashes"].items())) for value in native.values()
    )
    compared_fields: Counter[str] = Counter()
    equal_fields: Counter[str] = Counter()
    for guid in shared:
        old, new = crowd[guid]["field_hashes"], native[guid]["field_hashes"]
        common = old.keys() & new.keys()
        compared_fields.update(common)
        equal_fields.update(field for field in common if old[field] == new[field])
    return {
        "crowdanki_notes": len(crowd),
        "imported_notes": len(native),
        "same_guid": len(shared),
        "same_guid_same_fields": len(exact),
        "same_guid_different_fields": len(shared - exact),
        "only_in_crowdanki_guid": len(crowd.keys() - native.keys()),
        "only_in_apkg_guid": len(native.keys() - crowd.keys()),
        "same_fields_ignoring_guid": sum((crowd_fields & native_fields).values()),
        "same_guid_same_pair": sum(
            native[guid].get("input") is not None
            and native[guid].get("input") == crowd[guid].get("input")
            for guid in shared
        ),
        "same_guid_different_pair_or_exclusion": sum(
            native[guid].get("input") != crowd[guid].get("input") for guid in shared
        ),
        "compared_fields": dict(compared_fields),
        "equal_fields": {field: equal_fields[field] for field in compared_fields},
    }


def _check_priorities(value: str, data_dir: Path) -> dict[str, Any]:
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        dictionary = DictionaryService(copytree(data_dir, root / "dictionary"))
        original_order = dictionary.priority()
        original = analyze(value, dictionary)
        assert original.parsed is not None and original.selected is not None
        count = len(original.morae)
        selected = original.variants[original.selected].match
        position = count if selected.pitch["position"] == 0 else 0
        source_id = "acceptance"
        fixture = root / "fixture.zip"
        with ZipFile(fixture, "w") as archive:
            archive.writestr(
                "index.json", json.dumps({"title": "Проверка", "format": 3, "revision": "fixture"})
            )
            archive.writestr(
                "term_meta_bank_1.json",
                json.dumps(
                    [
                        [
                            original.parsed.term,
                            "pitch",
                            {
                                "reading": original.parsed.reading,
                                "pitches": [{"position": count + 1}, {"position": position}],
                            },
                        ]
                    ]
                ),
            )
        dictionary.import_archive(fixture, source_id=source_id)
        lower = analyze(value, dictionary)
        assert lower.selected is not None and lower.variants[lower.selected].match == selected
        dictionary.priority((source_id, *original_order))
        higher = analyze(value, dictionary)
        assert higher.selection_reason == "first_valid_after_rejections" and higher.selected == 1
        assert higher.variants[0].diagnostic is not None
        assert higher.variants[1].match.source_id == source_id
        assert higher.variants[1].match.pitch["position"] == position
        dictionary.remove(source_id)
        dictionary.priority(original_order)
        assert analyze(value, dictionary) == original
        return {
            "original": json_document(original),
            "higher_priority_fixture": json_document(higher),
        }


def _run(config: dict[str, Any], phase: str) -> dict[str, Any]:
    col = _AQ.mw.col
    data_dir = Path(config["data_dir"])
    toolkit = import_module("anki_toolkit")
    assert __version__ == version("anki-toolkit") == config["version"]
    module_file = toolkit.__file__
    assert module_file is not None
    assert Path(module_file).is_relative_to(Path(config["site_packages"]))
    crowdanki = json.loads(Path(config["reference"]).read_text(encoding="utf-8"))
    field_config = json.loads(Path(config["field_map"]).read_text(encoding="utf-8"))
    if phase == "import":
        assert not col.find_notes(""), "Профиль для импорта должен быть пустым."
        col.import_anki_package(
            _COLLECTION.ImportAnkiPackageRequest(
                package_path=config["package"],
                options=_COLLECTION.ImportAnkiPackageOptions(
                    with_scheduling=True, with_deck_configs=True
                ),
            )
        )

    note_ids = col.find_notes(config["deck_query"])
    card_ids = col.find_cards(config["deck_query"])
    assert len(note_ids) == len(col.find_notes(""))
    assert len(card_ids) == len(col.find_cards(""))
    notes = {note.guid: note for note in (col.get_note(note_id) for note_id in note_ids)}
    assert len(notes) == len(note_ids), "Не все импортированные GUID уникальны."
    models: dict[str, dict[str, Any]] = {}
    source_notes = []
    for guid, note in notes.items():
        notetype = note.note_type()
        model_id = str(notetype["id"])
        models[model_id] = notetype | {"crowdanki_uuid": model_id}
        source_notes.append({"guid": guid, "note_model_uuid": model_id, "fields": note.fields})
    actual = read_notes(
        {"notes": source_notes, "note_models": list(models.values()), "children": []}, field_config
    )
    reference = build_reference(
        actual,
        field_config,
        Path(config["jmdict"]),
        Path(col.media.dir()),
        ocr=config.get("ocr", False),
    )
    assert reference["jmdict_sha256"] == crowdanki["jmdict_sha256"]
    comparison = _compare_exports(crowdanki, reference)
    assert comparison["same_fields_ignoring_guid"] or comparison["same_guid"], (
        "Не установлено соответствие между экспортами."
    )
    if phase == "import":
        (Path(config["reports"]) / "desktop-reference.json").write_text(
            json.dumps(
                reference
                | {
                    "comparison": comparison,
                    "note_types": [
                        {
                            "id": model["id"],
                            "name": model["name"],
                            "fields": [field["name"] for field in model["flds"]],
                            "templates": [item["name"] for item in model["tmpls"]],
                            "css_sha256": sha256(model["css"].encode()).hexdigest(),
                        }
                        for model in models.values()
                    ],
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    entries = [(item["guid"], item["input"]) for item in reference["resolved"]]
    assert col.db.scalar("PRAGMA integrity_check") == "ok"
    original = _collection_state(col)
    media = _files(Path(col.media.dir()))
    dictionary = DictionaryService(data_dir)
    storage_before = _files(data_dir)
    if phase == "prepare":
        configured = field_config["fields"]["accent"]
        assert config["prepare_count"] > 0
        tested = []
        found = [
            record
            for record in reference["resolved"]
            if analyze(record["input"], dictionary).status == "found"
        ]
        for item in [record for record in found if notes[record["guid"]][configured]][
            : config["prepare_count"]
        ]:
            note = notes[item["guid"]]
            old_fields = dict(note.items())
            note[configured] = item["input"]
            col.update_note(note)
            actual = col.get_note(note.id)
            assert dict(actual.items()) == old_fields | {configured: item["input"]}
            assert analyze(actual[configured], dictionary) == analyze(item["input"], dictionary)
            tested.append({"guid": note.guid, "field": configured, "input": item["input"]})
        assert len(tested) == config["prepare_count"]
        after = _collection_state(col)
        assert after["notes"] != original["notes"]
        assert after | {"notes": original["notes"]} == original
        assert _files(data_dir) == storage_before and _files(Path(col.media.dir())) == media
        return {
            "prepared": tested,
            "before": original,
            "after": after,
            "separate_priority_fixture": _check_priorities(tested[0]["input"], data_dir),
        }

    assert entries
    edge_inputs: list[str] = config.get("edge_inputs", [])
    resource_samples = [_resources()]
    started = perf_counter()
    values = [analyze(value, dictionary) for _, value in entries]
    edge = [analyze(value, dictionary) for value in edge_inputs]
    loops = config["analysis_rounds"]
    assert loops >= 2
    for _ in range(loops - 1):
        assert [analyze(value, dictionary) for _, value in entries] == values
        assert [analyze(value, dictionary) for value in edge_inputs] == edge
        resource_samples.append(_resources())
    elapsed = perf_counter() - started

    assert _collection_state(col) == original, "Анализ изменил таблицы коллекции."
    assert _files(Path(col.media.dir())) == media, "Анализ изменил медиа."
    assert _files(data_dir) == storage_before, "Анализ изменил файлы словаря."
    assert col.db.scalar("PRAGMA integrity_check") == "ok"
    installations = [asdict(item) for item in dictionary.list()]
    return {
        "anki": import_module("anki.buildinfo").version,
        "executable": sys.executable,
        "python": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "pid": os.getpid(),
        "product": __version__,
        "module": module_file,
        "wheel_sha256": config["wheel_sha256"],
        "notes": len(note_ids),
        "cards": len(card_ids),
        "media_files": len(media),
        "export_comparison": comparison,
        "exclusions": reference["excluded_counts"],
        "unpaired": len(reference["excluded"]),
        "analyzed": len(values),
        "statuses": dict(Counter(result.status for result in values)),
        "multiple_variants": sum(len(result.variants) > 1 for result in values),
        "invalid_variants": sum(
            variant.contour is None for result in values for variant in result.variants
        ),
        "startup_state": original,
        "media_hash": _digest(media),
        "storage_hashes": storage_before,
        "installations": installations,
        "stress": {
            "rounds": loops,
            "calls": loops * (len(entries) + len(edge)),
            "seconds": elapsed,
            "resources": resource_samples,
        },
        "edge": [json_document(result) for result in edge],
        "results": [
            {"guid": guid, "analysis": json_document(result)}
            for (guid, _), result in zip(entries, values, strict=True)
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
