"""Прочитать исходные поля коллекции и количество карточек до запуска Anki."""

import json
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from zipfile import ZipFile


def apkg_inputs(path: Path, fields: dict[str, str]) -> tuple[dict[str, str], dict[str, int]]:
    with ZipFile(path) as archive:
        if "collection.anki21b" in archive.namelist():
            contents = subprocess.run(
                ["zstd", "-qd"],
                input=archive.read("collection.anki21b"),
                capture_output=True,
                check=True,
            ).stdout
        else:
            collection = next(
                name
                for name in ("collection.anki21", "collection.anki2")
                if name in archive.namelist()
            )
            contents = archive.read(collection)
    with TemporaryDirectory() as work:
        database = Path(work) / "collection.sqlite3"
        database.write_bytes(contents)
        with closing(sqlite3.connect(database.as_uri() + "?immutable=1", uri=True)) as db:
            return _read_collection(db, fields)


def _read_collection(
    db: sqlite3.Connection, fields: dict[str, str]
) -> tuple[dict[str, str], dict[str, int]]:
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name = 'notetypes'").fetchone():
        # SQLite требует зарегистрировать правило даже для чтения таблиц с такими индексами.
        def unicase(left: str, right: str) -> int:
            left, right = left.casefold(), right.casefold()
            return (left > right) - (left < right)

        db.create_collation("unicase", unicase)
        names = dict(db.execute("SELECT id, name FROM notetypes"))
        ordinals = {
            ntid: ordinal
            for ntid, field, ordinal in db.execute("SELECT ntid, name, ord FROM fields")
            if fields.get(names.get(ntid, "")) == field
        }
    else:
        models = json.loads(db.execute("SELECT models FROM col").fetchone()[0])
        ordinals = {
            int(mid): field["ord"]
            for mid, model in models.items()
            for field in model["flds"]
            if fields.get(model["name"]) == field["name"]
        }
    notes = [
        (guid, values.split("\x1f")[ordinals[mid]])
        for guid, mid, values in db.execute("SELECT guid, mid, flds FROM notes")
    ]
    assert len(dict(notes)) == len(notes), "Повторный GUID в исходном APKG."
    counts = dict(
        db.execute(
            "SELECT n.guid, count(c.id) FROM notes n "
            "LEFT JOIN cards c ON n.id=c.nid GROUP BY n.guid"
        )
    )
    assert sum(counts.values()) == db.execute("SELECT count(*) FROM cards").fetchone()[0]
    return dict(notes), counts


def crowd_inputs(path: Path, fields: dict[str, str]) -> dict[str, str]:
    document = json.loads(path.read_bytes())
    ordinals = {
        model["crowdanki_uuid"]: ordinal
        for model in document["note_models"]
        for ordinal, field in enumerate(model["flds"])
        if fields.get(model["name"]) == field["name"]
    }

    def notes(deck: dict[str, Any]) -> Iterator[tuple[str, str]]:
        for note in deck["notes"]:
            yield note["guid"], note["fields"][ordinals[note["note_model_uuid"]]]
        for child in deck["children"]:
            yield from notes(child)

    pairs = list(notes(document))
    assert len(dict(pairs)) == len(pairs), "Повторный GUID в CrowdAnki."
    return dict(pairs)
