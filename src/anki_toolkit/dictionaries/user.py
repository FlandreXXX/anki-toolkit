"""Проверка и сохранение редактируемых записей в общем словарном хранилище."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import IO

from anki_toolkit.core.text import reading_key, term_key
from anki_toolkit.modules.pitch_accent.reading import parse_input, segment_morae
from anki_toolkit.modules.pitch_accent.tones import interpret

from .archive import Record, archive_hash, read_json
from .model import (
    ArchiveIndex,
    ArchiveReport,
    DictionaryError,
    ErrorKind,
    Operation,
    Pitch,
    Source,
    Statistics,
)

SOURCE = Source(
    "user",
    "Пользовательский словарь",
    None,
    None,
    "local",
    format="user",
    capabilities=("pitch", "readings"),
)


@dataclass(frozen=True, slots=True)
class UserEntry:
    term: str
    reading: str
    positions: tuple[int | str, ...]

    @property
    def key(self) -> tuple[str, str]:
        return term_key(self.term), reading_key(self.reading)


def validated(term: str, reading: str, positions: tuple[int | str, ...]) -> UserEntry:
    return _validate(term, reading, positions, stored=False)


def _validate(
    term: str, reading: str, positions: tuple[int | str, ...], *, stored: bool
) -> UserEntry:
    if not (isinstance(term, str) and isinstance(reading, str) and isinstance(positions, tuple)):
        raise ValueError("Запись имеет неверный формат.")
    pair = parse_input(f"{reading}{{{term}}}")
    moras = segment_morae(pair.display_reading)
    if not positions:
        raise ValueError("Укажите хотя бы один тональный вариант.")
    for position in positions:
        try:
            interpret(position, len(moras))
        except ValueError:
            if not stored:
                raise
            # В записанном контуре прежняя сегментация могла разделять смешанный ёон.
            former_count = len(moras) + sum(
                len(mora.text) == 2 and (mora.text[0] < "ァ") != (mora.text[1] < "ァ")
                for mora in moras
            )
            interpret(position, former_count)
    return UserEntry(pair.term, pair.reading, positions)


class UserArchive:
    def __init__(self, stream: IO[bytes], operation: Operation) -> None:
        self.operation = operation
        self.digest, self.size = archive_hash(stream, operation)
        self.index = ArchiveIndex(
            SOURCE.title, self.digest, "user", None, None, None, None, None, False, None, None
        )
        stream.seek(0)
        document = read_json(stream.read(), "пользовательский словарь")
        try:
            if not isinstance(document, list):
                raise ValueError("Ожидался список записей.")
            if any(
                not isinstance(item, dict)
                or not isinstance(item.get("term"), str)
                or not isinstance(item.get("reading"), str)
                or not isinstance(item.get("positions"), list)
                for item in document
            ):
                raise ValueError("Сохранённая запись имеет неверный формат.")
            self.entries = tuple(
                _validate(item["term"], item["reading"], tuple(item["positions"]), stored=True)
                for item in document
            )
            if len({item.key for item in self.entries}) != len(self.entries):
                raise ValueError("В словаре найдены одинаковые пары.")
        except ValueError as error:
            raise DictionaryError(ErrorKind.INVALID_ARCHIVE, str(error), SOURCE.id) from error

    def scan(
        self, consume: Callable[[Record], None] | None = None, *, row_limit: int | None = None
    ) -> ArchiveReport:
        variants = 0
        for index, entry in enumerate(self.entries, start=1):
            self.operation.check()
            variants += len(entry.positions)
            if row_limit is not None and index + variants > row_limit:
                raise DictionaryError(
                    ErrorKind.INVALID_ARCHIVE, "Превышено допустимое число строк индекса."
                )
            if consume is not None:
                consume((entry.term, entry.reading, [Pitch(position=p) for p in entry.positions]))
        count = len(self.entries)
        return ArchiveReport(
            self.index,
            self.digest,
            self.size,
            self.size,
            1,
            Statistics(count, count, variants, {}, 0),
            (),
        )
