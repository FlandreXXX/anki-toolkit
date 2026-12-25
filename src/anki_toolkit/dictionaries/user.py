"""Проверка и сохранение редактируемых записей в общем словарном хранилище."""

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import IO, Literal

from anki_toolkit.core.errors import Message
from anki_toolkit.core.text import normalize_pos, reading_key, term_key
from anki_toolkit.modules.pitch_accent.reading import parse_input, segment_morae
from anki_toolkit.modules.pitch_accent.tones import (
    ContourSemantics,
    interpret,
    interpret_stored,
    validate_positions,
)

from .archive import Record, archive_hash, read_json
from .model import (
    ArchiveIndex,
    ArchiveReport,
    DictionaryError,
    ErrorKind,
    Operation,
    Pitch,
    Progress,
    Source,
    Statistics,
    usable_text,
)

SOURCE = Source(
    "user",
    "Пользовательский словарь",
    None,
    None,
    "local",
    format="user",
    capabilities=("pitch", "readings", "frequency"),
)

LEGACY_SOURCE = replace(SOURCE, capabilities=("pitch", "readings"))


@dataclass(frozen=True, slots=True)
class UserEntry:
    term: str
    reading: str
    positions: tuple[int | str, ...]

    frequency: int | None = None
    unit: str = "word"
    pos: str | None = None
    sublemma: str | None = None

    @property
    def pair(self) -> tuple[str, str]:
        return term_key(self.term), reading_key(self.reading)

    @property
    def key(self) -> tuple[str, ...]:
        pos = normalize_pos(self.pos) or ""
        if self.unit == "word" and not pos and not self.sublemma:
            return self.pair
        return (*self.pair, self.unit, pos, self.sublemma or "")


def stored_key(entry: UserEntry) -> tuple[str, ...]:
    if entry.unit == "word" and not entry.pos and not entry.sublemma:
        return entry.pair
    return (*entry.pair, entry.unit, entry.pos or "", entry.sublemma or "")


_LEGACY_FIELDS = frozenset({"term", "reading", "positions"})
_VERSIONED_FIELDS = frozenset(UserEntry.__dataclass_fields__)


def validated(
    term: str,
    reading: str,
    positions: tuple[int | str, ...],
    frequency: int | None = None,
    unit: str = "word",
    pos: str | None = None,
    sublemma: str | None = None,
) -> UserEntry:
    return _validate(term, reading, positions, "current", frequency, unit, pos, sublemma)


def _validate(
    term: str,
    reading: str,
    positions: tuple[int | str, ...],
    semantics: ContourSemantics,
    frequency: int | None = None,
    unit: str = "word",
    pos: str | None = None,
    sublemma: str | None = None,
) -> UserEntry:
    if not (isinstance(term, str) and isinstance(reading, str) and isinstance(positions, tuple)):
        raise ValueError("Запись имеет неверный формат.")
    _validate_values(frequency, unit, reading, positions, pos, sublemma)
    _validate_presence(term, reading, frequency, positions, pos, sublemma)
    if reading or positions:
        term, reading = _normalized(term, reading, positions, semantics)
    return UserEntry(term.strip(), reading, positions, frequency, unit, pos, sublemma)


def _validate_values(
    frequency: int | None,
    unit: str,
    reading: str,
    positions: tuple[int | str, ...],
    pos: str | None,
    sublemma: str | None,
) -> None:
    if frequency is not None and (type(frequency) is not int or not 0 <= frequency <= 100):
        raise ValueError("Укажите целую частотность от 0 до 100.")
    if unit not in ("word", "expression") or (
        unit == "expression" and (reading or positions or pos is not None or sublemma is not None)
    ):
        raise ValueError("Для выражения укажите только написание и частотность.")
    if any(
        not isinstance(v, str) or not usable_text(v) or v != v.strip() or len(v) > 512
        for v in (pos, sublemma)
        if v is not None
    ):
        raise ValueError("Проверьте часть речи и подтип леммы.")


def _validate_presence(
    term: str,
    reading: str,
    frequency: int | None,
    positions: tuple[int | str, ...],
    pos: str | None,
    sublemma: str | None,
) -> None:
    if frequency is None and (not positions or pos or sublemma):
        raise ValueError("Укажите хотя бы один тональный вариант.")
    if frequency is not None and (not usable_text(term) or len(term) > 512 or len(reading) > 512):
        raise ValueError("Проверьте написание и чтение.")


def _normalized(
    term: str,
    reading: str,
    positions: tuple[int | str, ...],
    semantics: ContourSemantics,
) -> tuple[str, str]:
    pair = parse_input(f"{reading}{{{term}}}")
    moras = segment_morae(pair.display_reading)
    if positions:
        validate_positions(positions, moras, semantics)
    return pair.term, pair.reading


def check_accents(entries: tuple[UserEntry, ...]) -> None:
    pairs = [e.pair for e in entries if e.positions]
    if len(set(pairs)) != len(pairs):
        raise ValueError("Акцент для этой пары уже задан.")


def legacy_entry(entry: UserEntry) -> bool:
    return (
        entry.frequency is None
        and entry.unit == "word"
        and entry.pos is None
        and entry.sublemma is None
    )


def archive_document(entries: tuple[UserEntry, ...]) -> object:
    if all(legacy_entry(item) for item in entries):
        return [
            {"term": item.term, "reading": item.reading, "positions": list(item.positions)}
            for item in entries
        ]
    return {"version": 2, "entries": [asdict(item) for item in entries]}


class UserArchive:
    def __init__(
        self, stream: IO[bytes], operation: Operation, semantics: ContourSemantics
    ) -> None:
        self.operation = operation
        self.semantics: ContourSemantics = semantics
        self.digest, self.size = archive_hash(stream, operation)
        self.index = ArchiveIndex(
            SOURCE.title, self.digest, "user", None, None, None, None, None, False, None, None
        )
        stream.seek(0)
        document = read_json(stream.read(), "пользовательский словарь")
        try:
            versioned = isinstance(document, dict)
            if isinstance(document, dict):
                if (
                    set(document) != {"version", "entries"}
                    or type(document["version"]) is not int
                    or document["version"] != 2
                    or not isinstance(document["entries"], list)
                ):
                    raise ValueError("Сохранённая запись имеет неверный формат.")
                document = document["entries"]
            if not isinstance(document, list):
                raise ValueError("Ожидался список записей.")
            allowed = _VERSIONED_FIELDS if versioned else _LEGACY_FIELDS
            if any(
                not isinstance(item, dict)
                or not set(item) >= _LEGACY_FIELDS
                or not set(item) <= allowed
                or not isinstance(item.get("term"), str)
                or not isinstance(item.get("reading"), str)
                or not isinstance(item.get("positions"), list)
                for item in document
            ):
                raise ValueError("Сохранённая запись имеет неверный формат.")
            self.entries = tuple(
                _validate(
                    item["term"],
                    item["reading"],
                    tuple(item["positions"]),
                    semantics,
                    item.get("frequency"),
                    item.get("unit", "word"),
                    item.get("pos"),
                    item.get("sublemma"),
                )
                for item in document
            )
            check_accents(self.entries)
            if len({stored_key(item) for item in self.entries}) != len(self.entries):
                raise ValueError("В словаре найдены одинаковые пары.")
        except ValueError as error:
            raise DictionaryError(ErrorKind.INVALID_ARCHIVE, str(error), SOURCE.id) from error

    def editable_entries(self) -> tuple[UserEntry, ...]:
        if self.semantics == "current":
            return self.entries
        return tuple(self._editable(item) for item in self.entries)

    def _editable(self, item: UserEntry) -> UserEntry:
        if not item.positions:
            return item
        morae = segment_morae(parse_input(f"{item.reading}{{{item.term}}}").display_reading)
        positions = []
        for position in item.positions:
            try:
                contour = interpret_stored(position, morae, self.semantics)
            except ValueError as error:
                # Написание и чтение нужны пользователю для поиска записи, а причина
                # остаётся переводимой: оба уровня хранятся как Message.
                raise DictionaryError(
                    ErrorKind.CONFLICT,
                    Message(
                        "{term} — {reading}. {reason}",
                        {
                            "term": item.term,
                            "reading": item.reading,
                            "reason": Message(str(error), {}),
                        },
                    ),
                    SOURCE.id,
                ) from error
            explicit = "".join(contour.tones) + (contour.following_tone or "")
            try:
                same = interpret(position, len(morae)) == contour
            except ValueError:
                same = False
            positions.append(position if same else explicit)
        return UserEntry(
            item.term,
            item.reading,
            tuple(positions),
            item.frequency,
            item.unit,
            item.pos,
            item.sublemma,
        )

    def scan(
        self,
        consume: Callable[[Record], None] | None = None,
        *,
        row_limit: int | None = None,
        phase: Literal["validate", "verify"] | None = "validate",
    ) -> ArchiveReport:
        total = len(self.entries)
        if phase is not None:
            self.operation.report(Progress(phase, 0, total, unit="records"))
        variants = 0
        for index, entry in enumerate(self.entries, start=1):
            self.operation.check()
            variants += len(entry.positions)
            if row_limit is not None and index + variants > row_limit:
                raise DictionaryError(
                    ErrorKind.INVALID_ARCHIVE, "Превышено допустимое число строк индекса."
                )
            if consume is not None and entry.positions:
                consume((entry.term, entry.reading, [Pitch(position=p) for p in entry.positions]))
        count = len(self.entries)
        if phase is not None:
            self.operation.report(Progress(phase, count, count, unit="records"))
        return ArchiveReport(
            self.index,
            self.digest,
            self.size,
            self.size,
            1,
            Statistics(count, count, variants, {}, 0),
            (),
        )
