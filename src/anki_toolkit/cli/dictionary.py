"""Аргументы и представление результатов словарных команд."""

import argparse
import re
from collections.abc import Callable
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Any

from anki_toolkit.core.config import DictionariesConfig

EXIT_NOT_FOUND = 3
EXIT_UNAVAILABLE = 4
EXIT_INVALID = 5


def _public_dict(fields: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(fields)
    for key in ("index_url", "download_url", "origin", "url"):
        if isinstance(value := result.get(key), str):
            location = value.partition("#")[0].partition("?")[0]
            result[key] = re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)[^/]*@", r"\1", location)
    return result


_public = partial(asdict, dict_factory=_public_dict)


def add_commands(
    parser: argparse.ArgumentParser, add_common: Callable[[argparse.ArgumentParser], None]
) -> None:
    actions = parser.add_subparsers(dest="dictionary_command", metavar="<действие>", required=True)
    for name, description in (
        ("catalog", "показать каталог источников"),
        ("list", "показать установленные источники"),
        ("import", "проверить и импортировать локальный ZIP"),
        ("install", "скачать и установить источник из каталога"),
        ("verify", "проверить ZIP или установленный словарь"),
        ("lookup", "найти акценты по написанию и чтению"),
        ("check-updates", "проверить наличие новых публикаций"),
        ("update", "применить проверенную публикацию"),
        ("rebuild", "восстановить поисковый индекс"),
        ("remove", "удалить установленный источник"),
        ("priority", "показать или задать порядок поиска"),
    ):
        command = actions.add_parser(name, help=description, description=description)
        add_common(command)
        if name == "import":
            command.add_argument("archive", type=Path, metavar="ARCHIVE")
            command.add_argument("--id", metavar="ID", help="устойчивый ID источника")
            command.add_argument("--replace", action="store_true", help="подтвердить замену ZIP")
        elif name == "verify":
            target = command.add_mutually_exclusive_group(required=True)
            target.add_argument("--archive", type=Path, metavar="ARCHIVE", help="локальный ZIP")
            target.add_argument("--id", metavar="ID", help="установленный источник")
        elif name == "lookup":
            command.add_argument("--term", required=True, metavar="TERM", help="написание")
            command.add_argument("--reading", required=True, metavar="READING", help="чтение")
        elif name == "priority":
            command.add_argument(
                "ids", nargs="*", metavar="ID", help="все ID от высшего приоритета"
            )
        elif name == "check-updates":
            command.add_argument("id", nargs="?", metavar="ID", help="проверить один источник")
        elif name in {"install", "update", "rebuild", "remove"}:
            command.add_argument("id", metavar="ID")
            if name == "update":
                command.add_argument(
                    "--replace",
                    action="store_true",
                    help="подтвердить замену содержимого с той же ревизией",
                )


def run(args: argparse.Namespace, config: DictionariesConfig) -> tuple[int, dict[str, Any]]:
    from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind

    service = DictionaryService(Path(config.data_dir) if config.data_dir is not None else None)
    try:
        match args.dictionary_command:
            case "catalog":
                return 0, {"sources": [_public(item) for item in service.catalog()]}
            case "list":
                return 0, {"installations": [_public(item) for item in service.list()]}
            case "import":
                result = service.import_archive(
                    args.archive,
                    source_id=args.id,
                    replace_existing=args.replace,
                )
                return 0, _public(result)
            case "install":
                return 0, _public(service.install(args.id))
            case "verify":
                if args.archive is not None:
                    return 0, {
                        "valid": True,
                        "archive": _public(service.verify_archive(args.archive)),
                    }
                return 0, {"valid": True, "installation": _public(service.verify(args.id))}
            case "lookup":
                found = service.lookup(args.term, args.reading)
                code = {
                    "match": 0,
                    "not_found": EXIT_NOT_FOUND,
                    "reading_mismatch": EXIT_NOT_FOUND,
                    "no_dictionary": EXIT_UNAVAILABLE,
                }[found.status]
                return code, asdict(found)
            case "check-updates":
                checks = service.check_updates(args.id)
                code = max(
                    (_error_code(item.error["kind"]) for item in checks if item.error), default=0
                )
                return code, {"updates": [asdict(item) for item in checks]}
            case "update":
                updated = service.update(args.id, replace_same_revision=args.replace)
                error = updated.check.error
                code = _error_code(error["kind"]) if error and updated.result is None else 0
                return code, _public(updated)
            case "rebuild":
                return 0, _public(service.rebuild(args.id))
            case "remove":
                return 0, {"status": "removed", "installation": _public(service.remove(args.id))}
            case "priority":
                return 0, {"order": service.priority(tuple(args.ids) if args.ids else None)}
        raise AssertionError(args.dictionary_command)
    except KeyboardInterrupt:
        error = DictionaryError(ErrorKind.CANCELLED, "Словарная операция отменена.")
        return EXIT_UNAVAILABLE, {"error": error.to_json()}
    except DictionaryError as error:
        return _error_code(error.kind), {"error": error.to_json()}


def _error_code(kind: str | None) -> int:
    """Код завершения по машинному `kind`; документированные значения 0–5 не меняются."""
    from anki_toolkit.dictionaries import ErrorKind

    try:
        category = ErrorKind(kind)
    except ValueError:
        return EXIT_UNAVAILABLE
    return EXIT_INVALID if category in _INVALID_KINDS else EXIT_UNAVAILABLE


# Единственный источник классификации: всё, что не перечислено здесь, требует отдельного кода 4.
_INVALID_KINDS = frozenset(
    {
        "invalid_archive",
        "archive_corrupt",
        "storage_corrupt",
        "schema_unsupported",
        "metadata_mismatch",
        "index_mismatch",
        "unsafe_url",
        "integrity",
        "conflict",
        "invalid_input",
    }
)
