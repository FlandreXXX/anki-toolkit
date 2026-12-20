"""Частоты коротких единиц NINJAL и точных последовательностей в Tatoeba."""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import IO, Literal

from anki_toolkit.core.text import term_key

from .archive import archive_hash
from .model import (
    ArchiveIndex,
    ArchiveReport,
    DictionaryError,
    ErrorKind,
    Operation,
    Progress,
    Source,
    Statistics,
    usable_text,
)


@dataclass(frozen=True, slots=True)
class Corpus:
    source: Source
    period: str | None
    unit: Literal["UniDic-SUW", "substring"]
    coverage: str
    minimum_observed_count: int | None = None


_BCCWJ = Corpus(
    Source(
        "bccwj-suw",
        "BCCWJ1 SUW",
        "https://doi.org/10.15084/00003218",
        "Research and education",
        "local",
        format="ninjal",
        attribution="NINJAL",
        capabilities=("frequency",),
    ),
    "1976–2005",
    "UniDic-SUW",
    "published_lemmas_overlapping_samples",
    1,
)
_CEJC = Corpus(
    Source(
        "cejc-suw",
        "CEJC SUW",
        "https://www2.ninjal.ac.jp/conversation/cejc/cejc-wc.html",
        None,
        "local",
        format="ninjal",
        attribution="NINJAL",
        capabilities=("frequency",),
    ),
    "2016–2020",
    "UniDic-SUW",
    "published_lemmas_overlapping_speaker_and_conversation_groups",
    1,
)
_TATOEBA = Corpus(
    Source(
        "tatoeba-jpn",
        "Tatoeba 日本語",
        "https://tatoeba.org/en/downloads",
        "CC BY 2.0 FR",
        "local",
        format="tatoeba",
        attribution="Tatoeba contributors",
        capabilities=("frequency",),
    ),
    None,
    "substring",
    "local_jpn_sentences_overlapping_substrings_min_2",
)
CORPORA = {c.source.id: c for c in (_BCCWJ, _CEJC, _TATOEBA)}
# Только полные таблицы этих редакций имеют проверенные разметку и базу PMW.
_LISTS = {
    "abdc1e9b1a4618cd4662f4d1469e62cab082167afb526267da4c7919d8d69801": (_BCCWJ, "1.0"),
    "523f71c2ee5065cf5852dab4a0d97fefe2379fd2c9f4271ca6ba922094429e3e": (_CEJC, "202209"),
}


@dataclass(frozen=True, slots=True)
class FrequencyRecord:
    document: str
    keys: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Observation:
    group: str
    count: int | None
    tokens: int | None
    pmw: float | None
    rank: int | None
    sentences: int | None = None
    matching_sentences: int | None = None


@dataclass(frozen=True, slots=True)
class FrequencyEntry:
    term: str
    reading: str | None
    pos: str | None
    sublemma: str | None
    word_type: str | None
    observations: tuple[Observation, ...]


type Status = Literal["match", "not_listed", "unsupported_unit", "unavailable"]


@dataclass(frozen=True, slots=True)
class FrequencyResult:
    corpus: Corpus
    status: Status
    revision: str | None = None
    sha256: str | None = None
    entries: tuple[FrequencyEntry, ...] = ()


def _invalid() -> DictionaryError:
    return DictionaryError(ErrorKind.INVALID_ARCHIVE, "Неизвестная редакция или неверный TSV.")


def _lines(stream: IO[bytes]) -> Iterator[list[str]]:
    stream.seek(0)
    while line := stream.readline(16385):
        if len(line) > 16384:
            raise _invalid()
        try:
            yield line.decode("utf8").rstrip("\r\n").split("\t")
        except UnicodeError as error:
            raise _invalid() from error


def _sentences(rows: Iterator[list[str]]) -> Iterator[FrequencyRecord]:
    previous = 0
    key_count = 0
    for row in rows:
        if len(row) != 3 or row[1] != "jpn" or not usable_text(row[2]):
            raise _invalid()
        number, _, sentence = row
        if not (
            number.isascii() and number.isdecimal() and len(number) <= 19 and int(number) > previous
        ):
            raise _invalid()
        previous = int(number)
        normalized = term_key(sentence)
        keys = {normalized[i : i + 2] for i in range(len(normalized) - 1)}
        key_count += len(keys)
        # Полный японский снимок занимает около 4,2 млн пар «биграмма — предложение».
        if key_count > 8_000_000:
            raise _invalid()
        yield FrequencyRecord(normalized, tuple(sorted(keys)))


def _lemmas(rows: Iterator[list[str]]) -> Iterator[FrequencyRecord]:
    header = next(rows)
    groups = ["total", *(name.removesuffix("_rank") for name in header[8::3])]
    totals = [0] * len(groups)
    for row in rows:
        values = []
        for i, count in enumerate(row[6::3]):
            offset = 6 + 3 * i
            rank = row[offset - 1] if i else row[0]
            totals[i] += int(count or 0)
            values.append((int(count), float(row[offset + 1]), int(rank)) if count else None)
        if row[2]:
            yield FrequencyRecord(
                json.dumps([row[1:6], values], ensure_ascii=False), (term_key(row[2]),)
            )
        else:
            yield FrequencyRecord("", ())
    yield FrequencyRecord(
        json.dumps(list(zip(groups, totals, strict=True)), ensure_ascii=False), ("",)
    )


class FrequencyArchive:
    def __init__(
        self,
        stream: IO[bytes],
        operation: Operation,
        sentences: bool,
        *,
        confirmed_tatoeba: bool = False,
    ) -> None:
        self.stream = stream
        self.operation = operation
        self.digest, self.size = archive_hash(stream, operation)
        corpus: Corpus | None
        if sentences:
            corpus, revision = (_TATOEBA if confirmed_tatoeba else None), self.digest
        elif self.digest in _LISTS:
            corpus, revision = _LISTS[self.digest]
        else:
            raise _invalid()
        self.sentences = sentences
        self.source: Source | None = corpus.source if corpus is not None else None
        if self.source is None:
            self.index = ArchiveIndex(
                "TSV японских предложений",
                revision,
                "tatoeba",
                None,
                None,
                "Совместим по структуре с японской выгрузкой Tatoeba; "
                "происхождение не подтверждено.",
                None,
                None,
                False,
                None,
                None,
            )
        else:
            self.index = ArchiveIndex(
                self.source.title,
                revision,
                self.source.format,
                self.source.attribution,
                self.source.origin,
                None,
                self.source.attribution,
                self.source.license,
                False,
                None,
                None,
            )

    def _progress(self, phase: Literal["validate", "verify"] | None, count: int) -> None:
        if phase is None:
            self.operation.check()
        else:
            self.operation.report(Progress(phase, count, unit="records"))

    def scan(
        self,
        consume: Callable[[FrequencyRecord], None] | None = None,
        *,
        row_limit: int | None = None,
        phase: Literal["validate", "verify"] | None = "validate",
    ) -> ArchiveReport:
        rows = _lines(self.stream)
        records = _lemmas(rows) if not self.sentences else _sentences(rows)
        count = skipped = 0
        for record in records:
            if count % 512 == 0:
                self._progress(phase, count)
            if not record.document:
                skipped += 1
                continue
            if record.keys != ("",):
                count += 1
            if row_limit is not None and count > row_limit:
                raise _invalid()
            if consume:
                consume(record)
        if not count:
            raise _invalid()
        stats = Statistics(count + skipped, count, 0, {"no_lemma": skipped} if skipped else {}, 0)
        return ArchiveReport(self.index, self.digest, self.size, self.size, 1, stats, ())


def lemmas(documents: Iterator[str], summary: Iterator[str]) -> Iterator[FrequencyEntry]:
    data = next(summary, None)
    if data is None:
        raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Требуется перестроить поисковый индекс.")
    groups = json.loads(data)
    for document in documents:
        (reading, term, pos, sublemma, word_type), values = json.loads(document)
        observations = tuple(
            Observation(
                group,
                value[0] if value else None,
                total,
                value[1] if value and total else None,
                value[2] if value else None,
            )
            for (group, total), value in zip(groups, values, strict=True)
        )
        yield FrequencyEntry(
            term, reading or None, pos or None, sublemma or None, word_type or None, observations
        )


def expression(term: str, documents: Iterator[str], size: int) -> FrequencyEntry:
    count = matched = 0
    for sentence in documents:
        start = sentence.find(term)
        if start >= 0:
            matched += 1
        while start >= 0:
            count += 1
            start = sentence.find(term, start + 1)
    return FrequencyEntry(
        term,
        None,
        None,
        None,
        None,
        (Observation("total", count, None, None, None, size, matched),),
    )
