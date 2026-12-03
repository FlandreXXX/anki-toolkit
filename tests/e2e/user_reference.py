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

    service = DictionaryService(data)
    for record in load(path):
        service.save_user_entry(record["term"], record["reading"], tuple(record["positions"]))
    service.verify("user")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
