"""Частоты коротких единиц NINJAL и точных последовательностей в Tatoeba."""

import bz2
import json
import math
import zlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from typing import IO, Literal
from zipfile import BadZipFile, ZipFile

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
        None,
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
DOWNLOADS = {
    "bccwj-suw": (
        "https://repository.ninjal.ac.jp/record/3234/files/BCCWJ_frequencylist_suw_ver1_0.zip",
        "BCCWJ_frequencylist_suw_ver1_0.tsv",
        "1.0",
    ),
    "cejc-suw": (
        "https://www2.ninjal.ac.jp/conversation/cejc/data/CEJC短単位語彙表_語彙素のみ_語形別_ver202209.zip",
        "2_cejc_frequencylist_suw_token.tsv",
        "2022.09",
    ),
    "tatoeba-jpn": (
        "https://downloads.tatoeba.org/exports/per_language/jpn/jpn_sentences.tsv.bz2",
        "jpn_sentences.tsv",
        None,
    ),
}


def unpack(source_id: str, compressed: IO[bytes], output: IO[bytes], operation: Operation) -> None:
    compressed.seek(0)
    with ExitStack() as stack:
        try:
            if source_id == "tatoeba-jpn":
                stream = stack.enter_context(bz2.BZ2File(compressed))
            else:
                archive = stack.enter_context(ZipFile(compressed))
                names = [
                    n for n in archive.namelist() if n.rsplit("/", 1)[-1] == DOWNLOADS[source_id][1]
                ]
                if len(names) != 1:
                    raise _invalid()
                stream = stack.enter_context(archive.open(names[0]))
        except (BadZipFile, EOFError, OSError, RuntimeError, zlib.error) as error:
            raise _invalid() from error
        while True:
            try:
                chunk = stream.read(256 * 1024)
            except (BadZipFile, EOFError, OSError, RuntimeError, zlib.error) as error:
                raise _invalid() from error
            if not chunk:
                break
            operation.check()
            try:
                if output.tell() + len(chunk) > 64 * 1024**2:
                    raise _invalid()
                output.write(chunk)
            except OSError as error:
                raise _unwritable() from error
        try:
            output.seek(0)
        except OSError as error:
            raise _unwritable() from error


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


_CORRUPT_FREQUENCY = "Повреждены данные частотного индекса."


def _invalid() -> DictionaryError:
    return DictionaryError(ErrorKind.INVALID_ARCHIVE, "Неизвестная редакция или неверный TSV.")


def _unwritable() -> DictionaryError:
    return DictionaryError(ErrorKind.STORAGE_UNAVAILABLE, "Не удалось сохранить частотный TSV.")


def _optional_int(value: str) -> int | None:
    if not value:
        return None
    try:
        number = int(value)
    except ValueError as error:
        raise _invalid() from error
    if number < 0:
        raise _invalid()
    return number


def _optional_float(value: str) -> float | None:
    if not value:
        return None
    try:
        number = float(value)
    except ValueError as error:
        raise _invalid() from error
    if not math.isfinite(number) or number < 0:
        raise _invalid()
    return number


def _lines(stream: IO[bytes]) -> Iterator[list[str]]:
    stream.seek(0)
    first = True
    while line := stream.readline(16385):
        if len(line) > 16384:
            raise _invalid()
        if first:
            line = line.removeprefix(b"\xef\xbb\xbf")
            if not line.strip():
                continue
            first = False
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
    header = next(rows, None)
    if header is None:
        raise _invalid()
    groups = ["total", *(name.removesuffix("_rank") for name in header[8::3])]
    totals = [0] * len(groups)
    for row in rows:
        try:
            values = []
            for i, count_text in enumerate(row[6::3]):
                offset = 6 + 3 * i
                count = _optional_int(count_text)
                totals[i] += count or 0
                rank_text = row[offset - 1] if i else row[0]
                values.append((count, _optional_float(row[offset + 1]), _optional_int(rank_text)))
            lemma = row[2]
        except IndexError as error:
            raise _invalid() from error
        if len(values) != len(groups):
            raise _invalid()
        if lemma:
            yield FrequencyRecord(
                json.dumps([row[1:6], values], ensure_ascii=False), (term_key(lemma),)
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


def parse_summary(data: str) -> tuple[tuple[str, int], ...]:
    try:
        groups = json.loads(data)
        if not isinstance(groups, list) or any(
            not isinstance(group, list)
            or len(group) != 2
            or not isinstance(group[0], str)
            or type(group[1]) is not int
            or group[1] < 0
            for group in groups
        ):
            raise ValueError("Некорректная сводка частот.")
        return tuple((group[0], group[1]) for group in groups)
    except (ValueError, TypeError, RecursionError) as error:
        raise DictionaryError(ErrorKind.METADATA_MISMATCH, _CORRUPT_FREQUENCY) from error


def _stored_observation(group: str, total: int, value: object) -> Observation:
    if value is None:
        return Observation(group, None, total, None, None)
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("Некорректное наблюдение леммы.")
    count, pmw, rank = value
    if count is not None and (type(count) is not int or count < 0):
        raise ValueError("Некорректное количество.")
    if rank is not None and (type(rank) is not int or rank < 0):
        raise ValueError("Некорректный ранг.")
    if pmw is not None and (type(pmw) not in (int, float) or not math.isfinite(pmw) or pmw < 0):
        raise ValueError("Некорректный PMW.")
    return Observation(group, count, total, pmw if total else None, rank)


def _stored_entry(document: str, groups: tuple[tuple[str, int], ...]) -> FrequencyEntry:
    try:
        metadata, values = json.loads(document)
        if (
            not isinstance(metadata, list)
            or len(metadata) != 5
            or not all(isinstance(item, str) for item in metadata)
        ):
            raise ValueError("Некорректные поля леммы.")
        if not isinstance(values, list) or len(values) != len(groups):
            raise ValueError("Некорректные наблюдения леммы.")
        observations = tuple(
            _stored_observation(group, total, value)
            for (group, total), value in zip(groups, values, strict=True)
        )
        reading, term, pos, sublemma, word_type = metadata
        return FrequencyEntry(
            term,
            reading or None,
            pos or None,
            sublemma or None,
            word_type or None,
            observations,
        )
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, RecursionError) as error:
        raise DictionaryError(ErrorKind.METADATA_MISMATCH, _CORRUPT_FREQUENCY) from error


def lemmas(
    documents: Iterator[str], groups: tuple[tuple[str, int], ...]
) -> Iterator[FrequencyEntry]:
    for document in documents:
        yield _stored_entry(document, groups)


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
