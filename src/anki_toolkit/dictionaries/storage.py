"""Транзакционное хранилище исходных ZIP и производного индекса SQLite."""

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryFile
from time import perf_counter_ns
from typing import IO, Any, Literal, cast

from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.core.errors import Message
from anki_toolkit.core.text import normalize_kana_width, reading_key, term_key, term_pattern
from anki_toolkit.modules.pitch_accent.tones import ContourSemantics

from .archive import CHUNK, MAX_ARCHIVE, Record, parse_stored_pitch, read_json
from .lexical import LexicalEntry, ReadingFacts, ReadingLookup, facts, spelling_keys
from .model import (
    SOURCE_ID,
    ArchiveIndex,
    ArchiveReport,
    DictionaryError,
    ErrorKind,
    Installation,
    LookupResult,
    Match,
    Operation,
    Source,
    Statistics,
    Tag,
)
from .user import SOURCE as USER_SOURCE

SCHEMA_VERSION = 1
_INDEX_VERSION = 4
_COMPATIBLE_INDEX_VERSION = 3
BUSY_TIMEOUT = 2.0
ARCHIVES_NAME = "archives.sqlite3"
INDEX_NAME = "index.sqlite3"
_APPLICATION_ID = 0x414E4B49
_INDEX_PATH = re.compile(r"index(?:-[a-f0-9]{32})?\.sqlite3")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_ARCHIVES_SCHEMA = (
    """CREATE TABLE settings (
         singleton INTEGER PRIMARY KEY CHECK (singleton = 1), index_file TEXT NOT NULL
       )""",
    f"INSERT INTO settings VALUES (1, '{INDEX_NAME}')",
    """CREATE TABLE sources (
         key INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, token TEXT NOT NULL,
         priority INTEGER NOT NULL, manifest TEXT NOT NULL
       )""",
    """CREATE TABLE archives (
         source INTEGER PRIMARY KEY REFERENCES sources(key) ON DELETE CASCADE,
         data BLOB NOT NULL, sha256 TEXT NOT NULL
       )""",
    "CREATE INDEX archive_hashes ON archives(sha256)",
)
_INDEX_SCHEMA = (
    """CREATE TABLE indexed.sources (
         id TEXT PRIMARY KEY, token TEXT NOT NULL
       ) WITHOUT ROWID""",
    """CREATE TABLE indexed.entries (
         id INTEGER PRIMARY KEY, source TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
         ordinal INTEGER NOT NULL, term TEXT NOT NULL, reading TEXT NOT NULL,
         term_key TEXT NOT NULL, reading_key TEXT NOT NULL, UNIQUE (source, ordinal)
       )""",
    """CREATE INDEX indexed.lookup_pair ON entries(term_key, reading_key)""",
    """CREATE TABLE indexed.variants (
         entry INTEGER NOT NULL REFERENCES entries(id) ON DELETE CASCADE,
         ordinal INTEGER NOT NULL, pitch TEXT NOT NULL, PRIMARY KEY (entry, ordinal)
       ) WITHOUT ROWID""",
)
_FREQUENCY_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS indexed.frequencies (
        id INTEGER PRIMARY KEY, source TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, document TEXT NOT NULL, UNIQUE(source, ordinal))""",
    """CREATE TABLE IF NOT EXISTS indexed.frequency_keys (
        entry INTEGER NOT NULL REFERENCES frequencies(id) ON DELETE CASCADE,
        key TEXT NOT NULL, PRIMARY KEY(entry, key)) WITHOUT ROWID""",
    "CREATE INDEX IF NOT EXISTS indexed.frequency_lookup ON frequency_keys(key)",
)
_LEXICAL_SCHEMA = (
    """CREATE TABLE indexed.lexical_entries (
         id INTEGER PRIMARY KEY, source TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
         ordinal INTEGER NOT NULL, document TEXT NOT NULL,
         qualified INTEGER NOT NULL CHECK (qualified IN (0, 1)), UNIQUE (source, ordinal)
       )""",
    """CREATE TABLE indexed.lexical_keys (
         term TEXT NOT NULL,
         entry INTEGER NOT NULL REFERENCES lexical_entries(id) ON DELETE CASCADE,
         PRIMARY KEY (term, entry)
       ) WITHOUT ROWID""",
    """CREATE INDEX indexed.lexical_entry_keys ON lexical_keys(entry)""",
)


@dataclass(frozen=True, slots=True)
class _SchemaQueries:
    user_version: str
    application_id: str
    has_objects: str
    set_application_id: str
    set_user_version: str
    journal_mode: str
    set_synchronous: str


type _SchemaName = Literal["main", "indexed"]

_SCHEMA_QUERIES: dict[_SchemaName, _SchemaQueries] = {
    "main": _SchemaQueries(
        user_version="PRAGMA main.user_version",
        application_id="PRAGMA main.application_id",
        has_objects="SELECT 1 FROM main.sqlite_schema LIMIT 1",
        set_application_id=f"PRAGMA main.application_id = {_APPLICATION_ID}",
        set_user_version=f"PRAGMA main.user_version = {SCHEMA_VERSION}",
        journal_mode="PRAGMA main.journal_mode",
        set_synchronous="PRAGMA main.synchronous = EXTRA",
    ),
    "indexed": _SchemaQueries(
        user_version="PRAGMA indexed.user_version",
        application_id="PRAGMA indexed.application_id",
        has_objects="SELECT 1 FROM indexed.sqlite_schema LIMIT 1",
        set_application_id=f"PRAGMA indexed.application_id = {_APPLICATION_ID}",
        set_user_version=f"PRAGMA indexed.user_version = {_COMPATIBLE_INDEX_VERSION}",
        journal_mode="PRAGMA indexed.journal_mode",
        set_synchronous="PRAGMA indexed.synchronous = EXTRA",
    ),
}


def failure(error: sqlite3.Error) -> DictionaryError:
    # Текст SQLite англоязычен: причина остаётся в цепочке исключений, а сообщение — русское.
    code = getattr(error, "sqlite_errorcode", sqlite3.SQLITE_ERROR) & 0xFF
    if code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return DictionaryError(ErrorKind.BUSY, "Словарное хранилище занято.")
    if code in {
        sqlite3.SQLITE_CORRUPT,
        sqlite3.SQLITE_NOTADB,
        sqlite3.SQLITE_ERROR,
        sqlite3.SQLITE_CONSTRAINT,
    }:
        return DictionaryError(ErrorKind.STORAGE_CORRUPT, "Нарушена целостность SQLite.")
    return DictionaryError(ErrorKind.STORAGE_UNAVAILABLE, "Хранилище SQLite недоступно.")


def _missing(path: Path) -> bool:
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError as error:
        raise DictionaryError(
            ErrorKind.STORAGE_UNAVAILABLE, "Не удалось открыть хранилище.", str(path)
        ) from error
    return False


def _check_schema(
    db: sqlite3.Connection,
    schema: _SchemaName,
    initial: tuple[str, ...] = (),
    *,
    write: bool = False,
) -> None:
    queries = _SCHEMA_QUERIES[schema]
    version = db.execute(queries.user_version).fetchone()[0]
    application = db.execute(queries.application_id).fetchone()[0]
    if (
        version == 0
        and application == 0
        and (initial or schema == "indexed")
        and not db.execute(queries.has_objects).fetchone()
    ):
        _initialize_schema(db, schema, initial)
        return
    if (
        schema == "indexed"
        and application == _APPLICATION_ID
        and _accept_indexed_schema(db, version, write)
    ):
        return
    expected = _INDEX_VERSION if schema == "indexed" else SCHEMA_VERSION
    if version != expected or application != _APPLICATION_ID:
        raise DictionaryError(
            ErrorKind.SCHEMA_UNSUPPORTED,
            Message(
                "Неподдерживаемая схема SQLite ({schema}, версия {version}).",
                {"schema": schema, "version": version},
            ),
        )


def _accept_indexed_schema(db: sqlite3.Connection, version: int, write: bool) -> bool:
    if version == 2:
        raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Требуется перестроить поисковый индекс.")
    if version == 1:
        if write:
            _upgrade_legacy_index(db)
        return True
    return version in (_COMPATIBLE_INDEX_VERSION, _INDEX_VERSION)


def _initialize_schema(
    db: sqlite3.Connection, schema: _SchemaName, initial: tuple[str, ...]
) -> None:
    queries = _SCHEMA_QUERIES[schema]
    if not initial:
        raise DictionaryError(ErrorKind.STORAGE_CORRUPT, "Файл индекса пуст или повреждён.")
    for statement in initial:
        db.execute(statement)
    db.execute(queries.set_application_id)
    db.execute(queries.set_user_version)


def _upgrade_legacy_index(db: sqlite3.Connection) -> None:
    for statement in _LEXICAL_SCHEMA:
        db.execute(statement)
    db.create_function("normalized_term", 1, term_key, deterministic=True)
    db.execute("UPDATE indexed.entries SET term_key = normalized_term(term_key)")
    db.execute(_SCHEMA_QUERIES["indexed"].set_user_version)


def activate_frequency_index(db: sqlite3.Connection) -> None:
    """Перевести индекс на версию 4 перед записью частотных данных."""
    for statement in _FREQUENCY_SCHEMA:
        db.execute(statement)
    db.execute(f"PRAGMA indexed.user_version = {_INDEX_VERSION}")


def downgrade_frequency_index(db: sqlite3.Connection) -> None:
    """Вернуть совместимую версию 3, если частотных данных и источников не осталось."""
    if (
        db.execute(
            "SELECT 1 FROM indexed.sqlite_schema WHERE type = 'table' AND name = 'frequencies'"
        ).fetchone()
        is None
        or db.execute("SELECT 1 FROM indexed.frequencies LIMIT 1").fetchone() is not None
        or db.execute(
            "SELECT 1 FROM main.sources WHERE json_valid(manifest) "
            "AND json_extract(manifest, '$.source.format') IN ('ninjal', 'tatoeba') LIMIT 1"
        ).fetchone()
        is not None
    ):
        return
    db.execute(_SCHEMA_QUERIES["indexed"].set_user_version)


def _ensure_archive_hashes(db: sqlite3.Connection) -> None:
    if (
        db.execute(
            "SELECT 1 FROM main.sqlite_schema WHERE type = 'index' AND name = 'archive_hashes'"
        ).fetchone()
        is None
    ):
        try:
            with transaction(db, write=True):
                db.execute("CREATE INDEX IF NOT EXISTS main.archive_hashes ON archives(sha256)")
        except sqlite3.Error as error:
            if (getattr(error, "sqlite_errorcode", 0) & 0xFF) != sqlite3.SQLITE_READONLY:
                raise


def _rollback_journal(db: sqlite3.Connection, schema: _SchemaName) -> None:
    queries = _SCHEMA_QUERIES[schema]
    mode = db.execute(queries.journal_mode).fetchone()[0]
    if mode != "delete":
        raise DictionaryError(
            ErrorKind.SCHEMA_UNSUPPORTED,
            Message("Для {schema} требуется журнал отката в режиме DELETE.", {"schema": schema}),
        )
    db.execute(queries.set_synchronous)


class Storage:
    def __init__(self, path: Path | None) -> None:
        self.path = path

    def file_state(self, name: str) -> tuple[int, int, int, int, int] | None:
        if self.path is None:
            return None
        try:
            stat = (self.path / name).stat()
        except FileNotFoundError:
            return None
        except OSError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE, "Не удалось определить состояние индекса."
            ) from error
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    @contextmanager
    def connect(
        self, *, create: bool = False, timeout: float = BUSY_TIMEOUT
    ) -> Iterator[sqlite3.Connection]:
        path = self.path
        if path is None:
            raise DictionaryError(ErrorKind.NOT_CONFIGURED, "Задайте dictionaries.data_dir.")
        if not path.is_absolute():
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Каталог данных должен быть абсолютным.")
        archives = path / ARCHIVES_NAME
        try:
            if create:
                path.mkdir(parents=True, exist_ok=True)
            elif _missing(archives):
                raise DictionaryError(ErrorKind.STORAGE_MISSING, "Хранилище ещё не создано.")
            mode = "rwc" if create else "rw"
            connection = sqlite3.connect(
                f"{archives.as_uri()}?mode={mode}",
                uri=True,
                timeout=timeout,
                autocommit=True,
            )
            with closing(connection) as db:
                if trace := active_trace.get():
                    db.set_trace_callback(
                        lambda sql: trace.event(
                            "sql", "statement", sql.split()[0], text=sql if trace.detailed else None
                        )
                    )
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("PRAGMA trusted_schema = OFF")
                _rollback_journal(db, "main")
                if create:
                    with transaction(db, write=True):
                        _check_schema(db, "main", _ARCHIVES_SCHEMA)
                else:
                    _check_schema(db, "main")
                    _ensure_archive_hashes(db)
                yield db
        except sqlite3.Error as error:
            raise failure(error) from error
        except OSError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE, "Не удалось открыть каталог данных.", str(path)
            ) from error

    def attach(
        self, db: sqlite3.Connection, *, create: bool = False, name: str | None = None
    ) -> str:
        assert self.path is not None
        name = index_name(db) if name is None else name
        path = self.path / name
        if not create and _missing(path):
            raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Файл поискового индекса отсутствует.")
        mode = "rwc" if create else "rw"
        try:
            db.execute("ATTACH DATABASE ? AS indexed", (f"{path.as_uri()}?mode={mode}",))
            _rollback_journal(db, "indexed")
        except sqlite3.Error as error:
            raise failure(error) from error
        return name

    def attach_replacement(self, db: sqlite3.Connection, previous: str) -> str:
        # Повторные попытки используют один файл, а SQLite откатывает прерванную запись.
        candidate = sha256(previous.encode("ascii")).hexdigest()[:32]
        return self.attach(db, create=True, name=f"index-{candidate}.sqlite3")


def index_name(db: sqlite3.Connection) -> str:
    row = db.execute("SELECT index_file FROM main.settings WHERE singleton = 1").fetchone()
    if row is None or not isinstance(row[0], str) or not _INDEX_PATH.fullmatch(row[0]):
        raise DictionaryError(ErrorKind.METADATA_MISMATCH, "Некорректная ссылка на индекс.")
    return row[0]


@contextmanager
def transaction(
    db: sqlite3.Connection,
    *,
    write: bool = False,
    index: str | None = None,
    initialize_index: bool = False,
) -> Iterator[None]:

    trace = active_trace.get()
    start = perf_counter_ns() if trace else 0
    committed = False
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    except sqlite3.Error as error:
        if trace:
            trace.event(
                "sql",
                "begin",
                getattr(error, "sqlite_errorname", "error"),
                duration=perf_counter_ns() - start,
                unit="ns",
                boundary="begin",
            )
        raise
    try:
        if index is not None:
            if index_name(db) != index:
                raise DictionaryError(ErrorKind.CONFLICT, "Индекс изменился во время операции.")
            _check_schema(
                db,
                "indexed",
                _INDEX_SCHEMA + _LEXICAL_SCHEMA + _FREQUENCY_SCHEMA if initialize_index else (),
                write=write,
            )
        yield
        db.execute("COMMIT")
        committed = True
    finally:
        if db.in_transaction:
            db.execute("ROLLBACK")
        if trace:
            trace.event(
                "sql",
                "transaction",
                "commit" if committed else "rollback",
                duration=perf_counter_ns() - start,
                unit="ns",
                boundary="begin_to_end",
                write=write,
            )


def prepare_index(db: sqlite3.Connection) -> None:
    _check_schema(db, "indexed", _INDEX_SCHEMA + _LEXICAL_SCHEMA + _FREQUENCY_SCHEMA, write=True)


def json_text(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


@dataclass(frozen=True, slots=True)
class Stored:
    key: int
    token: str
    installation: Installation
    user_contours: ContourSemantics | None = None


def _user_contours(manifest: dict[str, Any], source: Source) -> ContourSemantics | None:
    semantics = manifest.get("user_contours", "unknown")
    if source.format == USER_SOURCE.format and source.id == USER_SOURCE.id:
        if semantics in ("current", "legacy", "unknown"):
            return semantics
        raise ValueError("Неизвестный формат пользовательских контуров.")
    if "user_contours" in manifest:
        raise ValueError("Семантика пользовательских контуров указана у другого источника.")
    return None


def _stored(row: sqlite3.Row) -> Stored:
    try:
        raw = row["manifest"]
        if not isinstance(raw, str):
            raise ValueError("метаданные должны быть текстом")
        manifest = read_json(raw.encode("utf-8"), "manifest")
        source = _source(manifest["source"])
        semantics = _user_contours(manifest, source)
        report = manifest["archive"]
        archive = ArchiveReport(
            _archive_index(report["index"]),
            report["sha256"],
            report["size"],
            report["unpacked_size"],
            report["members"],
            Statistics(**report["statistics"]),
            _tags(report["tag_definitions"]),
        )
        _check_report(archive)
        if source.format != archive.index.format:
            raise ValueError("форматы источника и архива расходятся")
        if source.id != row["id"]:
            raise ValueError("ID в метаданных не совпадает с ID источника")
        publication = manifest["publication"]
        if source.channel == "github_release":
            if not isinstance(publication, str) or not publication.strip():
                raise ValueError("некорректная публикация")
        elif publication is not None:
            raise ValueError("публикация указана для другого канала")
        imported_at, priority = manifest["imported_at"], row["priority"]
        if not isinstance(imported_at, str) or not imported_at.strip() or not _count(priority):
            raise ValueError("некорректная дата импорта или приоритет")
        origin_confirmed = manifest.get("origin_confirmed", False)
        if not isinstance(origin_confirmed, bool):
            raise ValueError("некорректный признак подтверждения происхождения")
        installation = Installation(
            source,
            archive,
            publication,
            imported_at,
            priority,
            "installed",
            origin_confirmed=origin_confirmed,
        )
    except (ValueError, KeyError, TypeError, DictionaryError) as error:
        raise DictionaryError(
            ErrorKind.METADATA_MISMATCH, "Повреждены сведения об установленном словаре.", row["id"]
        ) from error
    return Stored(row["key"], row["token"], installation, semantics)


def _source(value: Any) -> Source:
    """Проверить сохранённые сведения об источнике: типы, допустимые значения и канал."""
    if not isinstance(value, dict):
        raise ValueError("сведения об источнике не являются объектом")
    source = Source(**_source_fields(value))
    _validate_source(source, value)
    return source


def _source_fields(value: dict[str, Any]) -> dict[str, Any]:
    fields = {key: item for key, item in value.items() if key != "capability"}
    if "capabilities" in value:
        if not isinstance(value["capabilities"], list):
            raise ValueError("возможности источника должны быть списком")
        fields["capabilities"] = tuple(value["capabilities"])
    if fields.get("format") == "user" and fields.get("capabilities") == ("pitch", "readings"):
        fields["capabilities"] = USER_SOURCE.capabilities
    return fields


def _validate_source(source: Source, value: dict[str, Any]) -> None:
    if not _supported_format(source.format):
        raise ValueError("недопустимый формат источника")
    _check_capabilities(source, value)
    _check_source_strings(source)
    # Локальный источник не имеет канала обновления, остальные не могут без него работать.
    if (source.channel == "local") != (source.index_url is None):
        raise ValueError("канал источника и адрес индекса расходятся")
    if (source.channel == "github_release") != (source.asset is not None):
        raise ValueError("канал источника и файл публикации расходятся")


def _check_source_strings(source: Source) -> None:
    if not isinstance(source.id, str) or not SOURCE_ID.fullmatch(source.id):
        raise ValueError("некорректный ID источника")
    if not isinstance(source.title, str) or not source.title.strip():
        raise ValueError("некорректное название источника")
    for name in ("origin", "license", "index_url", "asset", "attribution"):
        if (item := getattr(source, name)) is not None and not isinstance(item, str):
            raise ValueError(f"некорректное поле {name}")


def _check_capabilities(source: Source, value: dict[str, Any]) -> None:
    expected_channels = {
        3: {"local", "yomitan", "github_release"},
        "jmdict": {"local", "edrdg"},
        "ninjal": {"local"},
        "tatoeba": {"local"},
        "user": {"local"},
    }
    expected_capabilities = {
        3: ("pitch",),
        "jmdict": ("readings", "meanings"),
        "ninjal": ("frequency",),
        "tatoeba": ("frequency",),
        "user": USER_SOURCE.capabilities,
    }
    if (
        source.channel not in expected_channels[source.format]
        or source.capabilities != expected_capabilities[source.format]
        or ("capability" in value and value["capability"] != source.capabilities[0])
    ):
        raise ValueError("формат источника не поддерживает указанный канал или возможность")


def _supported_format(value: object) -> bool:
    return (type(value) is int and value == 3) or value in ("jmdict", "user", "ninjal", "tatoeba")


def _archive_index(value: Any) -> ArchiveIndex:
    index = ArchiveIndex(**value)
    if not _supported_format(index.format) or not isinstance(index.updatable, bool):
        raise ValueError("некорректный формат или признак канала ZIP")
    if any(not isinstance(item, str) or not item.strip() for item in (index.title, index.revision)):
        raise ValueError("некорректное название или ревизия ZIP")
    for name in (
        "author",
        "url",
        "description",
        "attribution",
        "license",
        "index_url",
        "download_url",
    ):
        if (item := getattr(index, name)) is not None and not isinstance(item, str):
            raise ValueError(f"некорректное поле ZIP: {name}")
    return index


def _count(value: Any) -> bool:
    return type(value) is int and value >= 0


def _check_report(report: ArchiveReport) -> None:
    if not isinstance(report.sha256, str) or not _SHA256.fullmatch(report.sha256):
        raise ValueError("некорректный SHA-256")
    stats = report.statistics
    counts = (
        report.size,
        report.unpacked_size,
        report.members,
        stats.records_read,
        stats.records_imported,
        stats.variants,
        stats.tags,
    )
    if not all(map(_count, counts)) or not isinstance(stats.skipped, dict):
        raise ValueError("некорректная статистика ZIP")
    if not all(map(_count, stats.skipped.values())):
        raise ValueError("некорректное число пропущенных записей")


def _tags(value: Any) -> tuple[Tag, ...]:
    if not isinstance(value, list):
        raise ValueError("некорректный список тегов")
    tags: list[Tag] = []
    for tag in value:
        if not isinstance(tag, list):
            raise ValueError("некорректный тег")
        name, category, order, notes, score = tag
        if not all(isinstance(item, str) for item in (name, category, notes)) or not all(
            type(item) in {int, float} for item in (order, score)
        ):
            raise ValueError("некорректные поля тега")
        tags.append((name, category, order, notes, score))
    return tuple(tags)


def installations(db: sqlite3.Connection) -> tuple[Stored, ...]:
    return tuple(
        _stored(row) for row in db.execute("SELECT * FROM main.sources ORDER BY priority, id")
    )


def find(db: sqlite3.Connection, source_id: str) -> Stored | None:
    row = db.execute("SELECT * FROM main.sources WHERE id = ?", (source_id,)).fetchone()
    return None if row is None else _stored(row)


def require(db: sqlite3.Connection, source_id: str) -> Stored:
    if current := find(db, source_id):
        return current
    raise DictionaryError(ErrorKind.UNKNOWN_SOURCE, "Источник не установлен.", source_id)


def set_user_contours(db: sqlite3.Connection, current: Stored, semantics: ContourSemantics) -> None:
    db.execute(
        "UPDATE main.sources SET manifest = json_set(manifest, '$.user_contours', ?) WHERE key = ?",
        (semantics, current.key),
    )


def save(
    db: sqlite3.Connection,
    current: Stored | None,
    token: str,
    installation: Installation,
    stream: IO[bytes],
    operation: Operation,
) -> None:
    serialized = asdict(installation)
    serialized.pop("priority")
    serialized.pop("state")
    serialized.pop("issue")
    if installation.source.format == USER_SOURCE.format:
        serialized["user_contours"] = "current"
    manifest = json_text(serialized)
    if current is None:
        key = db.execute(
            "INSERT INTO main.sources(id, token, priority, manifest) VALUES (?, ?, ?, ?) "
            "RETURNING key",
            (installation.source.id, token, installation.priority, manifest),
        ).fetchone()[0]
    else:
        key = current.key
        db.execute(
            "UPDATE main.sources SET token = ?, manifest = ? WHERE key = ?", (token, manifest, key)
        )
    db.execute(
        "INSERT INTO main.archives(source, data, sha256) VALUES (?, zeroblob(?), ?) "
        "ON CONFLICT(source) DO UPDATE SET data = excluded.data, sha256 = excluded.sha256",
        (key, installation.archive.size, installation.archive.sha256),
    )
    with db.blobopen("archives", "data", key) as blob:
        stream.seek(0)
        while chunk := stream.read(CHUNK):
            operation.check()
            blob.write(chunk)


@contextmanager
def archive_copy(
    db: sqlite3.Connection, source: Stored, operation: Operation
) -> Iterator[IO[bytes]]:
    try:
        row = db.execute(
            "SELECT sha256 FROM main.archives WHERE source = ?", (source.key,)
        ).fetchone()
        if row is None:
            raise DictionaryError(
                ErrorKind.ARCHIVE_MISSING,
                "Исходный ZIP отсутствует.",
                source.installation.source.id,
            )
        if row[0] != source.installation.archive.sha256:
            raise DictionaryError(
                ErrorKind.METADATA_MISMATCH,
                "SHA-256 архива и метаданных расходятся.",
                source.installation.source.id,
            )
        with TemporaryFile("w+b") as output:
            with db.blobopen("archives", "data", source.key, readonly=True) as blob:
                if len(blob) > MAX_ARCHIVE:
                    raise DictionaryError(
                        ErrorKind.ARCHIVE_CORRUPT, "Размер исходного ZIP превышен."
                    )
                while chunk := blob.read(CHUNK):
                    operation.check()
                    output.write(chunk)
            yield output
    except OSError as error:
        raise DictionaryError(
            ErrorKind.STORAGE_UNAVAILABLE, "Не удалось подготовить копию исходного ZIP."
        ) from error


def priorities(db: sqlite3.Connection, ids: tuple[str, ...]) -> None:
    installed = {row[0] for row in db.execute("SELECT id FROM main.sources")}
    if len(set(ids)) != len(ids) or set(ids) != installed:
        raise DictionaryError(
            ErrorKind.INVALID_INPUT, "Укажите каждый установленный ID ровно один раз."
        )
    db.executemany("UPDATE main.sources SET priority = ? WHERE id = ?", enumerate(ids))


def keys(term: str, reading: str) -> tuple[str, str]:
    return term_key(term), reading_key(reading)


def legacy_keys(term: str, reading: str) -> tuple[str, str]:
    return normalize_kana_width(term), reading_key(reading)


def index_version(db: sqlite3.Connection) -> int:
    return db.execute("PRAGMA indexed.user_version").fetchone()[0]


class _TermCondition(StrEnum):
    EXACT = "e.term_key = ?"
    PATTERN = "e.term_key GLOB ?"
    NORMALIZED = "normalized_term(e.term_key) = ?"


def _term_search(db: sqlite3.Connection, term: str, version: int) -> tuple[_TermCondition, str]:
    """Вернуть условие точного поиска для ключей соответствующей схемы."""
    if version >= 3 or not any(c.isascii() and c.isalpha() for c in term):
        return _TermCondition.EXACT, term
    pattern = term_pattern(term, limit=db.getlimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH))
    if pattern is not None:
        return _TermCondition.PATTERN, pattern
    db.create_function("normalized_term", 1, term_key, deterministic=True)
    return _TermCondition.NORMALIZED, term


def mark_source(db: sqlite3.Connection, source_id: str, token: str) -> None:
    db.execute("DELETE FROM indexed.sources WHERE id = ?", (source_id,))
    db.execute("INSERT INTO indexed.sources VALUES (?, ?)", (source_id, token))


class IndexWriter:
    def __init__(self, db: sqlite3.Connection, source_id: str, token: str) -> None:
        self.db = db
        self.source_id = source_id
        self.ordinal = 0
        mark_source(db, source_id, token)

    def add(self, record: Record) -> None:
        term, reading, pitches = record
        entry = self.db.execute(
            "INSERT INTO indexed.entries(source, ordinal, term, reading, term_key, reading_key) "
            "VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
            (self.source_id, self.ordinal, term, reading, *keys(term, reading)),
        ).fetchone()[0]
        self.db.executemany(
            "INSERT INTO indexed.variants VALUES (?, ?, ?)",
            ((entry, order, json_text(pitch)) for order, pitch in enumerate(pitches)),
        )
        self.ordinal += 1

    def add_frequency(self, document: str, keys: tuple[str, ...]) -> None:
        cursor = self.db.execute(
            "INSERT INTO indexed.frequencies(source, ordinal, document) VALUES (?, ?, ?)",
            (self.source_id, self.ordinal, document),
        )
        self.db.executemany(
            "INSERT INTO indexed.frequency_keys VALUES (?, ?)",
            ((cursor.lastrowid, key) for key in keys),
        )
        self.ordinal += 1

    def add_lexical(self, record: LexicalEntry) -> None:
        cursor = self.db.execute(
            "INSERT INTO indexed.lexical_entries(source, ordinal, document, qualified) "
            "VALUES (?, ?, ?, 1)",
            (self.source_id, self.ordinal, json_text(record)),
        )
        self.db.executemany(
            "INSERT INTO indexed.lexical_keys VALUES (?, ?)",
            ((term, cursor.lastrowid) for term in spelling_keys(record)),
        )
        self.ordinal += 1


def markers(db: sqlite3.Connection) -> dict[str, str]:
    return dict(db.execute("SELECT id, token FROM indexed.sources"))


def check_index(db: sqlite3.Connection) -> None:
    """Единая проверка целостности активного индекса: страницы и внешние ключи."""
    if (
        db.execute("PRAGMA indexed.integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA indexed.foreign_key_check").fetchone() is not None
    ):
        raise DictionaryError(
            ErrorKind.STORAGE_CORRUPT, "Проверка целостности индекса не пройдена."
        )


def check_markers(db: sqlite3.Connection) -> None:
    """Сверка маркеров в обе стороны: индекс не должен удерживать удалённые источники."""
    installed = dict(db.execute("SELECT id, token FROM main.sources"))
    indexed = markers(db)
    if trace := active_trace.get():
        trace.event(
            "dictionary",
            "markers",
            "match" if indexed == installed else "conflict",
            generation=sha256(repr(sorted(installed.items())).encode()).hexdigest(),
            sources=len(installed),
            tokens=installed if trace.detailed else None,
        )
    if any(indexed.get(source_id) != token for source_id, token in installed.items()) or set(
        indexed
    ) != set(installed):
        raise DictionaryError(
            ErrorKind.INDEX_MISMATCH, "Индекс активного хранилища расходится с источниками."
        )


def verify_index(db: sqlite3.Connection, source: Stored) -> None:
    check_index(db)
    source_id = source.installation.source.id
    if markers(db).get(source_id) != source.token:
        raise DictionaryError(
            ErrorKind.INDEX_MISMATCH, "Индекс относится к другой ревизии.", source_id
        )


def pitch_rows(db: sqlite3.Connection, source_id: str) -> sqlite3.Cursor:
    return db.execute(
        """SELECT e.ordinal, e.term, e.reading, e.term_key, e.reading_key, v.ordinal, v.pitch
           FROM indexed.entries e LEFT JOIN indexed.variants v ON v.entry = e.id
           WHERE e.source = ? ORDER BY e.ordinal, v.ordinal""",
        (source_id,),
    )


def frequency_rows(db: sqlite3.Connection, source_id: str) -> sqlite3.Cursor:
    return db.execute(
        """SELECT e.ordinal, e.document FROM indexed.frequencies e
           WHERE e.source = ? ORDER BY e.ordinal""",
        (source_id,),
    )


def frequency_keys(db: sqlite3.Connection, source_id: str) -> sqlite3.Cursor:
    return db.execute(
        """SELECT e.ordinal, k.key FROM indexed.frequency_keys k
           JOIN indexed.frequencies e ON e.id = k.entry
           WHERE e.source = ? ORDER BY e.ordinal, k.key""",
        (source_id,),
    )


def frequency_documents(db: sqlite3.Connection, source_id: str, key: str) -> Iterator[str]:
    rows = db.execute(
        """SELECT e.document FROM indexed.frequency_keys k INDEXED BY frequency_lookup
           JOIN indexed.frequencies e ON e.id = k.entry
           WHERE k.key = ? AND e.source = ? ORDER BY k.entry""",
        (key, source_id),
    )
    for row in rows:
        yield row[0]


def lexical_rows(db: sqlite3.Connection, source_id: str) -> sqlite3.Cursor:
    return db.execute(
        """SELECT e.ordinal, e.document, k.term, e.qualified
           FROM indexed.lexical_entries e LEFT JOIN indexed.lexical_keys k ON k.entry = e.id
           WHERE e.source = ? ORDER BY e.ordinal, k.term""",
        (source_id,),
    )


LOOKUP_SQL = """SELECT e.term, e.reading, v.pitch, s.id, s.manifest, s.priority,
                       e.ordinal, v.ordinal
                FROM indexed.entries e
                LEFT JOIN indexed.variants v ON v.entry = e.id
                JOIN indexed.sources i ON i.id = e.source
                JOIN main.sources s ON s.id = i.id AND s.token = i.token
                WHERE {term_clause} AND e.reading_key = ?
                ORDER BY CASE WHEN s.id = ? AND json_valid(s.manifest)
                              THEN json_extract(s.manifest, '$.source.format') IS NOT ?
                              ELSE 1 END, s.priority, s.id, e.ordinal, v.ordinal"""

_TERM_EXISTS_SQL = """SELECT 1 FROM indexed.entries e JOIN main.sources s ON s.id = e.source
                      WHERE {term_clause} LIMIT 1"""

_PITCH_READINGS_SQL = """SELECT e.source, e.reading, COUNT(v.entry) AS variants
                        FROM indexed.entries e
                        LEFT JOIN indexed.variants v ON v.entry = e.id
                        JOIN main.sources s ON s.id = e.source
                        WHERE {term_clause}
                        GROUP BY e.source, e.reading
                        ORDER BY s.priority, s.id, MIN(e.ordinal)"""

# Условия задаются кодом для разных версий индекса. Значения поиска передаются отдельно.
_TERM_QUERIES = {
    clause: (
        LOOKUP_SQL.format(term_clause=clause),
        _TERM_EXISTS_SQL.format(term_clause=clause),
        _PITCH_READINGS_SQL.format(term_clause=clause),
    )
    for clause in _TermCondition
}


def _query(db: sqlite3.Connection, sql: str, values: tuple[object, ...]) -> sqlite3.Cursor:
    trace = active_trace.get()
    if not trace:
        return db.execute(sql, values)

    try:
        plan = [row[3] for row in db.execute("EXPLAIN QUERY PLAN " + sql, values)]
    except sqlite3.Error:
        plan = None
    trace.event(
        "sql", "plan", "ok" if plan else "unavailable", sqlite=sqlite3.sqlite_version, plan=plan
    )
    start = perf_counter_ns()
    try:
        result = db.execute(sql, values)
    except sqlite3.Error as error:
        trace.event(
            "sql",
            "execute",
            getattr(error, "sqlite_errorname", "error"),
            duration=perf_counter_ns() - start,
            unit="ns",
            boundary="execute",
        )
        raise
    trace.event("sql", "execute", duration=perf_counter_ns() - start, unit="ns", boundary="execute")
    return result


def _match_source(manifest: str, source_id: str) -> tuple[str, ContourSemantics | None]:
    document = json.loads(manifest)
    index = document["archive"]["index"]
    revision = index["revision"]
    if not isinstance(revision, str) or not revision.strip():
        raise ValueError("Некорректная ревизия словаря.")
    revision.encode("utf-8")
    source = _source(document["source"])
    if source.id != source_id or source.format != index["format"]:
        raise ValueError("Формат или ID источника расходится с манифестом.")
    return revision, _user_contours(document, source)


def lookup(db: sqlite3.Connection, term_key: str, reading_key: str) -> LookupResult:
    # Обе стороны: и отсутствующий маркер источника, и лишний маркер удалённого.
    check_markers(db)
    # Манифест разбирается один раз на источник: строк вариантов у него может быть много.
    sources: dict[str, tuple[str, ContourSemantics | None]] = {}
    matches: list[Match] = []
    condition, search_term = _term_search(db, term_key, index_version(db))
    match_query, exists_query, _ = _TERM_QUERIES[condition]
    try:
        for term, reading, pitch, source_id, manifest, priority, ordinal, variant in _query(
            db,
            match_query,
            (search_term, reading_key, USER_SOURCE.id, USER_SOURCE.format),
        ):
            if pitch is None:
                raise DictionaryError(
                    ErrorKind.INDEX_MISMATCH, "У точной акцентной записи отсутствуют варианты."
                )
            if source_id not in sources:
                sources[source_id] = _match_source(manifest, source_id)
            revision, semantics = sources[source_id]
            matches.append(
                Match(
                    term,
                    reading,
                    parse_stored_pitch(pitch),
                    source_id,
                    revision,
                    priority,
                    ordinal,
                    variant,
                    semantics,
                )
            )
    except DictionaryError as error:
        if error.kind == ErrorKind.INDEX_MISMATCH:
            raise
        raise DictionaryError(ErrorKind.METADATA_MISMATCH, "Повреждены данные поиска.") from error
    except (ValueError, TypeError, KeyError, RecursionError) as error:
        raise DictionaryError(ErrorKind.METADATA_MISMATCH, "Повреждены данные поиска.") from error
    if matches:
        return LookupResult("match", tuple(matches))
    if _query(db, exists_query, (search_term,)).fetchone():
        return LookupResult("reading_mismatch")
    if not any(
        "pitch" in item.installation.source.capabilities
        and item.installation.archive.statistics.variants
        for item in installations(db)
    ):
        return LookupResult("no_dictionary")
    return LookupResult("not_found")


def _lexical_readings(
    db: sqlite3.Connection, term_key: str, sources: dict[str, str]
) -> Iterator[ReadingFacts]:
    for source_id, entry in lexical_matches(db, term_key):
        yield from facts(term_key, entry, source_id, sources[source_id])


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _valid_spelling(value: object) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("text"), str)
        and _strings(value.get("priorities"))
        and _strings(value.get("info"))
    )


def _valid_reading(value: object) -> bool:
    return (
        _valid_spelling(value)
        and isinstance(value, dict)
        and isinstance(value.get("only_kana"), bool)
        and _strings(value.get("spellings"))
    )


def _valid_gloss(value: object) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("text"), str)
        and isinstance(value.get("language"), str)
        and value.get("language") in {"eng", "jpn"}
        and "type" in value
        and (value.get("type") is None or isinstance(value.get("type"), str))
    )


def _valid_qualifiers(value: object) -> bool:
    return (
        isinstance(value, dict)
        and _strings(value.get("fields"))
        and _strings(value.get("notes"))
        and _strings(value.get("references"))
        and _strings(value.get("antonyms"))
    )


def _valid_sense(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    glosses = value.get("glosses")
    return (
        _strings(value.get("spellings"))
        and _strings(value.get("readings"))
        and _strings(value.get("misc"))
        and _strings(value.get("dialect"))
        and _strings(value.get("pos"))
        and isinstance(glosses, list)
        and all(_valid_gloss(item) for item in glosses)
        and ("qualifiers" not in value or _valid_qualifiers(value.get("qualifiers")))
    )


def _valid_lexical_entry(value: object) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("id"), str):
        return False
    spellings = value.get("spellings")
    readings = value.get("readings")
    senses = value.get("senses")
    if (
        not isinstance(spellings, list)
        or not isinstance(readings, list)
        or not isinstance(senses, list)
    ):
        return False
    return (
        all(_valid_spelling(item) for item in spellings)
        and all(_valid_reading(item) for item in readings)
        and all(_valid_sense(item) for item in senses)
    )


def lexical_matches(db: sqlite3.Connection, term_key: str) -> Iterator[tuple[str, LexicalEntry]]:
    rows = _query(
        db,
        """SELECT e.source, e.document FROM indexed.lexical_keys k
               JOIN indexed.lexical_entries e ON e.id = k.entry
               JOIN main.sources s ON s.id = e.source
               WHERE k.term = ?
               GROUP BY e.id ORDER BY s.priority, s.id, e.ordinal""",
        (term_key,),
    )
    for source_id, document in rows:
        try:
            entry = json.loads(document)
        except (ValueError, TypeError, RecursionError) as error:
            raise DictionaryError(
                ErrorKind.METADATA_MISMATCH, "Повреждены данные словаря."
            ) from error
        if not _valid_lexical_entry(entry):
            raise DictionaryError(ErrorKind.METADATA_MISMATCH, "Повреждены данные словаря.")
        yield source_id, cast(LexicalEntry, entry)


def lookup_readings(db: sqlite3.Connection, term_key: str) -> ReadingLookup:
    check_markers(db)
    installed = installations(db)
    sources = {
        item.installation.source.id: item.installation.archive.index.revision
        for item in installed
        if (
            "readings" in item.installation.source.capabilities
            and item.installation.archive.statistics.records_imported
        )
        or (
            "pitch" in item.installation.source.capabilities
            and item.installation.archive.statistics.variants
        )
    }
    if not sources:
        return ReadingLookup("no_dictionary")
    # Формат источника известен из манифеста: вычисление в SQL давало json_extract на строку.
    user_sources = {
        item.installation.source.id
        for item in installed
        if item.installation.source.format == "user"
    }
    source_order = {item.installation.source.id: order for order, item in enumerate(installed)}
    result: list[ReadingFacts] = []
    version = index_version(db)
    condition, search_term = _term_search(db, term_key, version)
    try:
        if version != 1:
            result.extend(_lexical_readings(db, term_key, sources))
        _, _, pitch_query = _TERM_QUERIES[condition]
        rows = _query(db, pitch_query, (search_term,))
        for source_id, reading, variants in rows:
            if not variants:
                raise DictionaryError(
                    ErrorKind.INDEX_MISMATCH,
                    "У точной акцентной записи отсутствуют варианты.",
                )
            result.append(
                ReadingFacts(
                    source_id,
                    sources[source_id],
                    reading,
                    origin="user" if source_id in user_sources else "pitch",
                )
            )
    except DictionaryError as error:
        if error.kind == ErrorKind.INDEX_MISMATCH:
            raise
        raise DictionaryError(ErrorKind.METADATA_MISMATCH, "Повреждены данные чтений.") from error
    except (ValueError, KeyError, TypeError, RecursionError, AttributeError) as error:
        raise DictionaryError(ErrorKind.METADATA_MISMATCH, "Повреждены данные чтений.") from error
    result.sort(key=lambda item: source_order[item.source_id])
    return ReadingLookup("found" if result else "not_found", tuple(result))
