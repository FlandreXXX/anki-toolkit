"""Прикладные операции со словарями, общие для CLI и будущих адаптеров."""

import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, closing, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from itertools import chain
from pathlib import Path
from tempfile import TemporaryFile
from typing import IO, Any, Literal, Protocol
from uuid import uuid4

from anki_toolkit.core.errors import Message
from anki_toolkit.core.text import term_key

from . import frequency, jmdict, storage, user
from .archive import (
    CHUNK,
    MAX_ARCHIVE,
    MAX_INDEX,
    MAX_INDEX_ROWS,
    Record,
    open_archive,
    parse_index,
    read_json,
    stage_file,
)
from .lexical import LexicalEntry, ReadingLookup, spelling_keys
from .model import (
    SOURCE_ID,
    ArchiveIndex,
    ArchiveReport,
    DictionaryError,
    ErrorKind,
    ImportResult,
    Installation,
    LookupResult,
    Operation,
    Progress,
    Source,
    SourceFormat,
    UpdateCheck,
    UpdateResult,
    usable_text,
)
from .network import PublicTransport, Transport, validate_url

_KANJIUM = Source(
    "kanjium",
    "Kanjium Pitch Accents",
    "https://github.com/mifunetoshiro/kanjium",
    "CC BY-SA 4.0 (дополнения Kanjium; исходные материалы EDRDG имеют свои условия)",
    "github_release",
    "https://api.github.com/repos/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/latest",
    "kanjium_pitch_accents.zip",
    attribution="Обозначения тонального акцента предоставлены Урошем Озватичем (Kanjium).",
)
_KANJIUM_INITIAL = (
    "1.0.0",
    "pitch1",
    "f89db29fd2cdec90fe6965d4ef1d92bfb59e201fc7b2f7b39f49a6cda2e99871",
)
_KANJIUM_DOWNLOAD_ROOT = (
    "https://github.com/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/download/"
)
_SHA = re.compile(r"[a-fA-F0-9]{64}")
_INDEX_FAILURES = {ErrorKind.INDEX_MISMATCH, ErrorKind.STORAGE_CORRUPT}
_DEFAULT_OPERATION = Operation()
_HAS_SOURCES_SQL = "SELECT 1 FROM main.sources LIMIT 1"
_REBUILD_REQUIRED = "Требуется перестроить поисковый индекс."
_CATALOG = {_KANJIUM.id: _KANJIUM, jmdict.CATALOG.id: jmdict.CATALOG}
_FREQUENCY_IDS = {*frequency.CORPORA}
_RESERVED_IDS = {*_CATALOG, user.SOURCE.id, *_FREQUENCY_IDS}
_TATOEBA_ID = "tatoeba-jpn"

type _Record = Record | LexicalEntry | frequency.FrequencyRecord


class _Archive(Protocol):
    index: ArchiveIndex
    digest: str
    size: int

    def scan(
        self,
        consume: Callable[[_Record], None] | None = None,
        *,
        row_limit: int | None = None,
        phase: Literal["validate", "verify"] | None = "validate",
    ) -> ArchiveReport: ...


def _header(stream: IO[bytes]) -> bytes:
    stream.seek(0)
    header = b""
    chunk = stream.read(CHUNK).removeprefix(b"\xef\xbb\xbf")
    while chunk and not (header := chunk.lstrip()):
        chunk = stream.read(CHUNK)
    stream.seek(0)
    return header


def _confirmed_origin(decision: bool | Callable[[], bool]) -> bool:
    if not callable(decision):
        return decision
    if not decision():
        raise DictionaryError(ErrorKind.CANCELLED, "Импорт словаря отменён.")
    return True


@contextmanager
def _open_source(
    stream: IO[bytes],
    operation: Operation,
    format: SourceFormat | None = None,
    *,
    user_contours: user.ContourSemantics | None = None,
    confirm_tatoeba: bool | Callable[[], bool] = False,
) -> Iterator[_Archive]:
    stream.seek(0)
    header = b""
    if format is None:
        header = _header(stream)
    if format == "user":
        yield user.UserArchive(stream, operation, user_contours or "unknown")
    elif format == "ninjal" or header.startswith(b"rank\t"):
        yield frequency.FrequencyArchive(stream, operation, False)
    elif format == "tatoeba" or re.match(rb"\d+\tjpn\t", header):
        yield frequency.FrequencyArchive(
            stream, operation, True, confirmed_tatoeba=_confirmed_origin(confirm_tatoeba)
        )
    elif format == "jmdict" or (format is None and header.startswith((b"<", b"\x1f\x8b"))):
        yield jmdict.JMdictArchive(stream, operation)
    else:
        with open_archive(stream, operation) as archive:
            yield archive


@dataclass(frozen=True, slots=True)
class _Release:
    download_url: str
    revision: str | None
    publication: str | None
    digest: str | None
    expected_download_url: str | None = None


def _id(source_id: str) -> str:
    if not SOURCE_ID.fullmatch(source_id):
        raise DictionaryError(ErrorKind.INVALID_INPUT, "Недопустимый ID словаря.", source_id)
    return source_id


def _mismatch(message: str) -> DictionaryError:
    return DictionaryError(ErrorKind.METADATA_MISMATCH, message)


def _channel(index: ArchiveIndex) -> None:
    if index.index_url is not None:
        validate_url(index.index_url)
    if index.download_url is not None:
        validate_url(index.download_url)


def _consistent(source: Source, index: ArchiveIndex) -> None:
    """Сверить сохранённый источник с исходными данными."""
    if source.title != index.title or source.format != index.format:
        raise _mismatch("Название или формат источника расходятся с исходными данными.")
    if source.format in ("ninjal", "tatoeba"):
        if all(source != corpus.source for corpus in frequency.CORPORA.values()):
            raise _mismatch("Метаданные корпуса расходятся с источником.")
        return
    if source.format == "jmdict":
        if source != _lexical_source(source.id):
            raise _mismatch("Метаданные источника расходятся с описанием JMdict.")
        return
    if source.format == "user":
        if source not in (user.SOURCE, user.LEGACY_SOURCE):
            raise _mismatch("Метаданные пользовательского словаря расходятся с источником.")
        return
    if source.channel == "github_release" or source.id == _KANJIUM.id:
        if source != _KANJIUM:
            raise _mismatch("Канал GitHub-релиза закреплён за источником каталога.")
        return
    _check_zip_source(source, index)


def _check_zip_source(source: Source, index: ArchiveIndex) -> None:
    if (source.origin, source.license, source.attribution) != (
        index.url,
        index.license,
        index.attribution,
    ):
        raise _mismatch("Происхождение, лицензия или атрибуция источника расходятся с ZIP.")
    if source.channel == "yomitan":
        if not index.updatable or index.index_url != source.index_url:
            raise _mismatch("Канал обновления источника расходится с ZIP.")
    elif source.channel == "local" and index.updatable:
        raise _mismatch("Локальный источник не может быть обновляемым.")


def _catalog(source: Source) -> None:
    """Проверить сохранённый источник перед сетевой операцией по его полям."""
    if source.channel == "github_release":
        if source != _KANJIUM:
            raise _mismatch("Канал GitHub-релиза закреплён за источником каталога.")
    elif source.channel == "yomitan" and source.index_url is None:
        raise _mismatch("У обновляемого источника отсутствует адрес индекса.")
    if (url := source.index_url) is not None:
        validate_url(url)


def _lexical_source(source_id: str) -> Source:
    if source_id == jmdict.CATALOG.id:
        return jmdict.CATALOG
    if source_id in {_KANJIUM.id, user.SOURCE.id}:
        raise DictionaryError(ErrorKind.CONFLICT, "ID источника зарезервирован.", source_id)
    return replace(jmdict.CATALOG, id=_id(source_id), channel="local", index_url=None)


def _check_reserved(source_id: str, *, allow_legacy: bool) -> None:
    if source_id in _RESERVED_IDS and not (allow_legacy and source_id in _FREQUENCY_IDS):
        raise DictionaryError(ErrorKind.CONFLICT, "ID источника зарезервирован.", source_id)


def _frequency_source(archive: frequency.FrequencyArchive, source_id: str | None) -> Source:
    if archive.source is None:
        raise DictionaryError(
            ErrorKind.INVALID_INPUT,
            "Подтвердите происхождение: укажите ID tatoeba-jpn для японской выгрузки Tatoeba.",
        )
    if source_id is not None and source_id != archive.source.id:
        raise DictionaryError(
            ErrorKind.INVALID_INPUT,
            Message(
                "Импорт отклонён. Выбран источник «{selected}», а файл содержит данные "
                "«{actual}». Выберите файл нужного корпуса или смените источник.",
                {"selected": source_id, "actual": archive.source.id},
            ),
        )
    return archive.source


def _source(archive: _Archive, source_id: str | None, *, allow_reserved: bool = False) -> Source:
    index = archive.index
    if isinstance(archive, frequency.FrequencyArchive):
        return _frequency_source(archive, source_id)
    if index.format == "jmdict":
        resolved = jmdict.CATALOG.id if source_id is None else source_id
        if resolved != jmdict.CATALOG.id:
            _check_reserved(resolved, allow_legacy=allow_reserved)
        return _lexical_source(resolved)
    _channel(index)
    if source_id in {None, _KANJIUM.id} and archive.digest == _KANJIUM_INITIAL[2]:
        return _KANJIUM
    index_url = index.index_url if index.updatable else None
    if source_id is None:
        source_id = (
            "yomitan-" + sha256(index_url.encode()).hexdigest()[:32]
            if index_url is not None
            else "local-" + archive.digest[:32]
        )
    _check_reserved(_id(source_id), allow_legacy=allow_reserved)
    return Source(
        source_id,
        index.title,
        index.url,
        index.license,
        "yomitan" if index_url is not None else "local",
        index_url,
        attribution=index.attribution,
    )


@dataclass(frozen=True, slots=True)
class PitchSnapshot:
    _db: sqlite3.Connection
    generation: tuple[object, ...]
    _has_sources: bool

    def lookup(self, term: str, reading: str) -> LookupResult:
        if not usable_text(term) or not usable_text(reading):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Укажите непустое написание и чтение.")
        if not self._has_sources:
            return LookupResult("no_dictionary")
        return storage.lookup(self._db, *storage.keys(term, reading))

    def lookup_readings(self, term: str) -> ReadingLookup:
        if not usable_text(term):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Укажите непустое написание.")
        if not self._has_sources:
            return ReadingLookup("no_dictionary")
        return storage.lookup_readings(self._db, term_key(term))


class _IndexComparison:
    """Сверка записей по порядку с опережением не более чем на одну строку."""

    def __init__(
        self,
        rows: sqlite3.Cursor,
        source_id: str,
        pitch_keys: Callable[[str, str], tuple[str, str]],
        *,
        frequency_keys: sqlite3.Cursor | None = None,
    ) -> None:
        self.rows = rows
        self.source_id = source_id
        self.pitch_keys = pitch_keys
        self.frequency_keys = frequency_keys
        self.ordinal = 0
        self.pending: tuple[Any, ...] | None = None
        self.pending_key: tuple[Any, ...] | None = None

    def next_row(self) -> tuple[Any, ...] | None:
        if self.pending is not None:
            row, self.pending = self.pending, None
            return row
        row = next(self.rows, None)
        return tuple(row) if row is not None else None

    def next_key_row(self) -> tuple[Any, ...] | None:
        if self.frequency_keys is None:
            return None
        if self.pending_key is not None:
            row, self.pending_key = self.pending_key, None
            return row
        row = next(self.frequency_keys, None)
        return tuple(row) if row is not None else None

    def _compare_frequency(self, record: frequency.FrequencyRecord) -> bool:
        keys = []
        while (row := self.next_key_row()) is not None and row[0] == self.ordinal:
            keys.append(row[1])
        self.pending_key = row
        return self.next_row() == (self.ordinal, record.document) and tuple(keys) == record.keys

    def has_extra(self) -> bool:
        return self.next_row() is not None or self.next_key_row() is not None

    def compare(self, record: _Record) -> None:
        if isinstance(record, frequency.FrequencyRecord):
            matches = self._compare_frequency(record)
        elif isinstance(record, dict):
            document = storage.json_text(record)
            expected = tuple(
                (self.ordinal, document, key, 1) for key in sorted(spelling_keys(record))
            )
            actual = []
            while (row := self.next_row()) is not None and row[0] == self.ordinal:
                actual.append(row)
            self.pending = row
            matches = tuple(actual) == expected
        else:
            term, reading, pitches = record
            keys = self.pitch_keys(term, reading)
            matches = all(
                self.next_row()
                == (self.ordinal, term, reading, *keys, variant, storage.json_text(pitch))
                for variant, pitch in enumerate(pitches)
            )
        if not matches:
            raise DictionaryError(
                ErrorKind.INDEX_MISMATCH,
                "Запись индекса расходится с исходными данными.",
                f"{self.source_id}/{self.ordinal}",
            )
        self.ordinal += 1


def _observations(
    db: sqlite3.Connection,
    corpus: frequency.Corpus,
    item: Installation | None,
    key: str,
    expression: bool,
    summary: tuple[tuple[str, int], ...] | None = None,
) -> frequency.FrequencyResult:
    if item is None:
        return frequency.FrequencyResult(corpus, "unavailable")
    archive = item.archive
    _consistent(item.source, archive.index)
    entries = ()
    status: frequency.Status = "unsupported_unit"
    source_id = item.source.id
    if expression and corpus.unit == "substring" and len(key) >= 2:
        sentences = storage.frequency_documents(db, source_id, key[:2])
        entries = (frequency.expression(key, sentences, archive.statistics.records_imported),)
        status = "match"
    elif not expression and corpus.unit == "UniDic-SUW":
        groups = summary
        if groups is None:
            document = next(storage.frequency_documents(db, source_id, ""), None)
            if document is None:
                raise DictionaryError(ErrorKind.INDEX_MISMATCH, _REBUILD_REQUIRED)
            groups = frequency.parse_summary(document)
        entries = tuple(
            frequency.lemmas(
                storage.frequency_documents(db, source_id, key),
                groups,
            )
        )
        status = "match" if entries else "not_listed"
    return frequency.FrequencyResult(
        corpus, status, archive.index.revision, archive.sha256, entries
    )


def _unconfirmed_tatoeba(installation: Installation) -> bool:
    return (
        installation.source.id == _TATOEBA_ID
        and installation.source.format == "tatoeba"
        and not installation.origin_confirmed
    )


def _require_confirmed(installation: Installation) -> None:
    if not _unconfirmed_tatoeba(installation):
        return
    raise DictionaryError(
        ErrorKind.METADATA_MISMATCH,
        "Происхождение Tatoeba не подтверждено. Импортируйте снимок заново с ID tatoeba-jpn.",
        installation.source.id,
    )


def _usable_frequency(installation: Installation) -> bool:
    return installation.source.format in ("ninjal", "tatoeba") and not _unconfirmed_tatoeba(
        installation
    )


@dataclass(slots=True)
class FrequencySnapshot:
    _db: sqlite3.Connection | None
    sources: dict[str, Installation]
    _stack: ExitStack | None = None
    personal: tuple[user.UserEntry, ...] = ()
    _summaries: dict[str, tuple[tuple[str, int], ...] | None] = field(default_factory=dict)

    _closed: bool = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._stack is not None:
            self._stack.close()
            self._stack = None

    def check_active(self) -> None:
        if self._closed:
            raise DictionaryError(ErrorKind.CONFLICT, "Снимок словарей уже закрыт.")

    def generations(self) -> dict[str, str]:
        self.check_active()
        if self._db is None:
            return {}
        return {
            s.installation.source.id: s.token
            for s in storage.installations(self._db)
            if s.installation.source.id in self.sources
        }

    def lookup_readings(self, term: str) -> ReadingLookup:
        self.check_active()
        if self._db is None:
            return ReadingLookup("no_dictionary")
        return storage.lookup_readings(self._db, term_key(term))

    def revisions(self) -> dict[str, tuple[str, str]]:
        self.check_active()
        return {
            name: (item.archive.index.revision, item.archive.sha256)
            for name, item in sorted(self.sources.items())
        }

    def words(self, term: str) -> Iterator[frequency.FrequencyResult]:
        self.check_active()
        for name, corpus in frequency.CORPORA.items():
            self.check_active()
            if corpus.unit != "UniDic-SUW":
                continue
            item = self.sources.get(name)
            if self._db is None or item is None or not _usable_frequency(item):
                yield frequency.FrequencyResult(corpus, "unavailable")
                continue
            if name not in self._summaries:
                document = next(storage.frequency_documents(self._db, name, ""), None)
                self._summaries[name] = (
                    None if document is None else frequency.parse_summary(document)
                )
            summary = self._summaries[name]
            if summary is None:
                raise DictionaryError(ErrorKind.INDEX_MISMATCH, _REBUILD_REQUIRED)
            yield _observations(
                self._db,
                corpus,
                item,
                term_key(term),
                False,
                summary,
            )
        self.check_active()

    @property
    def has_jmdict(self) -> bool:
        self.check_active()
        return any(i.source.format == "jmdict" for i in self.sources.values())

    def lexical(self, term: str) -> Iterator[LexicalEntry]:
        self.check_active()
        if self._db is not None and self.has_jmdict:
            matches = storage.lexical_matches(self._db, term_key(term))
            while True:
                self.check_active()
                try:
                    _, entry = next(matches)
                except StopIteration:
                    return
                yield entry

    def sentences(self) -> Iterator[str]:
        self.check_active()
        item = self.sources.get(_TATOEBA_ID)
        if self._db is None or item is None or not _usable_frequency(item):
            return
        _consistent(item.source, item.archive.index)
        count = 0
        rows = storage.frequency_rows(self._db, _TATOEBA_ID)
        while True:
            self.check_active()
            row = next(rows, None)
            if row is None:
                break
            _ordinal, text = row
            if not isinstance(text, str) or not usable_text(text):
                raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Повреждено предложение.")
            count += 1
            yield text
        if count != item.archive.statistics.records_imported:
            raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Неполный индекс предложений.")


class DictionaryService:
    """Локальный сервис, не открывающий хранилище и сеть при создании."""

    def __init__(self, data_dir: Path | None, *, _transport: Transport | None = None) -> None:
        self._storage = storage.Storage(data_dir)
        self._transport = _transport if _transport is not None else PublicTransport()

    @staticmethod
    def catalog() -> tuple[Source, ...]:
        return (*_CATALOG.values(), *(c.source for c in frequency.CORPORA.values()))

    def list(self) -> tuple[Installation, ...]:
        with self._storage.connect() as db:
            if not db.execute(_HAS_SOURCES_SQL).fetchone():
                return ()
            try:
                index = self._storage.attach(db)
                with storage.transaction(db, index=index):
                    markers = storage.markers(db)
                    # Лишний маркер означает удалённый источник в активном индексе.
                    if set(markers) != {
                        row[0] for row in db.execute("SELECT id FROM main.sources")
                    }:
                        raise DictionaryError(
                            ErrorKind.INDEX_MISMATCH, "Требуется восстановить поисковый индекс."
                        )
                    return self._listed(db, markers)
            except (DictionaryError, sqlite3.Error) as failure:
                error = (
                    failure if isinstance(failure, DictionaryError) else storage.failure(failure)
                )
                if error.kind in {ErrorKind.CONFLICT, ErrorKind.BUSY}:
                    if error is failure:
                        raise
                    raise error from failure
                with storage.transaction(db):
                    return self._listed(db, {}, error.kind)

    @staticmethod
    def _listed(
        db: sqlite3.Connection,
        markers: dict[str, str],
        issue: ErrorKind | None = None,
    ) -> tuple[Installation, ...]:
        archives = {
            row[0]: row[1] for row in db.execute("SELECT source, sha256 FROM main.archives")
        }
        result: list[Installation] = []
        for row in storage.installations(db):
            item = row.installation
            if row.key not in archives:
                item = replace(item, state="archive_missing", issue=ErrorKind.ARCHIVE_MISSING)
            elif archives[row.key] != item.archive.sha256:
                item = replace(item, state="index_unavailable", issue=ErrorKind.METADATA_MISMATCH)
            elif issue is not None:
                item = replace(
                    item,
                    state="index_missing"
                    if issue == ErrorKind.INDEX_MISMATCH
                    else "index_unavailable",
                    issue=issue,
                )
            elif markers.get(item.source.id) != row.token:
                item = replace(item, state="index_mismatch", issue=ErrorKind.INDEX_MISMATCH)
            result.append(item)
        return tuple(result)

    def verify_archive(
        self, path: Path, *, operation: Operation = _DEFAULT_OPERATION
    ) -> ArchiveReport:
        with stage_file(path, operation) as stream, _open_source(stream, operation) as archive:
            _channel(archive.index)
            return archive.scan(row_limit=MAX_INDEX_ROWS)

    def import_archive(
        self,
        path: Path,
        *,
        source_id: str | None = None,
        replace_existing: bool = False,
        confirm_replace: Callable[[str], bool] | None = None,
        confirm_origin: Callable[[], bool] | None = None,
        operation: Operation = _DEFAULT_OPERATION,
    ) -> ImportResult:
        # Токены снимаются до чтения ZIP: при автоматическом ID он станет известен только
        # после разбора index.json, и поздний снимок узаконил бы конкурентную публикацию.
        expected = self._tokens()
        with (
            stage_file(path, operation) as stream,
            _open_source(
                stream,
                operation,
                confirm_tatoeba=confirm_origin
                if source_id is None and confirm_origin is not None
                else source_id == _TATOEBA_ID,
            ) as archive,
        ):
            source = _source(archive, source_id, allow_reserved=source_id in expected)
            if source.id in expected and confirm_replace is not None:
                if not confirm_replace(source.id):
                    raise DictionaryError(ErrorKind.CANCELLED, "Импорт словаря отменён.")
                replace_existing = True
            return self._publish(
                stream,
                archive,
                source,
                expected.get(source.id),
                publication=_KANJIUM_INITIAL[0] if source.id == _KANJIUM.id else None,
                allow_change=replace_existing,
                operation=operation,
            )

    @contextmanager
    def frequency_snapshot(self) -> Iterator[FrequencySnapshot]:
        with ExitStack() as stack:
            try:
                view = stack.enter_context(self.pitch_snapshot())
            except DictionaryError as error:
                if error.kind != ErrorKind.STORAGE_MISSING:
                    raise
                empty = FrequencySnapshot(None, {})
                try:
                    yield empty
                finally:
                    empty.close()
                return
            items = {
                i.installation.source.id: i.installation
                for i in storage.installations(view._db)
                if i.installation.source.format in ("jmdict", "ninjal", "tatoeba")
                or "pitch" in i.installation.source.capabilities
            }
            personal = ()
            current = storage.find(view._db, user.SOURCE.id)
            if current is not None:
                with self._verified_archive(view._db, current, _DEFAULT_OPERATION) as archive:
                    if not isinstance(archive, user.UserArchive):
                        raise DictionaryError(
                            ErrorKind.CONFLICT, "ID user занят другим источником."
                        )
                    self._match_report(current, archive.scan())
                    personal = tuple(e for e in archive.entries if e.frequency is not None)
                    items[user.SOURCE.id] = current.installation
            snapshot = FrequencySnapshot(view._db, items, stack.pop_all(), personal)
            try:
                yield snapshot
            finally:
                snapshot.close()

    def lookup_frequency(
        self, term: str, *, unit: Literal["word", "expression"] = "word"
    ) -> tuple[frequency.FrequencyResult, ...]:
        if not usable_text(term) or unit not in ("word", "expression"):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Укажите текст и единицу поиска.")
        key = term_key(term)
        try:
            with self._storage.connect() as db:
                index = self._storage.attach(db)
                with storage.transaction(db, index=index):
                    storage.check_markers(db)
                    installed = {
                        i.installation.source.id: i.installation
                        for i in storage.installations(db)
                        if _usable_frequency(i.installation)
                    }
                    return tuple(
                        _observations(db, corpus, installed.get(name), key, unit == "expression")
                        for name, corpus in frequency.CORPORA.items()
                    )
        except DictionaryError as error:
            if error.kind != ErrorKind.STORAGE_MISSING:
                raise
            return tuple(
                frequency.FrequencyResult(c, "unavailable") for c in frequency.CORPORA.values()
            )

    def frequency_generations(self) -> dict[str, str]:
        try:
            with self._storage.connect() as db:
                installed = {
                    item.installation.source.id: item.token
                    for item in storage.installations(db)
                    if item.installation.source.format in ("jmdict", "ninjal", "tatoeba")
                    or "pitch" in item.installation.source.capabilities
                }
                current = storage.find(db, user.SOURCE.id)
                if current is not None:
                    installed[user.SOURCE.id] = current.token
                return installed
        except DictionaryError as error:
            if error.kind == ErrorKind.STORAGE_MISSING:
                return {}
            raise

    def _tokens(self) -> dict[str, str]:
        try:
            with self._storage.connect() as db:
                return dict(db.execute("SELECT id, token FROM main.sources"))
        except DictionaryError as error:
            if error.kind == ErrorKind.STORAGE_MISSING:
                return {}
            raise

    def _snapshot(self, source_id: str, *, allow_missing: bool = False) -> storage.Stored | None:
        _id(source_id)
        try:
            with self._storage.connect() as db:
                return (
                    storage.find(db, source_id) if allow_missing else storage.require(db, source_id)
                )
        except DictionaryError as error:
            if allow_missing and error.kind == ErrorKind.STORAGE_MISSING:
                return None
            raise

    def _publish(
        self,
        stream: IO[bytes],
        archive: _Archive,
        source: Source,
        expected: str | None,
        *,
        publication: str | None,
        allow_change: bool,
        operation: Operation,
    ) -> ImportResult:
        operation.check()
        with self._storage.connect(create=True) as db, self._index_for_publish(db):
            if isinstance(archive, frequency.FrequencyArchive):
                storage.activate_frequency_index(db)
            current = storage.find(db, source.id)
            if (current.token if current else None) != expected:
                raise DictionaryError(
                    ErrorKind.CONFLICT, "Источник изменился во время операции.", source.id
                )
            if current is not None:
                unchanged = self._check_replacement(
                    db, current, source, archive.digest, publication, allow_change, operation
                )
                if unchanged is not None:
                    return unchanged
            priority = (
                current.installation.priority
                if current
                else db.execute(
                    "SELECT COALESCE(MAX(priority), -1) + 1 FROM main.sources"
                ).fetchone()[0]
            )
            token = uuid4().hex
            report = self._build(db, archive, source.id, token, operation, "import")
            installation = Installation(
                source,
                report,
                publication,
                datetime.now(UTC).isoformat(),
                priority,
                "installed",
                origin_confirmed=source.id == _TATOEBA_ID and source.format == "tatoeba",
            )
            storage.save(db, current, token, installation, stream, operation)
            operation.check()
            return ImportResult("installed", installation)

    def _check_replacement(
        self,
        db: sqlite3.Connection,
        current: storage.Stored,
        source: Source,
        digest: str,
        publication: str | None,
        allow_change: bool,
        operation: Operation,
    ) -> ImportResult | None:
        old = current.installation
        if old.source.format != source.format:
            raise DictionaryError(
                ErrorKind.CONFLICT, "ID уже занят источником другого формата.", source.id
            )
        legacy_tatoeba = _unconfirmed_tatoeba(current.installation)
        if (
            old.archive.sha256 == digest
            and old.publication == publication
            and current.user_contours in (None, "current")
        ):
            if legacy_tatoeba:
                return None
            try:
                return self._unchanged(db, current, operation)
            except DictionaryError as error:
                # Отсутствующая или повреждённая сохранённая копия не выдаётся за
                # unchanged: без --replace это отказ, с ним исходный ZIP восстанавливает копию.
                if (
                    error.kind not in (ErrorKind.ARCHIVE_CORRUPT, ErrorKind.ARCHIVE_MISSING)
                    or not allow_change
                ):
                    raise
        elif not allow_change:
            raise DictionaryError(
                ErrorKind.CONFLICT,
                "Для замены установленного содержимого требуется явное подтверждение.",
                source.id,
            )
        return None

    def _unchanged(
        self, db: sqlite3.Connection, current: storage.Stored, operation: Operation
    ) -> ImportResult:
        if storage.markers(db).get(current.installation.source.id) != current.token:
            raise DictionaryError(ErrorKind.INDEX_MISMATCH, _REBUILD_REQUIRED)
        with self._verified_archive(db, current, operation):
            return ImportResult("unchanged", current.installation)

    @contextmanager
    def _index_for_publish(self, db: sqlite3.Connection) -> Iterator[None]:
        """Открыть транзакцию публикации, при необходимости заменив активный индекс."""
        create = db.execute(_HAS_SOURCES_SQL).fetchone() is None
        expected = storage.index_name(db)
        try:
            index = self._storage.attach(db, create=create, name=expected)
        except DictionaryError as error:
            if error.kind != ErrorKind.STORAGE_CORRUPT or not create:
                raise
            with self._replace_index(db, expected):
                yield
        else:
            with storage.transaction(db, write=True, index=index, initialize_index=create):
                if not db.execute(_HAS_SOURCES_SQL).fetchone():
                    self._purge(db)
                yield

    @staticmethod
    def _require_empty(db: sqlite3.Connection, expected: str) -> None:
        if storage.index_name(db) != expected or db.execute(_HAS_SOURCES_SQL).fetchone():
            raise DictionaryError(
                ErrorKind.CONFLICT, "Индекс или источники изменились во время операции."
            )

    @contextmanager
    def _replace_index(self, db: sqlite3.Connection, corrupt: str) -> Iterator[None]:
        # Повреждённый файл остаётся для диагностики. Новый индекс и источник публикуются вместе.
        new_name = self._storage.attach_replacement(db, corrupt)
        with storage.transaction(db, write=True):
            self._require_empty(db, corrupt)
            storage.prepare_index(db)
            db.execute("UPDATE main.settings SET index_file = ? WHERE singleton = 1", (new_name,))
            yield

    @staticmethod
    def _build(
        db: sqlite3.Connection,
        archive: _Archive,
        source_id: str,
        token: str,
        operation: Operation,
        phase: Literal["import", "rebuild"],
    ) -> ArchiveReport:
        if isinstance(archive, frequency.FrequencyArchive):
            storage.activate_frequency_index(db)
        writer = storage.IndexWriter(db, source_id, token)

        def consume(record: _Record) -> None:
            if isinstance(record, frequency.FrequencyRecord):
                writer.add_frequency(record.document, record.keys)
            elif isinstance(record, dict):
                writer.add_lexical(record)
            else:
                writer.add(record)
            if writer.ordinal % 512 == 0:
                operation.report(Progress(phase, writer.ordinal, unit="records"))

        operation.report(Progress(phase, 0, unit="records"))
        report = archive.scan(
            consume, row_limit=MAX_INDEX_ROWS if phase == "import" else None, phase=None
        )
        operation.report(Progress(phase, writer.ordinal, writer.ordinal, "records"))
        return report

    def lookup(self, term: str, reading: str) -> LookupResult:
        if not usable_text(term) or not usable_text(reading):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Укажите непустое написание и чтение.")
        with self._storage.connect() as db:
            if not db.execute(_HAS_SOURCES_SQL).fetchone():
                return LookupResult("no_dictionary")
            index = self._storage.attach(db)
            with storage.transaction(db, index=index):
                return storage.lookup(db, *storage.keys(term, reading))

    def lookup_readings(self, term: str) -> ReadingLookup:
        if not usable_text(term):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Укажите непустое написание.")
        with self._storage.connect() as db:
            if not db.execute(_HAS_SOURCES_SQL).fetchone():
                return ReadingLookup("no_dictionary")
            index = self._storage.attach(db)
            with storage.transaction(db, index=index):
                return storage.lookup_readings(db, term_key(term))

    @contextmanager
    def pitch_snapshot(self, *, timeout: float = storage.BUSY_TIMEOUT) -> Iterator[PitchSnapshot]:
        """Связать поколение и все поиски запроса с одной читающей транзакцией."""
        with self._storage.connect(timeout=timeout) as db:
            state = self._storage.file_state(storage.ARCHIVES_NAME)
            index = storage.index_name(db)
            index_state = self._storage.file_state(index)
            has_sources = db.execute(_HAS_SOURCES_SQL).fetchone() is not None
            if has_sources:
                self._storage.attach(db, name=index)
            with storage.transaction(db, index=index if has_sources else None):
                sources = tuple(
                    tuple(row)
                    for row in db.execute(
                        "SELECT id, token, priority, manifest FROM main.sources ORDER BY id"
                    )
                )
                if has_sources:
                    storage.check_markers(db)
                if (
                    bool(sources) != has_sources
                    or storage.index_name(db) != index
                    or state != self._storage.file_state(storage.ARCHIVES_NAME)
                    or index_state != self._storage.file_state(index)
                ):
                    raise DictionaryError(ErrorKind.CONFLICT, "Состояние словарей изменилось.")
                yield PitchSnapshot(db, (state, index, index_state, sources), has_sources)

    def user_entries_snapshot(
        self, cached: tuple[storage.Stored | None, tuple[user.UserEntry, ...]] | None = None
    ) -> tuple[storage.Stored | None, tuple[user.UserEntry, ...]]:
        """Прочитать метаданные и записи в одном снимке, переиспользуя неизменный архив."""
        try:
            with self._storage.connect() as db, storage.transaction(db):
                current = storage.find(db, user.SOURCE.id)
                if current is None:
                    return None, ()
                if current.installation.source.format != "user":
                    raise DictionaryError(ErrorKind.CONFLICT, "ID user уже занят другим словарём.")
                if cached is not None and current == cached[0]:
                    return cached
                with storage.archive_copy(db, current, _DEFAULT_OPERATION) as stream:
                    archive = user.UserArchive(
                        stream, _DEFAULT_OPERATION, current.user_contours or "unknown"
                    )
                    self._match_report(current, archive.scan())
                    return current, archive.editable_entries()
        except DictionaryError as error:
            if error.kind == ErrorKind.STORAGE_MISSING:
                return None, ()
            raise

    def user_entries(self) -> tuple[user.UserEntry, ...]:
        return self.user_entries_snapshot()[1]

    def set_user_contour_semantics(
        self,
        digest: str,
        semantics: Literal["legacy", "current"],
        *,
        operation: Operation = _DEFAULT_OPERATION,
    ) -> None:
        """Уточнить происхождение существующего архива без изменения его байтов."""
        if semantics not in ("legacy", "current"):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Укажите формат legacy или current.")
        with self._storage.connect() as db, storage.transaction(db, write=True):
            current = storage.require(db, user.SOURCE.id)
            if current.user_contours is None or current.installation.archive.sha256 != digest:
                raise DictionaryError(
                    ErrorKind.CONFLICT, "Нет пользовательского архива с таким SHA-256."
                )
            if current.user_contours not in ("unknown", semantics):
                raise DictionaryError(ErrorKind.CONFLICT, "Семантика этого архива уже установлена.")
            with storage.archive_copy(db, current, operation) as stream:
                archive = user.UserArchive(stream, operation, semantics)
                self._match_report(current, archive.scan())
            operation.check()
            if current.user_contours == "unknown":
                storage.set_user_contours(db, current, semantics)

    def save_user_entry(
        self,
        term: str,
        reading: str,
        positions: tuple[int | str, ...],
        *,
        previous: user.UserEntry | None = None,
    ) -> user.UserEntry:
        draft = (
            replace(previous, term=term, reading=reading, positions=positions)
            if previous
            else user.UserEntry(term, reading, positions)
        )
        return self.save_user_entries((draft,), previous=previous)[0]

    def save_user_entries(
        self,
        drafts: Iterable[user.UserEntry],
        *,
        previous: user.UserEntry | None = None,
        expected: tuple[storage.Stored | None, tuple[user.UserEntry, ...]] | None = None,
        replacements: frozenset[tuple[str, ...]] = frozenset(),
        allow_legacy_duplicates: bool = False,
    ) -> tuple[user.UserEntry, ...]:
        """Сохранить набор записей одной публикацией; при правке заменить одну пару."""
        additions = _validated_drafts(drafts)
        if previous is not None and len(additions) != 1:
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Для правки укажите одну новую запись.")
        if not additions:
            return ()
        current, entries = self.user_entries_snapshot()
        if expected is not None and (current, entries) != expected:
            raise DictionaryError(ErrorKind.CONFLICT, "Снимок изменился.")
        merged = _merge_user_entries(
            entries,
            additions,
            previous,
            replacements,
            expected,
            allow_legacy_duplicates=allow_legacy_duplicates,
        )
        self._save_user_entries(current, tuple(merged))
        return additions

    def remove_user_entry(self, entry: user.UserEntry) -> None:
        current, entries = self.user_entries_snapshot()
        if entry not in entries:
            raise DictionaryError(ErrorKind.CONFLICT, "Запись изменилась или была удалена.")
        self._save_user_entries(current, tuple(item for item in entries if item != entry))

    def _save_user_entries(
        self, current: storage.Stored | None, entries: tuple[user.UserEntry, ...]
    ) -> None:
        document = user.archive_document(entries)
        source = user.LEGACY_SOURCE if isinstance(document, list) else user.SOURCE
        with BytesIO(storage.json_text(document).encode("utf-8")) as raw:
            archive = user.UserArchive(raw, _DEFAULT_OPERATION, "current")
            self._publish(
                raw,
                archive,
                source,
                current.token if current else None,
                publication=None,
                allow_change=True,
                operation=_DEFAULT_OPERATION,
            )

    def priority(self, order: tuple[str, ...] | None = None) -> tuple[str, ...]:
        with self._storage.connect() as db, storage.transaction(db, write=order is not None):
            if order is not None:
                storage.priorities(db, tuple(map(_id, order)))
            return tuple(
                row[0] for row in db.execute("SELECT id FROM main.sources ORDER BY priority, id")
            )

    def remove(self, source_id: str) -> Installation:
        _id(source_id)
        with self._storage.connect() as db:
            expected_index = storage.index_name(db)
            try:
                index = self._storage.attach(db, name=expected_index)
                with storage.transaction(db, write=True, index=index):
                    current = storage.require(db, source_id)
                    try:
                        db.execute("DELETE FROM indexed.sources WHERE id = ?", (source_id,))
                    except sqlite3.Error as error:
                        raise storage.failure(error) from error
                    db.execute("DELETE FROM main.sources WHERE id = ?", (source_id,))
                    storage.downgrade_frequency_index(db)
                    return current.installation
            except DictionaryError as error:
                if error.kind not in _INDEX_FAILURES | {ErrorKind.STORAGE_UNAVAILABLE}:
                    raise
        # Закрываем соединение с повреждённым индексом до записи в основную базу.
        with self._storage.connect() as db, storage.transaction(db, write=True):
            if storage.index_name(db) != expected_index:
                raise DictionaryError(ErrorKind.CONFLICT, "Индекс изменился во время операции.")
            current = storage.require(db, source_id)
            db.execute("DELETE FROM main.sources WHERE id = ?", (source_id,))
            return current.installation

    def _purge(self, db: sqlite3.Connection) -> None:
        """Убрать из индекса записи источников, которых нет в основной базе.

        Резервное удаление не может обновить недоступный индекс, поэтому устаревшие
        записи не считаются согласованным состоянием и снимаются операцией восстановления.
        """
        orphans = set(storage.markers(db)) - {
            row[0] for row in db.execute("SELECT id FROM main.sources")
        }
        db.executemany("DELETE FROM indexed.sources WHERE id = ?", ((item,) for item in orphans))

    @staticmethod
    @contextmanager
    def _verified_archive(
        db: sqlite3.Connection, current: storage.Stored, operation: Operation
    ) -> Iterator[_Archive]:
        expected = current.installation.archive
        _require_confirmed(current.installation)
        try:
            with (
                storage.archive_copy(db, current, operation) as stream,
                _open_source(
                    stream,
                    operation,
                    expected.index.format,
                    user_contours=current.user_contours,
                    confirm_tatoeba=current.installation.origin_confirmed,
                ) as archive,
            ):
                if archive.digest != expected.sha256:
                    raise DictionaryError(
                        ErrorKind.ARCHIVE_CORRUPT,
                        "SHA-256 исходных данных не совпадает.",
                    )
                if archive.size != expected.size or archive.index != expected.index:
                    if expected.index.format == 3:
                        raise _mismatch("index.json не совпадает с сохранёнными метаданными.")
                    raise _mismatch("Исходные данные не совпадают с сохранёнными метаданными.")
                _consistent(current.installation.source, archive.index)
                yield archive
        except DictionaryError as error:
            if error.kind == ErrorKind.INVALID_ARCHIVE:
                raise DictionaryError(
                    ErrorKind.ARCHIVE_CORRUPT, error.message, error.location
                ) from error
            raise

    def verify(self, source_id: str, *, operation: Operation = _DEFAULT_OPERATION) -> Installation:
        _id(source_id)
        with self._storage.connect() as db:
            index = self._storage.attach(db)
            with storage.transaction(db, index=index):
                current = storage.require(db, source_id)
                _require_confirmed(current.installation)
                storage.verify_index(db, current)
                version = storage.index_version(db)
                lexical = current.installation.source.format == "jmdict"
                corpus = current.installation.source.format in ("ninjal", "tatoeba")
                if (lexical and version == 1) or (corpus and version < 4):
                    raise DictionaryError(ErrorKind.INDEX_MISMATCH, _REBUILD_REQUIRED)
                pitch_keys = storage.legacy_keys if version == 1 else storage.keys
                if corpus:
                    cursor = storage.frequency_rows(db, source_id)
                    key_cursor: sqlite3.Cursor | None = storage.frequency_keys(db, source_id)
                elif lexical:
                    cursor = storage.lexical_rows(db, source_id)
                    key_cursor = None
                else:
                    cursor = storage.pitch_rows(db, source_id)
                    key_cursor = None
                with (
                    closing(cursor) as rows,
                    closing(key_cursor) if key_cursor is not None else nullcontext(),
                ):
                    comparison = _IndexComparison(
                        rows, source_id, pitch_keys, frequency_keys=key_cursor
                    )
                    with self._verified_archive(db, current, operation) as archive:
                        operation.report(Progress("verify", 0))
                        report = archive.scan(comparison.compare, phase="verify")
                    if comparison.has_extra():
                        raise DictionaryError(ErrorKind.INDEX_MISMATCH, "В индексе лишние записи.")
                self._match_report(current, report)
                return current.installation

    @staticmethod
    def _match_report(current: storage.Stored, report: ArchiveReport) -> None:
        if current.installation.archive != report:
            raise _mismatch("Сведения об исходных данных расходятся с метаданными импорта.")

    def rebuild(self, source_id: str, *, operation: Operation = _DEFAULT_OPERATION) -> ImportResult:
        _id(source_id)
        try:
            with self._storage.connect() as db:
                index = self._storage.attach(db)
                with storage.transaction(db, write=True, index=index):
                    current = storage.require(db, source_id)
                    # Те же критерии, что у verify: страницы и внешние ключи.
                    self._purge(db)
                    storage.check_index(db)
                    self._reindex(db, current, operation)
                    return ImportResult("rebuilt", current.installation)
        except DictionaryError as error:
            if error.kind not in _INDEX_FAILURES:
                raise
        return self._recover_index(source_id, operation)

    def _reindex(
        self, db: sqlite3.Connection, current: storage.Stored, operation: Operation
    ) -> None:
        with self._verified_archive(db, current, operation) as archive:
            report = self._build(
                db, archive, current.installation.source.id, current.token, operation, "rebuild"
            )
        self._match_report(current, report)
        operation.check()

    def _recover_index(self, source_id: str, operation: Operation) -> ImportResult:
        # Нечитаемый файл сохраняется. Новый индекс публикуется через ссылку в хранилище ZIP.
        with self._storage.connect() as db:
            previous = storage.index_name(db)
            storage.require(db, source_id)
            new_name = self._storage.attach_replacement(db, previous)
            with storage.transaction(db, write=True):
                if storage.index_name(db) != previous:
                    raise DictionaryError(ErrorKind.CONFLICT, "Индекс изменился во время операции.")
                current = storage.require(db, source_id)
                storage.prepare_index(db)
                others = (row for row in storage.installations(db) if row.key != current.key)
                for row in chain((current,), others):
                    if row.key != current.key and _unconfirmed_tatoeba(row.installation):
                        storage.mark_source(db, row.installation.source.id, row.token)
                        continue
                    self._reindex(db, row, operation)
                db.execute(
                    "UPDATE main.settings SET index_file = ? WHERE singleton = 1", (new_name,)
                )
                operation.check()
            return ImportResult("rebuilt", current.installation)

    def _metadata(self, url: str, operation: Operation) -> bytes:
        with TemporaryFile("w+b") as output:
            self._transport.fetch(url, output, MAX_INDEX, operation)
            output.seek(0)
            return output.read()

    def _release(
        self, source: Source, operation: Operation, *, fallback_url: str | None = None
    ) -> _Release:
        assert source.index_url is not None
        _catalog(source)
        try:
            body = self._metadata(source.index_url, operation)
            document = read_json(body, "внешний индекс")
            if source.channel == "yomitan":
                index = parse_index(body, "внешний индекс", fallback_url=fallback_url)
                if index.title != source.title or index.index_url not in {None, source.index_url}:
                    raise _mismatch("Внешний индекс относится к другому источнику.")
                _channel(index)
                download_url = index.download_url or fallback_url
                if download_url is None:
                    raise _mismatch("Для публикации отсутствует адрес ZIP.")
                validate_url(download_url)
                return _Release(
                    download_url,
                    index.revision,
                    None,
                    _digest(document.get("sha256")),
                    index.download_url,
                )
            return _github_release(source, document)
        except DictionaryError as error:
            if error.kind == ErrorKind.INVALID_ARCHIVE:
                raise _mismatch("Недопустимые метаданные публикации.") from error
            raise
        except OSError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE, "Не удалось сохранить ответ."
            ) from error

    def _install_corpus(
        self,
        source_id: str,
        operation: Operation,
        replace_existing: bool,
        expected_sha256: str | None,
    ) -> ImportResult:
        current = self._snapshot(source_id, allow_missing=True)
        if expected_sha256 is not None and (
            current is None or current.installation.archive.sha256 != expected_sha256
        ):
            raise DictionaryError(
                ErrorKind.CONFLICT,
                "Установленный корпус изменился. Подтвердите замену заново.",
                source_id,
            )
        if (
            current
            and current.installation.source.format != frequency.CORPORA[source_id].source.format
        ):
            raise DictionaryError(ErrorKind.CONFLICT, "ID корпуса занят другим словарём.")
        url = frequency.DOWNLOADS[source_id][0]
        with TemporaryFile("w+b") as compressed, TemporaryFile("w+b") as stream:
            self._transport.fetch(url, compressed, 96 * 1024**2, operation)
            frequency.unpack(source_id, compressed, stream, operation)
            sentences = source_id == _TATOEBA_ID
            archive = frequency.FrequencyArchive(
                stream, operation, sentences, confirmed_tatoeba=sentences
            )
            source = _frequency_source(archive, source_id)
            return self._publish(
                stream,
                archive,
                source,
                current.token if current else None,
                publication=None,
                allow_change=replace_existing,
                operation=operation,
            )

    def install(
        self,
        source_id: str,
        *,
        operation: Operation = _DEFAULT_OPERATION,
        replace_existing: bool = False,
        expected_sha256: str | None = None,
    ) -> ImportResult:
        _id(source_id)
        if source_id in frequency.CORPORA:
            return self._install_corpus(source_id, operation, replace_existing, expected_sha256)
        if (source := _CATALOG.get(source_id)) is None:
            raise DictionaryError(
                ErrorKind.UNKNOWN_SOURCE, "Источник отсутствует в каталоге.", source_id
            )
        current = self._snapshot(source_id, allow_missing=True)
        if source.channel == "edrdg":
            with self._remote_jmdict(operation) as (stream, archive):
                return self._publish(
                    stream,
                    archive,
                    source,
                    current.token if current else None,
                    publication=None,
                    allow_change=False,
                    operation=operation,
                )
        release = self._release(source, operation)
        return self._download(source, release, current, operation, allow_change=False)

    @contextmanager
    def _remote_jmdict(self, operation: Operation) -> Iterator[tuple[IO[bytes], _Archive]]:
        try:
            with TemporaryFile("w+b") as output:
                self._transport.fetch(jmdict.DOWNLOAD, output, MAX_ARCHIVE, operation)
                archive = jmdict.JMdictArchive(output, operation)
                if archive.index.revision == archive.digest:
                    raise _mismatch("В выпуске EDRDG отсутствует дата генерации.")
                yield output, archive
        except OSError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE, "Не удалось подготовить выпуск JMdict."
            ) from error

    @staticmethod
    def _jmdict_check(installed: Installation, remote: _Archive) -> UpdateCheck:
        current, external = installed.archive.index.revision, remote.index.revision
        if installed.archive.sha256 == remote.digest:
            return UpdateCheck(installed.source.id, current, None, external, None, "current")
        # У локального XML без даты ревизией является SHA-256.
        if current == installed.archive.sha256 or external > current:
            return UpdateCheck(installed.source.id, current, None, external, None, "available")
        error = DictionaryError(
            ErrorKind.CONFLICT,
            "Выпуск JMdict старее установленного или имеет другое содержимое при той же дате.",
        )
        return UpdateCheck(
            installed.source.id, current, None, external, None, "unknown", error.to_json()
        )

    def _download(
        self,
        source: Source,
        release: _Release,
        current: storage.Stored | None,
        operation: Operation,
        *,
        allow_change: bool,
        replace_same_revision: bool = False,
    ) -> ImportResult:
        try:
            with TemporaryFile("w+b") as output:
                self._transport.fetch(release.download_url, output, MAX_ARCHIVE, operation)
                with open_archive(output, operation) as archive:
                    if release.digest is not None and release.digest != archive.digest:
                        raise DictionaryError(
                            ErrorKind.INTEGRITY, "SHA-256 скачанного ZIP не совпадает."
                        )
                    index = archive.index
                    _channel(index)
                    if (
                        index.title != source.title
                        or (release.revision is not None and index.revision != release.revision)
                        or (
                            source.channel == "yomitan"
                            and (not index.updatable or index.index_url != source.index_url)
                        )
                        or (
                            release.expected_download_url is not None
                            and release.expected_download_url != index.download_url
                        )
                    ):
                        raise _mismatch("Метаданные скачанного ZIP не совпадают с публикацией.")
                    if (
                        current is not None
                        and not replace_same_revision
                        and current.installation.archive.sha256 != archive.digest
                        and (
                            current.installation.archive.index.revision == index.revision
                            or (
                                release.publication is not None
                                and current.installation.publication == release.publication
                            )
                        )
                    ):
                        raise DictionaryError(
                            ErrorKind.CONFLICT, "Та же ревизия или публикация имеет другой ZIP."
                        )
                    return self._publish(
                        output,
                        archive,
                        _source(archive, source.id, allow_reserved=current is not None)
                        if source.channel == "yomitan"
                        else source,
                        current.token if current else None,
                        publication=release.publication,
                        allow_change=allow_change,
                        operation=operation,
                    )
        except OSError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE, "Не удалось подготовить скачанный ZIP."
            ) from error

    def check_updates(
        self,
        source_id: str | None = None,
        *,
        operation: Operation = _DEFAULT_OPERATION,
    ) -> tuple[UpdateCheck, ...]:
        operation.check()
        if source_id is not None:
            current = self._update_snapshot(source_id, operation)
            return (self._check(current.installation, operation)[0],)
        with self._storage.connect() as db:
            ids = [
                row[0] for row in db.execute("SELECT id FROM main.sources ORDER BY priority, id")
            ]
        return tuple(self._grouped(item, operation) for item in ids)

    def _grouped(self, source_id: str, operation: Operation) -> UpdateCheck:
        """Проверка одного источника в групповом режиме: его отказ не прерывает остальные."""
        try:
            current = self._update_snapshot(source_id, operation)
            return self._check(current.installation, operation)[0]
        except DictionaryError as error:
            if error.kind == ErrorKind.CANCELLED:
                raise
            return UpdateCheck(source_id, None, None, None, None, "unknown", error.to_json())

    def _update_snapshot(self, source_id: str, operation: Operation) -> storage.Stored:
        operation.check()
        _id(source_id)
        with self._storage.connect() as db, storage.transaction(db):
            current = storage.require(db, source_id)
            with self._verified_archive(db, current, operation):
                return current

    def _check_remote_jmdict(self, installed: Installation, operation: Operation) -> UpdateCheck:
        try:
            with self._remote_jmdict(operation) as (_, archive):
                archive.scan(row_limit=MAX_INDEX_ROWS)
                return self._jmdict_check(installed, archive)
        except DictionaryError as error:
            if error.kind == ErrorKind.CANCELLED:
                raise
            return UpdateCheck(
                installed.source.id,
                installed.archive.index.revision,
                None,
                None,
                None,
                "unknown",
                error.to_json(),
            )

    def _check(
        self, installed: Installation, operation: Operation
    ) -> tuple[UpdateCheck, _Release | None]:
        operation.check()
        source, revision = installed.source, installed.archive.index.revision
        if source.channel == "local":
            return UpdateCheck(
                source.id, revision, installed.publication, None, None, "unsupported"
            ), None
        if source.channel == "edrdg":
            return self._check_remote_jmdict(installed, operation), None
        try:
            release = self._release(
                source, operation, fallback_url=installed.archive.index.download_url
            )
        except DictionaryError as error:
            if error.kind == ErrorKind.CANCELLED:
                raise
            return UpdateCheck(
                source.id,
                revision,
                installed.publication,
                None,
                None,
                "unknown",
                error.to_json(),
            ), None
        changed = (
            release.publication != installed.publication
            if source.channel == "github_release"
            else release.revision != revision
        )
        if (
            source.channel == "yomitan"
            and changed
            and release.revision is not None
            and not _newer_revision(revision, release.revision)
        ):
            return UpdateCheck(
                source.id,
                revision,
                installed.publication,
                release.revision,
                None,
                "unknown",
                _mismatch("Внешняя ревизия не новее установленной по правилам Yomitan.").to_json(),
            ), None
        if (
            not changed
            and release.digest is not None
            and release.digest != installed.archive.sha256
        ):
            return UpdateCheck(
                source.id,
                revision,
                installed.publication,
                release.revision,
                release.publication,
                "unknown",
                DictionaryError(
                    ErrorKind.CONFLICT, "Та же публикация имеет другой SHA-256."
                ).to_json(),
            ), release
        return UpdateCheck(
            source.id,
            revision,
            installed.publication,
            release.revision,
            release.publication,
            "available" if changed else "current",
        ), release

    def update(
        self,
        source_id: str,
        *,
        replace_same_revision: bool = False,
        operation: Operation = _DEFAULT_OPERATION,
    ) -> UpdateResult:
        current = self._update_snapshot(source_id, operation)
        if current.installation.source.channel == "edrdg":
            return self._update_jmdict(current, replace_same_revision, operation)
        check, release = self._check(current.installation, operation)
        if release is None or (check.status == "unknown" and not replace_same_revision):
            return UpdateResult(check, None)
        if check.status == "current" and release.digest is not None:
            with self._storage.connect() as db:
                index = self._storage.attach(db)
                with storage.transaction(db, index=index):
                    latest = storage.find(db, source_id)
                    if latest is None or latest.token != current.token:
                        raise DictionaryError(
                            ErrorKind.CONFLICT, "Источник изменился во время операции.", source_id
                        )
                    result = self._unchanged(db, latest, operation)
            return UpdateResult(
                replace(check, external_revision=result.installation.archive.index.revision), result
            )
        result = self._download(
            current.installation.source,
            release,
            current,
            operation,
            allow_change=True,
            replace_same_revision=replace_same_revision,
        )
        return UpdateResult(
            replace(check, external_revision=result.installation.archive.index.revision), result
        )

    def _update_jmdict(
        self, current: storage.Stored, replace_same_revision: bool, operation: Operation
    ) -> UpdateResult:
        with self._remote_jmdict(operation) as (stream, archive):
            check = self._jmdict_check(current.installation, archive)
            if check.status == "unknown" and not (
                replace_same_revision and check.external_revision == check.installed_revision
            ):
                return UpdateResult(check, None)
            result = self._publish(
                stream,
                archive,
                current.installation.source,
                current.token,
                publication=None,
                allow_change=True,
                operation=operation,
            )
            return UpdateResult(check, result)


def _digest(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _SHA.fullmatch(value.removeprefix("sha256:")):
        raise _mismatch("Некорректный опубликованный SHA-256.")
    return value.removeprefix("sha256:").lower()


def _newer_revision(current: str, latest: str) -> bool:
    # Yomitan сравнивает равноразмерные числовые версии по компонентам, остальные как строки JS.
    numeric = r"\d+(?:\.\d+)*"
    if current.count(".") == latest.count(".") and all(
        re.fullmatch(numeric, value, re.ASCII) for value in (current, latest)
    ):
        left, right = (
            tuple((len(part), part) for part in (token.lstrip("0") for token in value.split(".")))
            for value in (current, latest)
        )
        return left < right
    return current.encode("utf-16-be") < latest.encode("utf-16-be")


def _github_release(source: Source, document: object) -> _Release:
    if (
        not isinstance(document, dict)
        or document.get("draft") is not False
        or (document.get("prerelease") is not False)
    ):
        raise _mismatch("GitHub не вернул стабильную публикацию.")
    publication, assets = document.get("tag_name"), document.get("assets")
    if not isinstance(publication, str) or not publication or not isinstance(assets, list):
        raise _mismatch("У публикации GitHub отсутствует версия или список файлов.")
    matched = [
        asset for asset in assets if isinstance(asset, dict) and asset.get("name") == source.asset
    ]
    if len(matched) != 1:
        raise _mismatch("Публикация не содержит ровно один ожидаемый ZIP.")
    asset = matched[0]
    download = asset.get("browser_download_url")
    expected = f"{_KANJIUM_DOWNLOAD_ROOT}{publication}/{source.asset}"
    if download != expected or not isinstance(download, str):
        raise _mismatch("ZIP опубликован по неожиданному адресу.")
    validate_url(download)
    digest = _digest(asset.get("digest"))
    revision = None
    if publication == _KANJIUM_INITIAL[0]:
        revision, pinned = _KANJIUM_INITIAL[1:]
        if digest is not None and digest != pinned:
            raise DictionaryError(ErrorKind.INTEGRITY, "SHA-256 Kanjium расходится с проверенным.")
        digest = pinned
    return _Release(download, revision, publication, digest)


def _validated_drafts(drafts: Iterable[user.UserEntry]) -> tuple[user.UserEntry, ...]:
    try:
        return tuple(user.validated(**asdict(draft)) for draft in drafts)
    except ValueError as error:
        raise DictionaryError(ErrorKind.INVALID_INPUT, str(error)) from error


def _merge_user_entries(
    entries: tuple[user.UserEntry, ...],
    additions: tuple[user.UserEntry, ...],
    previous: user.UserEntry | None,
    replacements: frozenset[tuple[str, ...]],
    expected: tuple[storage.Stored | None, tuple[user.UserEntry, ...]] | None,
    *,
    allow_legacy_duplicates: bool = False,
) -> list[user.UserEntry]:
    if replacements and (expected is None or previous is not None):
        raise DictionaryError(ErrorKind.CONFLICT, "Для замены нужен исходный снимок.")
    replaceable = {user.stored_key(item) for item in entries}
    if not replacements <= replaceable:
        raise DictionaryError(ErrorKind.CONFLICT, "Замена не соответствует снимку.")
    merged = [item for item in entries if user.stored_key(item) not in replacements]
    previous_key = previous.key if previous is not None else None
    if previous is not None:
        matches = [index for index, item in enumerate(merged) if item == previous]
        if len(matches) != 1:
            raise DictionaryError(ErrorKind.CONFLICT, "Редактируемая запись изменилась.")
        del merged[matches[0]]
    keys = {item.key for item in merged}
    for entry in additions:
        if entry.key in keys and not allow_legacy_duplicates and entry.key != previous_key:
            raise DictionaryError(ErrorKind.CONFLICT, "Такая пара уже есть в словаре.")
        merged.append(entry)
        keys.add(entry.key)
    try:
        user.check_accents(tuple(merged))
    except ValueError as error:
        raise DictionaryError(ErrorKind.CONFLICT, str(error)) from error
    if len({user.stored_key(item) for item in merged}) != len(merged):
        raise DictionaryError(ErrorKind.CONFLICT, "Такая пара уже есть в словаре.")
    return merged
