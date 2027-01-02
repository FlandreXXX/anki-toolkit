"""Подготовка записей и перенос готовых дорожек в коллекцию Anki."""

import errno
import logging
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from threading import Event
from typing import Any

from anki_toolkit.audio.generation import (
    GenerationQueue,
    Recording,
    Request,
    pronunciation_stamp,
    stop_engines,
)
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.core.config import Config
from anki_toolkit.dictionaries.model import Operation, Progress

from . import batch, card_audio, card_pitch
from .localization import label

STALE = batch.STALE
SCAN_PAGE = 128
# Имя экспортированного файла — постоянный контракт для повторного
# использования записей: 48 шестнадцатеричных символов (24 байта SHA-256)
# дают достаточную уникальность и укладываются в короткое имя.
_MEDIA_PREFIX = "atk-"
_MEDIA_DIGEST_CHARS = 48
_STEM_LENGTH = len(_MEDIA_PREFIX) + _MEDIA_DIGEST_CHARS
_CACHE_ERROR = "audio.cache"
_CONFIRM_WRITE = "Anki не подтвердила запись медиафайла."
type Cards = tuple[tuple[int, int, int], ...]
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Site:
    name: str
    start: int
    end: int
    request: Request
    safe: bool


@dataclass
class Source:
    cards: Cards
    signature: str
    sites: list[Site]
    scope: tuple[int, ...] = field(repr=False, compare=False)


@dataclass
class Result:
    found: int = 0
    unique: int = 0
    ready: int = 0
    missing: int = 0
    skipped: int = 0
    error: dict[str, Any] | None = None
    generated: int = 0
    source: int = 0
    hit: int = 0
    errors: int = 0
    files: int = 0
    existing: int = 0
    copied: int = 0
    ambiguous: int = 0
    notes: int = 0
    changed: int = 0
    cancelled: bool = False
    token: str = ""


@dataclass(frozen=True, slots=True)
class GenerationProgress(Progress):
    ready: int = 0
    generated: int = 0
    source: int = 0
    errors: int = 0


def _group(rows: list[Any]) -> dict[int, Cards]:
    grouped = defaultdict(list)
    for note, cid, ordinal, deck in rows:
        grouped[note].append((cid, ordinal, deck))
    return {key: tuple(sorted(values)) for key, values in grouped.items()}


def _decks(col: Any) -> list[dict[str, str]]:
    return [
        {"id": str(d.id), "name": d.name}
        for d in col.decks.all_names_and_ids(include_filtered=False)
    ]


def _scope(decks: list[dict[str, str]], deck: str) -> tuple[int, ...]:
    members = batch.deck_scopes(decks).get(deck) if deck else [d["id"] for d in decks]
    if not members:
        raise ValueError(STALE)
    return tuple(sorted(set(map(int, members))))


def _media_dir(col: Any) -> str:
    return col.media.dir()


def _wrapped_os_error(exc: AudioError) -> OSError | None:
    # Очередь и кэш сохраняют исходный OSError в цепочке; причина важнее обёртки.
    cause = exc.__cause__
    if exc.kind in ("generation", "cache") and isinstance(cause, OSError):
        return cause
    return None


def _audio_error(exc: AudioError) -> dict[str, Any]:
    payload: dict[str, Any] = {"kind": "audio." + exc.kind, "message": str(exc)}
    if exc.reason is not None:
        payload["reason"] = exc.reason
    return payload


def _error(exc: Exception, fallback: str) -> dict[str, Any]:
    if isinstance(exc, AudioError):
        system = _wrapped_os_error(exc)
        if system is None:
            return _audio_error(exc)
        exc = system
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            key = "audio.space"
        elif exc.errno in (errno.EACCES, errno.EPERM):
            key = "audio.access"
        elif exc.errno in (errno.ENOENT, errno.ENOTDIR):
            key = "audio.fileMissing"
        else:
            key = fallback
        _LOG.warning("Техническая ошибка обработки аудиофайла (%s): %s", key, exc)
        return {"kind": key, "message": label(key, "ru")}
    if isinstance(exc, ValueError) and str(exc) == _CONFIRM_WRITE:
        key = "audio.confirm"
        _LOG.warning("Техническая ошибка записи медиафайла: %s", exc)
        return {"kind": key, "message": label(key, "ru")}
    _LOG.warning("Ошибка пакетной обработки аудио: %s", exc)
    return {"kind": "invalid_input", "message": str(exc)}


def _cards(col: Any, nid: int) -> dict[int, Cards]:
    return _group(
        col.db.all("SELECT nid,id,ord,coalesce(nullif(odid,0),did) FROM cards WHERE nid=?", nid)
    )


def _signature(note: Any) -> str:
    model = note.note_type()
    return sha256(repr((note.mid, note.items(), model["tmpls"])).encode()).hexdigest()


def _sites(col: Any, note: Any, cards: Cards, scope: set[int], mode: str) -> list[Site]:
    model = note.note_type()
    selected = [(cid, ordinal) for cid, ordinal, did in cards if did in scope]
    shared = len(selected) != len(cards)
    sites = {}
    for cid, ordinal in selected:
        template = model["tmpls"][0 if model["type"] else ordinal]
        if not any("_audio" in v for v in note.fields) and not any(
            "audio:" in template[k] for k in ("qfmt", "afmt")
        ):
            continue
        card = col.get_card(cid)
        context = import_module("anki.template").TemplateRenderContext.from_card_layout(
            note, card, model, template, False
        )
        for name, start, end, raw, filtered in card_pitch.audio_sites(context):
            parsed = card_audio.parse(raw)
            if not parsed or mode not in ("all", parsed[1]):
                continue
            safe = not shared and card_pitch.replaceable(model, name, filtered, ordinal, col)
            site = Site(name, start, end, Request(*parsed), safe)
            sites[name, start, end, site.request] = site
    return list(sites.values())


def _deck_marks(scope: Sequence[int]) -> str:
    return ",".join("?" * len(scope))


def _count_scoped(col: Any, scope: tuple[int, ...]) -> int:
    rows = col.db.all(
        "SELECT count(DISTINCT nid) FROM cards "
        f"WHERE coalesce(nullif(odid,0),did) IN ({_deck_marks(scope)})",
        *scope,
    )
    return int(rows[0][0]) if rows else 0


def _read_page(
    col: Any,
    scope: tuple[int, ...],
    scope_set: set[int],
    after: int,
    mode: str,
    op: Operation,
) -> tuple[dict[int, Source], int | None, int]:
    rows = col.db.all(
        "SELECT DISTINCT nid FROM cards "
        f"WHERE nid>? AND coalesce(nullif(odid,0),did) IN ({_deck_marks(scope)}) "
        "ORDER BY nid LIMIT ?",
        after,
        *scope,
        SCAN_PAGE,
    )
    nids = [row[0] for row in rows]
    if not nids:
        return {}, None, 0
    groups = _group(
        col.db.all(
            "SELECT nid,id,ord,coalesce(nullif(odid,0),did) FROM cards "
            f"WHERE nid IN ({_deck_marks(nids)})",
            *nids,
        )
    )
    sources = {}
    for nid in nids:
        op.check()
        cards = groups.get(nid, ())
        note = col.get_note(nid)
        sites = _sites(col, note, cards, scope_set, mode)
        if sites:
            sources[nid] = Source(cards, _signature(note), sites, scope)
    return sources, nids[-1], len(nids)


def scan(
    col: Any,
    deck: str,
    mode: str,
    op: Operation,
    run: Callable[..., Any] | None = None,
) -> dict[int, Source]:
    run = run or (lambda fn, *args: fn(*args))
    decks = run(_decks, col)
    scope = _scope(decks, deck)
    scope_set = set(scope)
    total = run(_count_scoped, col, scope)
    sources = {}
    after = 0
    processed = 0
    while True:
        op.check()
        page, last, count = run(_read_page, col, scope, scope_set, after, mode, op)
        if last is None:
            break
        sources.update(page)
        processed += count
        after = last
        op.report(Progress("scan", processed, total, "notes"))
    return sources


def _stem(data: bytes) -> str:
    return _MEDIA_PREFIX + sha256(data).hexdigest()[:_MEDIA_DIGEST_CHARS]


def _candidate_index(name: str, stem: str, suffix: str) -> int | None:
    if not name.startswith(stem) or not name.endswith(suffix):
        return None
    middle = name[len(stem) : len(name) - len(suffix)]
    if not middle:
        return 0
    if middle.startswith("-") and middle[1:].isdigit() and not middle.startswith("-0"):
        return int(middle[1:])
    return None


def _media(
    folder: Path,
    recording: Recording,
    candidates: dict[str, list[str]] | None = None,
) -> tuple[str, bool]:
    data = recording.path.read_bytes()
    stem = _stem(data)
    suffix = recording.path.suffix
    names = (
        candidates.get(stem, [])
        if candidates is not None
        else [path.name for path in folder.iterdir()]
    )
    indexed = [
        (index, name)
        for name in names
        if (index := _candidate_index(name, stem, suffix)) is not None
    ]
    for _, name in sorted(indexed):
        path = folder / name
        if not path.is_symlink() and path.is_file() and path.read_bytes() == data:
            return name, True
    index = 0
    while True:
        name = stem + (f"-{index}" if index else "") + suffix
        path = folder / name
        if not path.exists() and not path.is_symlink():
            return name, False
        index += 1


def _changed_note(
    col: Any, nid: int, source: Source, sites: list[Site], links: dict[Request, str]
) -> Any:
    if _cards(col, nid).get(nid) != source.cards:
        raise ValueError(STALE)
    note = col.get_note(nid)
    if _signature(note) != source.signature:
        raise ValueError(STALE)
    for site in sorted(sites, key=lambda s: s.start, reverse=True):
        value = note[site.name]
        note[site.name] = value[: site.start] + f"[sound:{links[site.request]}]" + value[site.end :]
    return note


def _write(
    col: Any,
    deck: str,
    sources: dict[int, Source],
    links: dict[Request, str],
    result: Result,
    cancel: Event,
) -> Any:
    if sources:
        source = next(iter(sources.values()))
        if source.scope != _scope(_decks(col), deck):
            raise ValueError(STALE)
    notes = []
    for nid, source in sources.items():
        if cancel.is_set():
            return None
        sites = [s for s in source.sites if s.safe and s.request in links]
        if sites:
            notes.append(_changed_note(col, nid, source, sites, links))
    if not notes or cancel.is_set():
        return None
    changes = col.update_notes(notes)
    result.changed = len(notes)
    return changes


def _dictionary_stamp(config: Config) -> str | None:
    try:
        return pronunciation_stamp(config, "word")
    except AudioError as exc:
        if exc.kind != "dictionary":
            raise
        return None


@dataclass
class Work:
    col: Any
    config: Config
    deck: str
    mode: str
    replace: bool
    action: str
    token: str
    cancel: Event
    result: Result = field(default_factory=Result)
    changes: Any = None

    def _inspect(self, queue: GenerationQueue, requests: list[Request], op: Operation):
        ready = {}
        missing = []
        for i, request in enumerate(requests, 1):
            op.report(Progress("scan", i, len(requests), "records"))
            try:
                recording = queue.probe(request)
            except (AudioError, ValueError, OSError) as exc:
                op.check()
                self.result.skipped += 1
                self.result.error = self.result.error or _error(exc, _CACHE_ERROR)
                continue
            if recording:
                ready[request] = recording
            else:
                missing.append(request)
        self.result.ready = len(ready)
        self.result.missing = len(missing)
        self.result.unique = len(ready) + len(missing)
        return ready, missing

    def _generate(self, queue: GenerationQueue, missing: list[Request], op: Operation) -> None:
        result = self.result
        for i, request in enumerate(missing, 1):
            if self.cancel.is_set():
                break
            try:
                recording = queue.submit(request, background=True).result()
            except (AudioError, OSError, ValueError) as exc:
                if self.cancel.is_set():
                    break
                result.errors += 1
                result.error = _error(exc, _CACHE_ERROR)
                if not isinstance(exc, AudioError) or exc.kind not in (
                    "accent",
                    "input",
                    "reading",
                ):
                    break
            else:
                result.generated += int(recording.origin == "generated")
                result.source += int(recording.origin == "source")
                result.hit += int(recording.origin == "hit")
            if op.progress:
                op.progress(
                    GenerationProgress(
                        "fill",
                        i,
                        len(missing),
                        "records",
                        result.ready + result.hit,
                        result.generated,
                        result.source,
                        result.errors,
                    )
                )

    def _plan_media(self, ready: dict[Request, Recording], op: Operation, run: Callable):
        media: dict[Request, str] = {}
        files: dict[str, Recording] = {}
        if self.action not in ("preview", "export") or not ready:
            return media, files
        folder = Path(run(_media_dir, self.col))
        index: dict[str, list[str]] = defaultdict(list)
        try:
            for entry in folder.iterdir():
                op.check()
                name = entry.name
                if name.startswith(_MEDIA_PREFIX) and len(name) >= _STEM_LENGTH:
                    index[name[:_STEM_LENGTH]].append(name)
        except OSError as exc:
            self.result.errors += 1
            self.result.error = _error(exc, _CACHE_ERROR)
            return media, files
        for request, recording in ready.items():
            op.check()
            try:
                name, exists = _media(folder, recording, index)
            except (OSError, ValueError) as exc:
                self.result.errors += 1
                self.result.error = _error(exc, _CACHE_ERROR)
                break
            media[request] = name
            if name not in files:
                files[name] = recording
                self.result.existing += int(exists)
        self.result.files = len(files)
        return media, files

    def _store_media(self, folder: Path, name: str, data: bytes, run: Callable[..., str]) -> str:
        actual = name
        existing = folder / name
        if existing.is_symlink() or not existing.is_file() or existing.read_bytes() != data:
            actual = run(self.col.media.write_data, name, data)
        written = folder / actual
        if written.is_symlink() or not written.is_file() or written.read_bytes() != data:
            raise ValueError(_CONFIRM_WRITE)
        return actual

    def _copy(self, files: dict[str, Recording], op: Operation, run: Callable) -> dict[str, str]:
        names = {}
        folder = Path(run(_media_dir, self.col))
        for i, (name, recording) in enumerate(files.items(), 1):
            if self.cancel.is_set():
                break
            try:
                data = recording.path.read_bytes()
            except OSError as exc:
                self.result.errors += 1
                self.result.error = _error(exc, _CACHE_ERROR)
                break
            if not name.startswith(_stem(data)):
                self.result.errors += 1
                self.result.error = _error(ValueError(STALE), "audio.file")
                break
            try:
                actual = self._store_media(folder, name, data, run)
            except (OSError, ValueError) as exc:
                self.result.errors += 1
                self.result.error = _error(exc, "audio.write")
                break
            names[name] = actual
            self.result.copied += 1
            if op.progress:
                op.progress(Progress("fill", i, len(files), "records"))
        return names

    def _export(
        self,
        files: dict[str, Recording],
        media: dict[Request, str],
        sources: dict[int, Source],
        op: Operation,
        run: Callable,
    ) -> None:
        names = self._copy(files, op, run)
        if self.replace and not self.cancel.is_set() and not self.result.errors:
            links = {request: names[name] for request, name in media.items()}
            self.changes = run(
                _write, self.col, self.deck, sources, links, self.result, self.cancel
            )

    def run(self, op: Operation, run: Callable) -> Result:
        sources = scan(self.col, self.deck, self.mode, op, run)
        result = self.result
        sites = [site for source in sources.values() for site in source.sites]
        result.found = len(sites)
        requests = list(dict.fromkeys(s.request for s in sites))
        has_words = any(r.mode == "word" for r in requests)
        stamp = _dictionary_stamp(self.config) if has_words else ""
        engines: set[str] = set()
        try:
            with GenerationQueue(self.config, engines=engines, cancel=self.cancel) as queue:
                ready, missing = self._inspect(queue, requests, op)
                media, files = self._plan_media(ready, op, run)
                if self.replace and not result.errors:
                    result.ambiguous = sum(not s.safe and s.request in ready for s in sites)
                    result.notes = sum(
                        any(s.safe and s.request in ready for s in src.sites)
                        for src in sources.values()
                    )
                scope = next((source.scope for source in sources.values()), ())
                state = (
                    id(self.col),
                    stamp,
                    self.config.audio,
                    self.deck,
                    self.mode,
                    self.replace,
                    sources,
                    scope,
                    media,
                    missing,
                    result,
                )
                result.token = sha256(repr(state).encode()).hexdigest()
                if self.action in ("generate", "export") and result.token != self.token:
                    raise ValueError(STALE)
                if has_words and _dictionary_stamp(self.config) != stamp:
                    raise ValueError(STALE)
                if self.action == "generate":
                    self._generate(queue, missing, op)
                if self.action == "export" and files and not result.errors:
                    self._export(files, media, sources, op, run)
                result.cancelled = self.cancel.is_set()
                return result
        finally:
            if engines:
                stop_engines(self.config.audio, engines)
