"""Постоянные записи и подтверждённые соответствия запросов AivisSpeech."""

import hashlib
import json
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .models import Model

import psutil

from . import runtime
from .transport import AudioError


def digest(*values: object) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, allow_nan=False).encode()).hexdigest()


def directory() -> Path:
    return runtime.root() / "cache"


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    try:
        folder = directory()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with closing(sqlite3.connect(folder / "index.sqlite")) as db, db:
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
            yield db
    except (sqlite3.Error, OSError) as exc:
        raise AudioError("cache", f"Ошибка аудиокэша: {exc}") from exc


def invalidate(endpoint: str, model: str) -> None:
    if (directory() / "index.sqlite").exists():
        with transaction() as db:
            db.execute("DELETE FROM bindings WHERE endpoint=? AND model=?", (endpoint, model))


def observe_engine(endpoint: str, version: str) -> None:
    if (directory() / "index.sqlite").exists():
        with transaction() as db:
            db.execute("DELETE FROM bindings WHERE endpoint=? AND engine<>?", (endpoint, version))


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


def observe_models(endpoint: str, catalog: dict[str, "Model"], *, complete: bool) -> None:
    if not (directory() / "index.sqlite").exists():
        return
    voices = _voices(catalog)
    with transaction() as db:
        rows = db.execute(
            "SELECT DISTINCT model,version,speaker,style FROM bindings WHERE endpoint=?",
            (endpoint,),
        )
        for uid, version, speaker, style in rows.fetchall():
            current = voices.get(style, [])
            if (complete or uid in catalog or current) and current != [(uid, version, speaker)]:
                db.execute("DELETE FROM bindings WHERE endpoint=? AND style=?", (endpoint, style))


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
        db.execute("DELETE FROM clips WHERE key=?", (key,))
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
        db.execute("DELETE FROM clips WHERE key=?", (key,))
        return None
    db.execute("UPDATE clips SET used=? WHERE key=?", (time.time_ns(), key))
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
        return psutil.Process(pid).create_time() == started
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
        db.execute("DELETE FROM clips WHERE key=?", (key,))
        excess -= size
        removed += 1
    db.execute("DELETE FROM bindings WHERE source NOT IN (SELECT source FROM clips)")
    return removed


def maintain(limit: int, *, prune: bool = False, clear: bool = False) -> dict[str, int]:
    with transaction() as db:
        totals = (
            "SELECT count(*),coalesce(sum(size),0),count(*) FILTER(WHERE key=source) FROM clips"
        )
        count, size, raw = db.execute(totals).fetchone()
        removed = 0
        if clear or prune:
            removed = _prune(db, size if clear else size - limit)
            known = {f"{k}.{f}" for k, f in db.execute("SELECT key,format FROM clips")}
            for path in directory().iterdir():
                if path.name not in known and re.fullmatch(
                    r"[a-f0-9]{64}\.(part|wav|mp3)", path.name
                ):
                    path.unlink()
            count, size, raw = db.execute(totals).fetchone()
        return dict(entries=count, bytes=size, sources=raw, limit=limit, removed=removed)
