"""Подготовить подтверждённые пользовательские контуры для изолированного прогона."""

import json
import sys
from pathlib import Path
from typing import NotRequired, TypedDict, cast


class Reference(TypedDict):
    term: str
    reading: str
    positions: list[int | str]
    source: str
    frequency: NotRequired[int | None]
    unit: NotRequired[str]
    pos: NotRequired[str | None]
    sublemma: NotRequired[str | None]


def load(path: Path) -> list[Reference]:
    records = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(records, list) and records
    assert all(
        isinstance(record, dict)
        and isinstance(record.get("source"), str)
        and record["source"].strip()
        for record in records
    )
    return cast(
        "list[Reference]",
        [
            {
                **record,
                "term": record["term"],
                "reading": record.get("reading", ""),
                "positions": record.get("positions", []),
                "source": record["source"],
            }
            for record in records
        ],
    )


def main(path: Path, data: Path) -> None:
    from anki_toolkit.dictionaries import DictionaryService
    from anki_toolkit.dictionaries.user import SOURCE, validated

    service = DictionaryService(data)
    service.save_user_entries(
        validated(
            record["term"],
            record["reading"],
            tuple(record["positions"]),
            record.get("frequency"),
            record.get("unit", "word"),
            record.get("pos"),
            record.get("sublemma"),
        )
        for record in load(path)
    )
    service.verify(SOURCE.id)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
