"""Машинные операции с явными входами и локальными результатами."""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from typing import Any

from anki_toolkit._version import __version__
from anki_toolkit.anki.card_pitch import ASSET_NAMES
from anki_toolkit.core.config import Config, default_config, save_config_file
from anki_toolkit.core.diagnostics import operation, private_opener
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.core.text import reading_key, term_key
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.dictionaries.user import (
    UserEntry,
    check_accents,
    legacy_entry,
    stored_key,
    validated,
)

from . import pitch
from .arguments import InvalidInput, local_path

_ENTRY_BYTES = 16 * 1024**2
_ROW_BYTES = 1024**2


def _decode(value: str | bytes, *, unique: bool = True) -> Any:
    """Разобрать JSON; строки JSONL декодируются только как UTF-8."""
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError as error:
            raise InvalidInput("Некорректная кодировка JSON.") from error
    try:
        return json.loads(value, object_pairs_hook=_unique if unique else None)
    except (ValueError, RecursionError, OverflowError) as error:
        raise InvalidInput("Некорректный JSON.") from error


def change(args: argparse.Namespace, config: Config) -> dict[str, Any]:
    data = config.to_mapping()
    group, _, key = args.key.partition(".")
    if not isinstance(data.get(group), dict) or key not in data[group]:
        raise InvalidInput("Неизвестный параметр.")
    data[group][key] = (
        _decode(args.value, unique=False)
        if args.config_command == "set"
        else default_config().to_mapping()[group][key]
    )
    updated = Config.from_mapping(data)
    save_config_file(local_path(args.config), updated)
    return {"version": 1, "applied": True, "config": updated.to_mapping()}


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise InvalidInput
    return result


def _load_entries(path: Path) -> list[UserEntry]:
    with local_path(path).open("rb") as file:
        raw = file.read(_ENTRY_BYTES + 1)
    if len(raw) > _ENTRY_BYTES:
        raise InvalidInput
    doc = _decode(raw)
    if (
        not isinstance(doc, dict)
        or set(doc) != {"version", "semantics", "entries"}
        or type(doc["version"]) is not int
        or doc["version"] not in {1, 2}
        or doc["semantics"] != "current"
        or not isinstance(doc["entries"], list)
    ):
        raise InvalidInput
    result = []
    for item in doc["entries"]:
        if (
            not isinstance(item, dict)
            or not {"term", "reading", "positions"}
            <= set(item)
            <= UserEntry.__dataclass_fields__.keys()
            or not isinstance(item["positions"], list)
            or (doc["version"] == 1 and set(item) != {"term", "reading", "positions"})
        ):
            raise InvalidInput
        try:
            fields: dict[str, Any] = item.copy()
            fields["positions"] = tuple(item["positions"])
            result.append(validated(**fields))
        except (ValueError, OverflowError) as error:
            raise InvalidInput from error
    return result


def transfer(args: argparse.Namespace, service: DictionaryService) -> tuple[int, dict[str, Any]]:
    snapshot = service.user_entries_snapshot()
    stored, entries = snapshot
    result: dict[str, Any] = {
        "version": 1,
        "applied": False,
        "previous_semantics": stored.user_contours if stored else None,
    }
    if args.user_command == "export":
        legacy = all(legacy_entry(item) for item in entries) and len(
            {item.pair for item in entries}
        ) == len(entries)
        if legacy:
            document = {
                "version": 1,
                "semantics": "current",
                "entries": [
                    {
                        "term": item.term,
                        "reading": item.reading,
                        "positions": list(item.positions),
                    }
                    for item in entries
                ],
            }
        else:
            document = {
                "version": 2,
                "semantics": "current",
                "entries": [asdict(item) for item in entries],
            }
        with open(local_path(args.output), "x", encoding="utf-8", opener=private_opener) as file:
            json.dump(document, file)
        return 0, result | {"count": len(entries)}
    drafts = _load_entries(args.input)
    existing = list(entries)
    allowed = {(term_key(t), reading_key(r)) for t, r in args.replace}
    changes, conflicts, replace, remove, unchanged, restored, additions = _transfer_plan(
        drafts, existing, allowed
    )
    removed = replace | remove
    result.update(
        add=additions,
        replace=len(removed) - restored,
        conflicts=conflicts[:32],
        conflict_count=len(conflicts),
        unchanged=unchanged,
    )
    if conflicts:
        return 5, result
    if args.apply and changes:
        service.save_user_entries(
            changes,
            expected=snapshot,
            replacements=frozenset(removed),
            allow_legacy_duplicates=True,
        )
        result["applied"] = True
    return 0, result


def _existing_indexes(
    existing: list[UserEntry],
) -> tuple[
    dict[tuple[str, ...], list[UserEntry]],
    dict[tuple[str, ...], UserEntry],
    dict[tuple[str, str], set[tuple[str, ...]]],
]:
    by_key: dict[tuple[str, ...], list[UserEntry]] = {}
    by_stored: dict[tuple[str, ...], UserEntry] = {}
    accents: dict[tuple[str, str], set[tuple[str, ...]]] = {}
    for current in existing:
        by_key.setdefault(current.key, []).append(current)
        by_stored[stored_key(current)] = current
        if current.positions:
            accents.setdefault(current.pair, set()).add(stored_key(current))
    return by_key, by_stored, accents


def _reassign(
    owners: dict[tuple[str, ...], int],
    via: dict[int, tuple[int, tuple[str, ...]]],
    left: int,
    edge: tuple[str, ...],
    root: int,
) -> None:
    while True:
        owners[edge] = left
        if left == root:
            return
        left, edge = via[left]


def _augment(
    claims: list[set[tuple[str, ...]]],
    available: set[tuple[str, ...]],
    owners: dict[tuple[str, ...], int],
    root: int,
) -> bool:
    via: dict[int, tuple[int, tuple[str, ...]]] = {}
    seen = {root}
    pending = [root]
    while pending:
        index = pending.pop()
        for key in claims[index] & available:
            owner = owners.get(key)
            if owner is None:
                _reassign(owners, via, index, key, root)
                return True
            if owner not in seen:
                seen.add(owner)
                via[owner] = (index, key)
                pending.append(owner)
    return False


def _addition_count(
    claims: list[set[tuple[str, ...]]],
    removed: set[tuple[str, ...]],
    unchanged: list[tuple[int, UserEntry]],
) -> int:
    # Неизменные записи возвращают свой ключ и не освобождают его под замену.
    available = removed - {
        stored_key(entry) for _, entry in unchanged if stored_key(entry) in removed
    }
    # Каждое изменение заменяет не более одного ключа: ищем максимальное паросочетание.
    owners: dict[tuple[str, ...], int] = {}
    additions = 0
    for root in range(len(claims)):
        if not _augment(claims, available, owners, root):
            additions += 1
    return additions


def _transfer_plan(
    drafts: list[UserEntry],
    existing: list[UserEntry],
    allowed: set[tuple[str, str]],
) -> tuple[
    list[UserEntry],
    list[int],
    set[tuple[str, ...]],
    set[tuple[str, ...]],
    int,
    int,
    int,
]:
    existing_pairs = {entry.pair for entry in existing}
    existing_set = set(existing)
    existing_by_key, existing_by_stored, existing_accents = _existing_indexes(existing)
    seen = {stored_key(entry) for entry in drafts}
    seen_pairs = {key[:2] for key in seen}
    if len(seen) != len(drafts) or not allowed <= seen_pairs & existing_pairs:
        raise InvalidInput
    changes: list[tuple[int, UserEntry]] = []
    unchanged: list[tuple[int, UserEntry]] = []
    conflicts = []
    replace = set()
    remove = set()
    accents = set()
    claims: list[set[tuple[str, ...]]] = []
    for i, entry in enumerate(drafts):
        if entry.positions:
            if entry.pair in accents:
                conflicts.append(i)
                continue
            accents.add(entry.pair)
        if entry in existing_set:
            unchanged.append((i, entry))
            continue
        added, removed, conflict = _entry_change(
            entry, existing_by_key, existing_by_stored, existing_accents, allowed
        )
        if conflict:
            conflicts.append(i)
            continue
        claims.append(added | removed)
        replace.update(added)
        remove.update(removed)
        changes.append((i, entry))
    removed = replace | remove
    restored = sum(stored_key(entry) in removed for _, entry in unchanged)
    additions = _addition_count(claims, removed, unchanged)
    changes.extend((i, entry) for i, entry in unchanged if stored_key(entry) in removed)
    changes.sort(key=lambda item: item[0])
    entries = [entry for _, entry in changes]
    result = [current for current in existing if stored_key(current) not in removed] + entries
    try:
        check_accents(tuple(result))
    except ValueError as error:
        raise InvalidInput from error
    return entries, conflicts, replace, remove, len(unchanged), restored, additions


def _entry_change(
    entry: UserEntry,
    existing_by_key: dict[tuple[str, ...], list[UserEntry]],
    existing_by_stored: dict[tuple[str, ...], UserEntry],
    existing_accents: dict[tuple[str, str], set[tuple[str, ...]]],
    allowed: set[tuple[str, str]],
) -> tuple[set[tuple[str, ...]], set[tuple[str, ...]], bool]:
    key = entry.key
    if key in existing_by_key:
        if key not in allowed and entry.pair not in allowed:
            return set(), set(), True
        selected = {stored_key(current) for current in existing_by_key[key]}
        added = {stored_key(entry)} if stored_key(entry) in existing_by_stored else selected
        collided = existing_accents.get(entry.pair, set()) - selected if entry.positions else set()
        if collided and entry.pair not in allowed:
            return set(), set(), True
        return added, collided, False
    if not entry.positions:
        return set(), set(), False
    collided = existing_accents.get(entry.pair, set())
    if collided and entry.pair not in allowed:
        return set(), set(), True
    return set(), collided, False


def requests(path: Path):
    with local_path(path).open("rb") as file:
        while line := file.readline(_ROW_BYTES + 1):
            if len(line) > _ROW_BYTES:
                raise InvalidInput
            row = _decode(line)
            if (
                not isinstance(row, dict)
                or set(row) != {"id", "query"}
                or not all(isinstance(s, str) for s in row.values())
                or not 1 <= len(row["id"]) <= 128
            ):
                raise InvalidInput
            try:
                row["id"].encode()
                row["query"].encode()
            except UnicodeError as error:
                raise InvalidInput("Некорректная строка запроса.") from error
            yield row["id"], row["query"]


def batch(args: argparse.Namespace, config: Config) -> tuple[int, dict[str, Any]]:
    counts: Counter[str] = Counter()
    code = 0
    summary: dict[str, Any] = {"version": 1, "counts": counts, "complete": False}
    try:
        with open(local_path(args.output), "x", encoding="utf-8", opener=private_opener) as file:
            for index, (key, value) in enumerate(requests(args.input)):
                with operation("cli", "row", key):
                    status, result = pitch.run(value, config.dictionaries)
                counts[result.status] += 1
                code = max(status, code)
                if not args.problems or result.status != "found":
                    file.write(
                        json.dumps(
                            {
                                "version": 1,
                                "id": key,
                                "index": index,
                                "code": status,
                                "result": pitch.json_document(result),
                            }
                        )
                        + "\n"
                    )
                if result.diagnostic and result.diagnostic.code == "cancelled":
                    return 4, summary
        if not counts:
            raise InvalidInput
    except InvalidInput:
        return 5, summary | {"error": "invalid_input", "line": counts.total() + 1}
    except (OSError, KeyboardInterrupt):
        return 4, summary | {"error": "io_or_cancelled"}
    return code, summary | {"complete": True}


def doctor(config: Config, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    root = resources_dir()
    assets = [
        "configuration/configuration.js",
        "configuration/configuration.css",
        "configuration/index.html",
        *(f"card-pitch/{name}" for name in ASSET_NAMES),
    ]
    missing = [
        file for file in assets if not (root / file).is_file() or not (root / file).stat().st_size
    ]
    path = config.dictionaries.data_dir
    service = DictionaryService(Path(path) if path else None)
    from importlib.metadata import PackageNotFoundError, version

    try:
        installed = version("anki-toolkit")
    except PackageNotFoundError:
        installed = None
    from anki_toolkit.audio.service import local

    effective = config.to_mapping()
    effective["audio"]["endpoint"] = None
    effective["audio"]["executable"] = None
    effective["dictionaries"]["data_dir"] = None
    origins = {
        f"{section}.{key}": "file"
        if f"{section}.{key}" in getattr(args, "explicit", ())
        else "default"
        for section, values in effective.items()
        if isinstance(values, dict)
        for key in values
    }
    if args.data_dir:
        origins["dictionaries.data_dir"] = "override"
    directory = "configured" if path else "unset"
    info: dict[str, Any] = {
        "audio": local(config.audio),
        "installed": installed,
        "origins": origins,
        "effective": effective,
        "version": 1,
        "package": __version__,
        "module": __package__,
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "missing_resources": missing,
        "configuration": "file" if args.config else "defaults",
        "data_dir": "override" if args.data_dir else directory,
    }
    try:
        info["sources"] = [
            {
                "id": s.source.id,
                "revision": s.archive.index.revision,
                "capabilities": s.source.capabilities,
                "priority": s.priority,
                "state": s.state,
                "issue": s.issue,
                "format": s.source.format,
            }
            for s in service.list()
        ]
        with service.pitch_snapshot() as snapshot:
            info["generation"] = sha256(repr(snapshot.generation).encode()).hexdigest()
    except DictionaryError as error:
        return 4, info | {"ready": False, "reason": error.kind}
    ready = (
        bool(info["sources"])
        and all(s["state"] == "installed" for s in info["sources"])
        and not missing
        and installed == __version__
    )
    return (0 if ready else 4), info | {"ready": ready}
