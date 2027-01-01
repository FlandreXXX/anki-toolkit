"""Постоянные записи и подтверждённые соответствия запросов AivisSpeech."""

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from .models import Model

from . import runtime
from .transport import CANCELLED_MESSAGE, AudioError, canonical_endpoint

_INDEX = "index.sqlite"
_DELETE_CLIP = "DELETE FROM clips WHERE key=?"
_GENERATION = "generation"
_STALE = "stale"
_OWNERS = "owners"
_PENDING = "pending"
SCHEMA_VERSION = 1
_STALE_FAILURES = 0
_STALE_LOCK = threading.Lock()


def digest(*values: object) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, allow_nan=False).encode()).hexdigest()


def directory() -> Path:
    return runtime.root() / "cache"


def _wait_retry(cancel: Event | None) -> None:
    if cancel is not None:
        cancel.wait(0.05)
    else:
        time.sleep(0.05)


def _check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)


def _busy_error(exc: sqlite3.OperationalError) -> bool:
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _should_retry(exc: sqlite3.OperationalError, deadline: float) -> bool:
    return _busy_error(exc) and time.monotonic() < deadline


def _begin_immediate(folder: Path, deadline: float, cancel: Event | None) -> sqlite3.Connection:
    while True:
        _check_cancel(cancel)
        db = sqlite3.connect(folder / _INDEX, timeout=0.05)
        try:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            return db
        except sqlite3.OperationalError as exc:
            db.close()
            if not _should_retry(exc, deadline):
                raise
            _wait_retry(cancel)
        except BaseException:
            db.close()
            raise


@contextmanager
def transaction(
    timeout: float = 5.0, *, cancel: Event | None = None
) -> Iterator[sqlite3.Connection]:
    deadline = time.monotonic() + max(0.0, timeout)
    try:
        folder = directory()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        db = _begin_immediate(folder, deadline, cancel)
        with closing(db), db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise AudioError("cache", f"Неподдерживаемая версия схемы аудиокэша: {version}")
            db.execute("""CREATE TABLE IF NOT EXISTS bindings(
                request TEXT PRIMARY KEY, endpoint TEXT, configured TEXT, engine TEXT, model TEXT,
                version TEXT, speaker TEXT, style INTEGER, stamp TEXT, pronunciation TEXT,
                source TEXT, query TEXT, automatic TEXT, rules_version INTEGER)""")
            db.execute("""CREATE TABLE IF NOT EXISTS clips(
                key TEXT PRIMARY KEY, source TEXT, format TEXT, size INTEGER,
                checksum TEXT, used INTEGER, report TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS pins(
                owner TEXT, key TEXT, PRIMARY KEY(owner,key))""")
            db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            columns = {row[1] for row in db.execute("PRAGMA table_info(bindings)")}
            if "configured" not in columns:
                db.execute("ALTER TABLE bindings ADD COLUMN configured TEXT")
            if "automatic" not in columns:
                db.execute("ALTER TABLE bindings ADD COLUMN automatic TEXT")
            if "rules_version" not in columns:
                db.execute("ALTER TABLE bindings ADD COLUMN rules_version INTEGER")
            if version != SCHEMA_VERSION:
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            yield db
    except AudioError:
        raise
    except (sqlite3.Error, OSError) as exc:
        raise AudioError("cache", f"Ошибка аудиокэша: {exc}") from exc


def _mark_stale() -> None:
    try:
        folder = directory() / _STALE
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        (folder / uuid4().hex).write_text("", encoding="utf-8")
    except OSError:
        global _STALE_FAILURES
        with _STALE_LOCK:
            _STALE_FAILURES += 1
        with suppress(OSError):
            (directory() / _INDEX).unlink(missing_ok=True)


def _stale_failures() -> int:
    with _STALE_LOCK:
        return _STALE_FAILURES


def _ack_stale(count: int) -> None:
    global _STALE_FAILURES
    with _STALE_LOCK:
        _STALE_FAILURES = max(0, _STALE_FAILURES - count)


def _stale_tokens() -> list[str]:
    try:
        return [entry.name for entry in (directory() / _STALE).iterdir()]
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise AudioError("cache", f"Ошибка чтения маркеров устаревания: {exc}") from exc


def stale() -> bool:
    return _stale_failures() > 0 or bool(_stale_tokens())


def _clear_stale(tokens: list[str]) -> None:
    folder = directory() / _STALE
    for name in tokens:
        with suppress(OSError):
            (folder / name).unlink(missing_ok=True)


def _pending_names() -> list[str]:
    folder = directory() / _PENDING
    try:
        return sorted(
            entry.name
            for entry in folder.iterdir()
            if entry.is_file() and not entry.name.endswith(".part")
        )
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise AudioError("cache", f"Ошибка чтения отложенных наблюдений: {exc}") from exc


def _pending_observations() -> list[tuple[str, str, str, str]]:
    folder = directory() / _PENDING
    names = _pending_names()
    pending = []
    for name in names:
        try:
            data = json.loads((folder / name).read_text("utf-8"))
        except OSError as exc:
            raise AudioError("cache", f"Ошибка чтения отложенного наблюдения: {exc}") from exc
        except ValueError as exc:
            raise AudioError("cache", "Повреждён маркер наблюдения движка") from exc
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("endpoint"), str)
            or not isinstance(data.get("version"), str)
            or not isinstance(data.get("configured"), str)
        ):
            raise AudioError("cache", "Повреждён маркер наблюдения движка")
        pending.append((name, data["endpoint"], data["version"], data["configured"]))
    return pending


def _mark_pending_engine(endpoint: str, version: str, configured: str) -> None:
    temporary = None
    try:
        folder = directory() / _PENDING
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = f"{time.time_ns():020d}-{uuid4().hex}"
        payload = json.dumps({"endpoint": endpoint, "version": version, "configured": configured})
        temporary = folder / f"{name}.part"
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(folder / name)
    except OSError:
        _mark_stale()
    finally:
        if temporary is not None:
            with suppress(OSError):
                temporary.unlink(missing_ok=True)


def _clear_pending(names: list[str]) -> None:
    folder = directory() / _PENDING
    for name in names:
        with suppress(OSError):
            (folder / name).unlink(missing_ok=True)


def _optional(action: Callable[[], None]) -> None:
    try:
        action()
    except AudioError as exc:
        if exc.kind != "cache":
            raise
        _mark_stale()


def _meta_get(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def _meta_set(db: sqlite3.Connection, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def _generation(db: sqlite3.Connection) -> int:
    try:
        return int(_meta_get(db, _GENERATION) or 0)
    except ValueError:
        return 0


def _bump_generation(db: sqlite3.Connection) -> None:
    _meta_set(db, _GENERATION, str(_generation(db) + 1))


def generation(
    db: sqlite3.Connection | None = None,
    *,
    cancel: Event | None = None,
) -> int:
    if db is not None:
        return _generation(db)
    if not (directory() / _INDEX).exists():
        return 0
    with transaction(cancel=cancel) as db:
        return _generation(db)


def repair_stale(cancel: Event | None = None) -> None:
    failures = _stale_failures()
    tokens = _stale_tokens()
    pending = _pending_observations()
    if not tokens and not failures and not pending:
        return
    with transaction(cancel=cancel) as db:
        if tokens or failures:
            db.execute("DELETE FROM bindings")
            _bump_generation(db)
        for _, endpoint, version, configured in pending:
            _apply_engine(db, endpoint, version, configured)
    _ack_stale(failures)
    _clear_stale(tokens)
    _clear_pending([name for name, *_ in pending])


def invalidate(endpoint: str, model: str) -> None:
    endpoint = canonical_endpoint(endpoint)

    def apply() -> None:
        with transaction() as db:
            db.execute("DELETE FROM bindings WHERE endpoint=? AND model=?", (endpoint, model))
            _bump_generation(db)

    _optional(apply)


def _apply_engine(db: sqlite3.Connection, endpoint: str, version: str, configured: str) -> None:
    key = f"engine:{endpoint}"
    previous = _meta_get(db, key)
    deleted = db.execute(
        "DELETE FROM bindings WHERE endpoint=? AND engine<>?", (endpoint, version)
    ).rowcount
    moved = db.execute(
        "DELETE FROM bindings WHERE configured=? AND endpoint<>?", (configured, endpoint)
    ).rowcount
    if (previous is not None and previous != version) or deleted or moved:
        _bump_generation(db)
    _meta_set(db, key, version)


def observe_engine(
    endpoint: str,
    version: str,
    *,
    configured: str | None = None,
    timeout: float = 5.0,
    cancel: Event | None = None,
) -> None:
    alias = configured if configured is not None else endpoint
    endpoint = canonical_endpoint(endpoint, cancel=cancel)
    try:
        with transaction(timeout, cancel=cancel) as db:
            _apply_engine(db, endpoint, version, alias)
    except AudioError as exc:
        if exc.kind != "cache":
            raise
        _mark_pending_engine(endpoint, version, alias)


def _voices(catalog: dict[str, "Model"]) -> dict[int, list[tuple[str, str, str]]]:
    voices: dict[int, list[tuple[str, str, str]]] = {}
    for model in catalog.values():
        for speaker in model.speakers:
            for style in speaker["styles"]:
                if (
                    isinstance(style, dict)
                    and style.get("type") == "talk"
                    and type(style.get("id")) is int
                ):
                    voices.setdefault(style["id"], []).append(
                        (model.uuid, model.version, speaker["uuid"])
                    )
    return voices


def _model_marks(catalog: dict[str, "Model"]) -> dict[str, str]:
    marks = {}
    for uid, model in catalog.items():
        voices = sorted(
            (speaker["uuid"], style["id"])
            for speaker in model.speakers
            for style in speaker["styles"]
            if isinstance(style, dict)
            and style.get("type") == "talk"
            and type(style.get("id")) is int
        )
        marks[uid] = digest(model.version, voices)
    return marks


def _load_marks(raw: str | None) -> dict[str, str]:
    if raw is None:
        return {}
    try:
        loaded = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(loaded, dict):
        return {}
    return {name: value for name, value in loaded.items() if isinstance(value, str)}


def _models_changed(
    previous: dict[str, str], marks: dict[str, str], *, was_complete: bool, complete: bool
) -> bool:
    if was_complete and complete:
        return previous != marks
    if was_complete:
        return any(previous.get(uid) != mark for uid, mark in marks.items())
    return any(uid in previous and previous[uid] != mark for uid, mark in marks.items())


def _delete_stale_bindings(
    db: sqlite3.Connection,
    endpoint: str,
    voices: dict[int, list[tuple[str, str, str]]],
    catalog: dict[str, "Model"],
    *,
    complete: bool,
) -> int:
    deleted = 0
    rows = db.execute(
        "SELECT DISTINCT model,version,speaker,style FROM bindings WHERE endpoint=?",
        (endpoint,),
    )
    for uid, version, speaker, style in rows.fetchall():
        current = voices.get(style, [])
        if (complete or uid in catalog or current) and current != [(uid, version, speaker)]:
            deleted += db.execute(
                "DELETE FROM bindings WHERE endpoint=? AND style=?", (endpoint, style)
            ).rowcount
    return deleted


def observe_models(
    endpoint: str,
    catalog: dict[str, "Model"],
    *,
    complete: bool,
    cancel: Event | None = None,
) -> None:
    endpoint = canonical_endpoint(endpoint, cancel=cancel)
    voices = _voices(catalog)
    marks = _model_marks(catalog)

    def apply() -> None:
        with transaction(cancel=cancel) as db:
            key = f"models:{endpoint}"
            previous = _load_marks(_meta_get(db, key))
            was_complete = _meta_get(db, f"{key}:complete") == "1"
            changed = _models_changed(previous, marks, was_complete=was_complete, complete=complete)
            deleted = _delete_stale_bindings(db, endpoint, voices, catalog, complete=complete)
            if changed or deleted:
                _bump_generation(db)
            _meta_set(db, key, json.dumps(marks if complete else previous | marks, sort_keys=True))
            if complete:
                _meta_set(db, f"{key}:complete", "1")

    _optional(apply)


def _path(key: str, fmt: str) -> Path:
    if not re.fullmatch("[a-f0-9]{64}", key) or fmt not in ("mp3", "wav"):
        raise AudioError("cache", "Некорректное имя записи в индексе")
    return directory() / f"{key}.{fmt}"


def _try_lock(stream: Any) -> bool:
    try:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(stream: Any) -> None:
    stream.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _owner_path(owner: str) -> Path | None:
    if not re.fullmatch("[a-f0-9]{32}", owner):
        return None
    return directory() / _OWNERS / f"{owner}.lock"


def claim(owner: str) -> Any:
    path = _owner_path(owner)
    if path is None:
        raise AudioError("cache", "Некорректный идентификатор владельца кэша")
    folder = path.parent
    try:
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        stream = path.open("a+b")
    except OSError as exc:
        raise AudioError("cache", f"Ошибка защиты кэша: {exc}") from exc
    try:
        if stream.seek(0, 2) == 0:
            stream.write(b"0")
            stream.flush()
        if not _try_lock(stream):
            raise AudioError("cache", "Защита кэша уже занята")
    except OSError as exc:
        stream.close()
        raise AudioError("cache", f"Ошибка защиты кэша: {exc}") from exc
    except AudioError:
        stream.close()
        raise
    return stream


def release(owner: str, stream: Any) -> None:
    with suppress(OSError):
        _unlock(stream)
    with suppress(OSError):
        stream.close()
    path = _owner_path(owner)
    if path is not None:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def _owner_alive(owner: str) -> bool:
    path = _owner_path(owner)
    if path is None:
        return False
    try:
        stream = path.open("r+b")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        if stream.seek(0, 2) == 0:
            stream.write(b"0")
            stream.flush()
        if _try_lock(stream):
            _unlock(stream)
            return False
        return True
    except OSError:
        return True
    finally:
        with suppress(OSError):
            stream.close()


def _drop_claim(owner: str) -> None:
    path = _owner_path(owner)
    if path is not None:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def _active_owners() -> list[str]:
    folder = directory() / _OWNERS
    try:
        entries = list(folder.iterdir())
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise AudioError("cache", f"Ошибка проверки владельцев кэша: {exc}") from exc
    active = []
    for entry in entries:
        if entry.suffix != ".lock" or _owner_path(entry.stem) is None:
            continue
        if _owner_alive(entry.stem):
            active.append(entry.stem)
        else:
            _drop_claim(entry.stem)
    return active


def pin(db: sqlite3.Connection, owner: str, key: str) -> None:
    db.execute("INSERT OR IGNORE INTO pins(owner,key) VALUES (?,?)", (owner, key))


def lookup(db: sqlite3.Connection, key: str, owner: str) -> tuple[Path, dict[str, Any]] | None:
    row = db.execute("SELECT * FROM clips WHERE key=?", (key,)).fetchone()
    if not row:
        return None
    if row["format"] not in ("mp3", "wav"):
        db.execute(_DELETE_CLIP, (key,))
        return None
    path = _path(key, row["format"])
    try:
        report = json.loads(row["report"])
        valid = not path.is_symlink() and path.stat().st_size == row["size"]
        if valid:
            with path.open("rb") as stream:
                valid = hashlib.file_digest(stream, "sha256").hexdigest() == row["checksum"]
    except (FileNotFoundError, ValueError, TypeError):
        report = None
        valid = False
    if not valid or not isinstance(report, dict):
        path.unlink(missing_ok=True)
        db.execute(_DELETE_CLIP, (key,))
        return None
    db.execute("UPDATE clips SET used=? WHERE key IN (?,?)", (time.time_ns(), key, row["source"]))
    pin(db, owner, key)
    return path, report


def publish(
    db: sqlite3.Connection,
    key: str,
    source: str,
    fmt: str,
    data: bytes,
    report: dict[str, Any],
    owner: str,
) -> Path:
    if existing := lookup(db, key, owner):
        return existing[0]
    path = _path(key, fmt)
    temporary = path.with_suffix(".part")
    try:
        temporary.unlink(missing_ok=True)
        with temporary.open("xb") as stream:
            stream.write(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    db.execute(
        "INSERT OR REPLACE INTO clips VALUES (?,?,?,?,?,?,?)",
        (
            key,
            source,
            fmt,
            len(data),
            hashlib.sha256(data).hexdigest(),
            time.time_ns(),
            json.dumps(report),
        ),
    )
    pin(db, owner, key)
    return path


_PRUNE_BATCH = 32


def _remove_file(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        raise AudioError("cache", f"Ошибка аудиокэша: {exc}") from exc


def _prune_batch(limit: int, *, clear: bool, cancel: Event | None) -> list[tuple[str, str]]:
    _check_cancel(cancel)
    with transaction(cancel=cancel) as db:
        _, size, _, _ = _cache_totals(db)
        excess = size if clear else size - limit
        if excess <= 0:
            return []
        rows = db.execute(
            """SELECT key,format,size FROM clips
            WHERE key NOT IN (SELECT key FROM pins) ORDER BY used LIMIT ?""",
            (_PRUNE_BATCH,),
        ).fetchall()
        selected: list[tuple[str, str]] = []
        for key, fmt, size in rows:
            if excess <= 0:
                break
            db.execute(_DELETE_CLIP, (key,))
            selected.append((key, fmt))
            excess -= size
        if selected:
            db.execute("DELETE FROM bindings WHERE source NOT IN (SELECT source FROM clips)")
        return selected


def _prune(limit: int, *, clear: bool = False, cancel: Event | None = None) -> int:
    removed = 0
    while True:
        selected = _prune_batch(limit, clear=clear, cancel=cancel)
        if not selected:
            break
        removed += len(selected)
        # Строки фиксируются раньше файлов, чтобы откат не воскресил запись об удалённом файле.
        with transaction(cancel=cancel) as db:
            for key, fmt in selected:
                _check_cancel(cancel)
                if db.execute("SELECT 1 FROM clips WHERE key=?", (key,)).fetchone():
                    continue
                _remove_file(_path(key, fmt))
    return removed


def _cache_totals(db: sqlite3.Connection) -> tuple[int, int, int, int]:
    return db.execute(
        "SELECT count(*),coalesce(sum(size),0),count(*) FILTER(WHERE key=source),"
        "coalesce(sum(size) FILTER(WHERE key=source),0) FROM clips"
    ).fetchone()


def _drop_orphans(known: set[str], cancel: Event | None) -> None:
    for path in directory().iterdir():
        _check_cancel(cancel)
        if path.name not in known and re.fullmatch(r"[a-f0-9]{64}\.(part|wav|mp3)", path.name):
            _remove_file(path)


def _maintain(
    limit: int,
    *,
    prune: bool,
    clear: bool,
    reset_stale: bool,
    cancel: Event | None = None,
) -> dict[str, int]:
    _check_cancel(cancel)
    removed = 0
    if clear or prune:
        with transaction(cancel=cancel) as db:
            _check_cancel(cancel)
            for (owner,) in db.execute("SELECT DISTINCT owner FROM pins").fetchall():
                if not _owner_alive(owner):
                    db.execute("DELETE FROM pins WHERE owner=?", (owner,))
                    _drop_claim(owner)
        removed = _prune(limit, clear=clear, cancel=cancel)
    with transaction(cancel=cancel) as db:
        _check_cancel(cancel)
        if clear or prune:
            db.execute("DELETE FROM bindings WHERE source NOT IN (SELECT source FROM clips)")
            if clear and (reset_stale or stale()):
                db.execute("DELETE FROM bindings")
                _bump_generation(db)
            known = {f"{key}.{fmt}" for key, fmt in db.execute("SELECT key,format FROM clips")}
            _drop_orphans(known, cancel)
        count, size, raw, source_bytes = _cache_totals(db)
    return {
        "entries": count,
        "bytes": size,
        "sources": raw,
        "source_bytes": source_bytes,
        "limit": limit,
        "removed": removed,
    }


def _reset_corrupt(limit: int) -> dict[str, int]:
    if _active_owners():
        raise AudioError(
            "cache", "Активные очереди используют кэш; повторите очистку после их закрытия"
        )
    folder = directory()
    (folder / _INDEX).unlink(missing_ok=True)
    for path in folder.iterdir():
        if re.fullmatch(r"[a-f0-9]{64}\.(part|wav|mp3)", path.name):
            path.unlink(missing_ok=True)
    _clear_stale(_stale_tokens())
    return {"entries": 0, "bytes": 0, "sources": 0, "source_bytes": 0, "limit": limit, "removed": 0}


def maintain(
    limit: int,
    *,
    prune: bool = False,
    clear: bool = False,
    cancel: Event | None = None,
) -> dict[str, int]:
    failures = _stale_failures()
    tokens = _stale_tokens()
    pending = _pending_names() if clear else []
    was_stale = bool(tokens) or failures > 0 or bool(pending)
    try:
        result = _maintain(
            limit, prune=prune, clear=clear, reset_stale=clear and was_stale, cancel=cancel
        )
    except AudioError as exc:
        cause = exc.__cause__
        corrupt = isinstance(cause, sqlite3.DatabaseError) and not isinstance(
            cause, sqlite3.OperationalError
        )
        if not clear or exc.kind != "cache" or not corrupt:
            raise
        result = _reset_corrupt(limit)
    if clear and was_stale:
        _ack_stale(failures)
        _clear_stale(tokens)
    if clear:
        _clear_pending(pending)
    return result
