"""Постоянные записи и подтверждённые соответствия запросов AivisSpeech."""

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from .models import Model

import psutil

from . import runtime
from .transport import AudioError, canonical_endpoint

_INDEX = "index.sqlite"
_DELETE_CLIP = "DELETE FROM clips WHERE key=?"
_GENERATION = "generation"
_STALE = "stale"


def digest(*values: object) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, allow_nan=False).encode()).hexdigest()


def directory() -> Path:
    return runtime.root() / "cache"


@contextmanager
def transaction(timeout: float = 5.0) -> Iterator[sqlite3.Connection]:
    try:
        folder = directory()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(folder / _INDEX, timeout=max(0.0, timeout))) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS bindings(
                request TEXT PRIMARY KEY, endpoint TEXT, engine TEXT, model TEXT,
                version TEXT, speaker TEXT, style INTEGER, stamp TEXT, pronunciation TEXT,
                source TEXT, query TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS clips(
                key TEXT PRIMARY KEY, source TEXT, format TEXT, size INTEGER,
                checksum TEXT, used INTEGER, report TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS pins(
                owner TEXT, pid INTEGER, started REAL, key TEXT, PRIMARY KEY(owner,key))""")
            db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            yield db
    except (sqlite3.Error, OSError) as exc:
        raise AudioError("cache", f"Ошибка аудиокэша: {exc}") from exc


def _mark_stale() -> None:
    with suppress(OSError):
        folder = directory() / _STALE
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        (folder / uuid4().hex).write_text("", encoding="utf-8")


def _stale_tokens() -> list[str]:
    try:
        return [entry.name for entry in (directory() / _STALE).iterdir()]
    except OSError:
        return []


def stale() -> bool:
    return bool(_stale_tokens())


def _clear_stale(tokens: list[str]) -> None:
    folder = directory() / _STALE
    for name in tokens:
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


def generation(db: sqlite3.Connection | None = None) -> int:
    if db is not None:
        return _generation(db)
    if not (directory() / _INDEX).exists():
        return 0
    with transaction() as db:
        return _generation(db)


def repair_stale() -> None:
    tokens = _stale_tokens()
    if not tokens:
        return
    with transaction() as db:
        db.execute("DELETE FROM bindings")
        _bump_generation(db)
    _clear_stale(tokens)


def invalidate(endpoint: str, model: str) -> None:
    endpoint = canonical_endpoint(endpoint)

    def apply() -> None:
        with transaction() as db:
            db.execute("DELETE FROM bindings WHERE endpoint=? AND model=?", (endpoint, model))
            _bump_generation(db)

    _optional(apply)


def observe_engine(endpoint: str, version: str, *, timeout: float = 5.0) -> None:
    endpoint = canonical_endpoint(endpoint)

    def apply() -> None:
        with transaction(timeout) as db:
            key = f"engine:{endpoint}"
            previous = _meta_get(db, key)
            deleted = db.execute(
                "DELETE FROM bindings WHERE endpoint=? AND engine<>?", (endpoint, version)
            ).rowcount
            if (previous is not None and previous != version) or deleted:
                _bump_generation(db)
            _meta_set(db, key, version)

    _optional(apply)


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


def observe_models(endpoint: str, catalog: dict[str, "Model"], *, complete: bool) -> None:
    endpoint = canonical_endpoint(endpoint)
    voices = _voices(catalog)
    marks = _model_marks(catalog)

    def apply() -> None:
        with transaction() as db:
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


def pin(db: sqlite3.Connection, owner: str, key: str) -> None:
    process = psutil.Process()
    db.execute(
        "INSERT OR IGNORE INTO pins VALUES (?,?,?,?)",
        (owner, process.pid, process.create_time(), key),
    )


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


def _alive(pid: int, started: float) -> bool:
    try:
        process = psutil.Process(pid)
        # На Linux create_time() зависит от btime и меняется при коррекции часов.
        return psutil.LINUX or process.create_time() == started
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


def _prune(db: sqlite3.Connection, excess: int) -> int:
    for owner, pid, started in db.execute("SELECT DISTINCT owner,pid,started FROM pins").fetchall():
        if not _alive(pid, started):
            db.execute("DELETE FROM pins WHERE owner=?", (owner,))
    removed = 0
    rows = db.execute("""SELECT key,format,size FROM clips
        WHERE key NOT IN (SELECT key FROM pins) ORDER BY used""").fetchall()
    for key, fmt, size in rows:
        if excess <= 0:
            break
        _path(key, fmt).unlink(missing_ok=True)
        db.execute(_DELETE_CLIP, (key,))
        excess -= size
        removed += 1
    db.execute("DELETE FROM bindings WHERE source NOT IN (SELECT source FROM clips)")
    return removed


def _cache_totals(db: sqlite3.Connection) -> tuple[int, int, int]:
    return db.execute(
        "SELECT count(*),coalesce(sum(size),0),count(*) FILTER(WHERE key=source) FROM clips"
    ).fetchone()


def _maintain(limit: int, *, prune: bool, clear: bool, reset_stale: bool) -> dict[str, int]:
    with transaction() as db:
        count, size, raw = _cache_totals(db)
        removed = 0
        if clear or prune:
            removed = _prune(db, size if clear else size - limit)
            if clear and (reset_stale or stale()):
                db.execute("DELETE FROM bindings")
                _bump_generation(db)
            known = {f"{k}.{f}" for k, f in db.execute("SELECT key,format FROM clips")}
            for path in directory().iterdir():
                if path.name not in known and re.fullmatch(
                    r"[a-f0-9]{64}\.(part|wav|mp3)", path.name
                ):
                    path.unlink()
            count, size, raw = _cache_totals(db)
        return {
            "entries": count,
            "bytes": size,
            "sources": raw,
            "limit": limit,
            "removed": removed,
        }


def _reset_corrupt(limit: int) -> dict[str, int]:
    folder = directory()
    (folder / _INDEX).unlink(missing_ok=True)
    for path in folder.iterdir():
        if re.fullmatch(r"[a-f0-9]{64}\.(part|wav|mp3)", path.name):
            path.unlink(missing_ok=True)
    _clear_stale(_stale_tokens())
    return {"entries": 0, "bytes": 0, "sources": 0, "limit": limit, "removed": 0}


def maintain(limit: int, *, prune: bool = False, clear: bool = False) -> dict[str, int]:
    tokens = _stale_tokens()
    was_stale = bool(tokens)
    try:
        result = _maintain(limit, prune=prune, clear=clear, reset_stale=clear and was_stale)
    except AudioError as exc:
        cause = exc.__cause__
        corrupt = isinstance(cause, sqlite3.DatabaseError) and not isinstance(
            cause, sqlite3.OperationalError
        )
        if not clear or exc.kind != "cache" or not corrupt:
            raise
        result = _reset_corrupt(limit)
    if clear and was_stale:
        _clear_stale(tokens)
    return result
