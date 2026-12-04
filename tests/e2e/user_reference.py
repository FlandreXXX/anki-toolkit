"""Подготовить подтверждённые пользовательские контуры для изолированного прогона."""

import json
import sys
from pathlib import Path
from typing import TypedDict


class Reference(TypedDict):
    term: str
    reading: str
    positions: list[int | str]
    source: str


def load(path: Path) -> list[Reference]:
    records: list[Reference] = json.loads(path.read_text(encoding="utf-8"))
    assert records and all(record["source"].strip() for record in records)
    return records


def main(path: Path, data: Path) -> None:
    from anki_toolkit.dictionaries import DictionaryService
    from anki_toolkit.dictionaries.user import SOURCE, UserEntry

    service = DictionaryService(data)
    service.save_user_entries(
        UserEntry(record["term"], record["reading"], tuple(record["positions"]))
        for record in load(path)
    )
    service.verify(SOURCE.id)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
