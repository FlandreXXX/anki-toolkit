"""Представление конфигурации и словарных операций для WebView."""

from dataclasses import asdict
from pathlib import Path
from threading import Lock
from typing import Any

from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.core.text import normalize_kana_width, reading_key, strip_japanese_field, term_key
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.frequency import DOWNLOADS
from anki_toolkit.dictionaries.model import SOURCE_ID, Installation, Operation, Source
from anki_toolkit.dictionaries.storage import Stored
from anki_toolkit.dictionaries.user import UserEntry, validated
from anki_toolkit.modules.pitch_accent import (
    Analysis,
    RequestAnalysis,
    analyze_request,
    interpret,
    parse_input,
    segment_morae,
)

PAGE_SIZE = 24


def text(value: object, limit: int | None = None) -> str:
    if not isinstance(value, str) or (limit is not None and len(value) > limit) or "\0" in value:
        raise ValueError("Недопустимый текстовый параметр.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("Недопустимые символы в тексте.") from error
    return value


def source_id(value: object) -> str:
    identifier = text(value, 80)
    if not SOURCE_ID.fullmatch(identifier):
        raise ValueError("Недопустимый идентификатор источника.")
    return identifier


def entry(value: object) -> UserEntry:
    if (
        not isinstance(value, dict)
        or not {"term", "reading", "positions"}
        <= set(value)
        <= UserEntry.__dataclass_fields__.keys()
    ):
        raise ValueError("Передайте написание, чтение и варианты записи.")
    positions = value["positions"]
    if not isinstance(positions, list) or not all(
        type(item) is int or isinstance(item, str) for item in positions
    ):
        raise ValueError("Каждый вариант должен содержать позицию или строку тонов.")
    return validated(
        **(
            value
            | {
                "term": text(value["term"]),
                "reading": text(value["reading"]),
                "positions": tuple(positions),
            }
        )
    )


def segmentation(value: object) -> dict[str, Any]:
    return {"morae": _morae(text(value))}


def _morae(reading: str) -> list[str]:
    normalized = normalize_kana_width(strip_japanese_field(reading))
    return [mora.text for mora in segment_morae(normalized)]


def entry_view(item: UserEntry, *, compact: bool = False) -> dict[str, Any]:
    morae = _morae(item.reading) if item.reading else []
    positions = item.positions[:1] if compact else item.positions
    return {
        "entry": asdict(item),
        "morae": morae,
        "contours": [asdict(interpret(position, len(morae))) for position in positions],
    }


def _reading(item: Analysis) -> dict[str, Any]:
    return {
        "status": item.status,
        "term": item.parsed.term if item.parsed else None,
        "reading": item.parsed.reading if item.parsed else None,
        "display_reading": item.parsed.display_reading if item.parsed else None,
        "morae": [mora.text for mora in item.morae],
        "selected": item.selected,
        "diagnostic": asdict(item.diagnostic) if item.diagnostic else None,
        "variants": [
            {
                "source": variant.match.source_id,
                "revision": variant.match.revision,
                "contour": asdict(variant.contour) if variant.contour else None,
                "diagnostic": asdict(variant.diagnostic) if variant.diagnostic else None,
            }
            for variant in item.variants
        ],
    }


def analysis_view(result: Analysis | RequestAnalysis) -> dict[str, Any]:
    request = isinstance(result, RequestAnalysis)
    return {
        "status": result.status,
        "diagnostic": asdict(result.diagnostic) if result.diagnostic else None,
        "reason": result.reason if isinstance(result, RequestAnalysis) else None,
        "readings": [_reading(item) for item in result.analyses]
        if isinstance(result, RequestAnalysis)
        else [_reading(result)],
        "candidates": [
            {"reading": item.reading, "decision": item.decision} for item in result.candidates
        ]
        if request
        else [],
    }


def _source(source: Source, installed: Installation | None = None) -> dict[str, Any]:
    return {
        **asdict(source),
        "file": DOWNLOADS[source.id][1] if source.id in DOWNLOADS else None,
        "edition": DOWNLOADS[source.id][2] if source.id in DOWNLOADS else None,
        "revision": installed.archive.index.revision if installed else None,
        "state": installed.state if installed else "absent",
        "issue": installed.issue if installed else None,
        "archive": {"sha256": installed.archive.sha256, "size": installed.archive.size}
        if installed
        else None,
    }


class UiModel:
    def __init__(self, path: Path) -> None:
        self.service = DictionaryService(path)
        self._entry_snapshot: tuple[Stored | None, tuple[UserEntry, ...]] | None = None
        self._entry_revision = 0
        self._entry_lock = Lock()

    def sources(self) -> dict[str, Any]:
        try:
            installed = self.service.list()
        except DictionaryError as error:
            if error.kind != ErrorKind.STORAGE_MISSING:
                raise
            installed = ()
        catalog = self.service.catalog()
        ids = {item.source.id for item in installed}
        return {
            "sources": [_source(item.source, item) for item in installed]
            + [_source(source) for source in catalog if source.id not in ids],
            "priority": [
                item.source.id
                for item in installed
                if item.source.format not in ("ninjal", "tatoeba")
            ],
        }

    def invalidate_entries(self) -> None:
        with self._entry_lock:
            self._entry_snapshot = None
            self._entry_revision += 1

    def _entries(self, *, refresh: bool) -> tuple[tuple[UserEntry, ...], int]:
        while True:
            with self._entry_lock:
                cached, revision = self._entry_snapshot, self._entry_revision
            snapshot = self.service.user_entries_snapshot(None if refresh else cached)
            with self._entry_lock:
                if revision != self._entry_revision or cached is not self._entry_snapshot:
                    continue
                if cached is None or cached[0] != snapshot[0]:
                    self._entry_revision += 1
                self._entry_snapshot = snapshot
                return snapshot[1], self._entry_revision

    def entries(self, query: str, page: int, *, refresh: bool) -> dict[str, Any]:
        term, reading = term_key(query.strip()), reading_key(query.strip())
        while True:
            entries, revision = self._entries(refresh=refresh)
            matched = [
                item
                for item in entries
                if term in term_key(item.term)
                or reading in reading_key(item.reading)
                or term in (item.pos or "")
                or term in (item.sublemma or "")
                or (item.frequency is not None and term == str(item.frequency))
            ]
            selected = min(page, max(0, (len(matched) - 1) // PAGE_SIZE))
            offset = selected * PAGE_SIZE
            rows = [entry_view(item, compact=True) for item in matched[offset : offset + PAGE_SIZE]]
            with self._entry_lock:
                if revision == self._entry_revision:
                    return {
                        "entries": rows,
                        "total": len(entries),
                        "matched": len(matched),
                        "page": selected,
                        "page_size": PAGE_SIZE,
                    }

    def existing(self, term: str, reading: str) -> dict[str, Any] | None:
        pair = parse_input(f"{reading}{{{term}}}")
        segment_morae(pair.display_reading)
        key = pair.normalized_term, reading_key(pair.reading)
        entries = self.service.user_entries()
        for item in entries:
            if item.pair == key and item.positions:
                return entry_view(item)
        return next((entry_view(item) for item in entries if item.key == key), None)

    def run(self, action: str, args: dict[str, Any], operation: Operation) -> Any:
        match action:
            case "sources":
                return self.sources()
            case "entries":
                page, refresh = args.get("page"), args.get("refresh")
                if type(page) is not int or page < 0 or type(refresh) is not bool:
                    raise ValueError("Недопустимая страница записей.")
                return self.entries(text(args.get("query")), page, refresh=refresh)
            case "entry":
                return entry_view(entry(args.get("entry")))
            case "personalExample":
                items, _ = self._entries(refresh=True)
                return next(
                    (entry_view(item, compact=True) for item in items if item.positions), None
                )
            case "existing":
                return self.existing(text(args.get("term")), text(args.get("reading")))
            case "saveEntry":
                return self._save_entry(args)
            case "removeEntry":
                self.service.remove_user_entry(entry(args.get("entry")))
                self.invalidate_entries()
                return None
            case "morphology":
                from .morphology import installed

                return installed()
            case "installMorphology":
                from .morphology import install

                return install(operation)
            case "frequency":
                from .morphology import analyze

                return analyze(self.service, args, operation)
            case "analyze":
                view = analysis_view(analyze_request(text(args.get("query"), 8192), self.service))
                if trace := active_trace.get():
                    trace.event("pitch", "result", view["status"], source="anki")
                return view
            case "priority":
                return self._priority(args.get("order"))
            case "check":
                identifier = args.get("id")
                return [
                    asdict(item)
                    for item in self.service.check_updates(
                        source_id(identifier) if identifier is not None else None,
                        operation=operation,
                    )
                ]
            case "install":
                expected = args.get("expected")
                if expected is not None and (
                    not isinstance(expected, str)
                    or len(expected) != 64
                    or any(char not in "0123456789abcdef" for char in expected)
                ):
                    raise ValueError("Недопустимая версия установленного корпуса.")
                return asdict(
                    self.service.install(
                        source_id(args.get("id")),
                        operation=operation,
                        replace_existing=args.get("replace") is True,
                        expected_sha256=expected,
                    )
                )
            case "verify":
                return asdict(self.service.verify(source_id(args.get("id")), operation=operation))
            case "rebuild":
                return asdict(self.service.rebuild(source_id(args.get("id")), operation=operation))
            case "update":
                return self._update(args, operation)
            case "removeSource":
                removed = self.service.remove(source_id(args.get("id")))
                self.invalidate_entries()
                return asdict(removed)
            case _:
                raise ValueError("Неизвестная операция.")

    def _save_entry(self, args: dict[str, Any]) -> dict[str, Any]:
        draft = entry(args.get("entry"))
        previous = entry(args["previous"]) if args.get("previous") is not None else None
        saved = self.service.save_user_entries((draft,), previous=previous)[0]
        self.invalidate_entries()
        return entry_view(saved)

    def _priority(self, order: object) -> tuple[str, ...]:
        if not isinstance(order, list):
            raise ValueError("Передайте порядок установленных словарей.")
        ids = tuple(source_id(item) for item in order)
        installed = self.service.list()
        visible = [i.source.id for i in installed if i.source.format not in ("ninjal", "tatoeba")]
        if sorted(visible) != sorted(ids):
            raise ValueError("Проверьте порядок словарей.")
        values = iter(ids)
        self.service.priority(
            tuple(next(values) if i.source.id in visible else i.source.id for i in installed)
        )
        return ids

    def _update(self, args: dict[str, Any], operation: Operation) -> dict[str, Any]:
        replace = args.get("replace", False)
        if type(replace) is not bool:
            raise ValueError("Недопустимый режим обновления.")
        return asdict(
            self.service.update(
                source_id(args.get("id")),
                operation=operation,
                replace_same_revision=replace,
            )
        )
