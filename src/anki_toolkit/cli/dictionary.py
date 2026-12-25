"""Аргументы и представление результатов словарных команд."""

import argparse
import re
from collections.abc import Callable
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any

from anki_toolkit.core.config import DictionariesConfig
from anki_toolkit.core.text import normalize_kana_width

from .arguments import local_path

if TYPE_CHECKING:
    from anki_toolkit.dictionaries import DictionaryService
    from anki_toolkit.dictionaries.user import UserEntry

EXIT_NOT_FOUND = 3
EXIT_UNAVAILABLE = 4
EXIT_INVALID = 5


def _public_dict(fields: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(fields)
    if "capabilities" in result:
        result["capability"] = result["capabilities"][0]
    for key in ("index_url", "download_url", "origin", "url"):
        if isinstance(value := result.get(key), str):
            location = value.partition("#")[0].partition("?")[0]
            result[key] = re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*://)[^/]*@", r"\1", location)
    return result


_public = partial(asdict, dict_factory=_public_dict)
match_payload = partial(
    asdict,
    dict_factory=lambda fields: {key: value for key, value in fields if key != "user_contours"},
)


def _source_arguments(command: argparse.ArgumentParser, name: str) -> None:
    if name == "import":
        command.add_argument("archive", type=Path, metavar="ARCHIVE")
        command.add_argument(
            "--id",
            metavar="ID",
            help="устойчивый ID источника; tatoeba-jpn подтверждает японскую выгрузку Tatoeba",
        )
        command.add_argument("--replace", action="store_true", help="подтвердить замену данных")
    elif name == "verify":
        target = command.add_mutually_exclusive_group(required=True)
        target.add_argument("--archive", type=Path, metavar="ARCHIVE", help="локальный файл")
        target.add_argument("--id", metavar="ID", help="установленный источник")
    elif name == "frequency":
        command.add_argument("--term", required=True, help="лемма или последовательность")
        command.add_argument("--unit", choices=("word", "expression"), default="word")
    elif name == "lookup":
        command.add_argument("--term", required=True, metavar="TERM", help="написание")
        command.add_argument("--reading", required=True, metavar="READING", help="чтение")
    elif name == "priority":
        command.add_argument("ids", nargs="*", metavar="ID", help="все ID от высшего приоритета")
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


def add_commands(
    parser: argparse.ArgumentParser, add_common: Callable[[argparse.ArgumentParser], None]
) -> None:
    actions = parser.add_subparsers(dest="dictionary_command", metavar="<действие>", required=True)
    for name, description in (
        ("catalog", "показать каталог источников"),
        ("list", "показать установленные источники"),
        ("import", "проверить и импортировать архив, XML JMdict или частотный TSV"),
        ("install", "скачать и установить источник из каталога"),
        ("verify", "проверить исходный файл или установленный словарь"),
        ("frequency", "найти частотные наблюдения по корпусам"),
        ("lookup", "найти акценты по написанию и чтению"),
        ("check-updates", "проверить наличие новых публикаций"),
        ("update", "применить проверенную публикацию"),
        ("rebuild", "восстановить поисковый индекс"),
        ("remove", "удалить установленный источник"),
        ("priority", "показать или задать порядок поиска"),
    ):
        command = actions.add_parser(name, help=description, description=description)
        add_common(command)
        _source_arguments(command, name)
    user = actions.add_parser("user", help="пользовательские словарные записи")
    entries = user.add_subparsers(dest="user_command", metavar="<действие>", required=True)
    for action, description in (
        ("export", "выгрузить личные записи"),
        ("import", "проверить или применить набор записей"),
        ("list", "показать записи"),
        ("add", "добавить запись"),
        ("edit", "изменить запись"),
        ("remove", "удалить запись"),
        ("preview", "проверить морный контур перед сохранением"),
        ("identify-contours", "указать известную семантику сохранённого архива"),
    ):
        command = entries.add_parser(action, help=description, description=description)
        add_common(command)
        if action == "export":
            command.add_argument("--output", type=local_path, required=True)
        elif action == "import":
            command.add_argument("--input", type=local_path, required=True)
            command.add_argument("--apply", action="store_true")
            command.add_argument("--replace", nargs=2, action="append", default=[])
        elif action == "identify-contours":
            command.add_argument("--sha256", required=True, help="SHA-256 установленного архива")
            command.add_argument("--semantics", required=True, choices=("legacy", "current"))
        elif action != "list":
            command.add_argument("term", metavar="НАПИСАНИЕ")
            command.add_argument("reading", metavar="ЧТЕНИЕ", nargs="?", default="")
            command.add_argument("--unit", choices=("word", "expression"), default="word")
            command.add_argument(
                "--pos", help="часть речи; для edit/remove — часть речи исходной записи"
            )
            command.add_argument(
                "--sublemma",
                help="подтип леммы; для edit/remove — подтип исходной записи",
            )
        if action in {"add", "edit", "preview"}:
            score = command.add_mutually_exclusive_group()
            score.add_argument("--frequency", type=int)
            accent = command.add_mutually_exclusive_group()
            if action == "edit":
                score.add_argument("--clear-frequency", action="store_true")
                accent.add_argument("--clear-accent", action="store_true")
            accent.add_argument(
                "--position",
                action="append",
                metavar="H/L",
                help="тон каждой моры, с дополнительным следующим тоном, или позиция падения",
            )
        if action == "edit":
            command.add_argument("--term", dest="new_term", metavar="НАПИСАНИЕ")
            command.add_argument("--reading", dest="new_reading", metavar="ЧТЕНИЕ")
            pos = command.add_mutually_exclusive_group()
            pos.add_argument("--new-pos", dest="new_pos", metavar="ЧАСТЬ_РЕЧИ")
            pos.add_argument("--clear-pos", action="store_true", help="удалить часть речи")
            sublemma = command.add_mutually_exclusive_group()
            sublemma.add_argument("--new-sublemma", dest="new_sublemma", metavar="ПОДТИП")
            sublemma.add_argument(
                "--clear-sublemma", action="store_true", help="удалить подтип леммы"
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
            case "frequency":
                results = service.lookup_frequency(args.term, unit=args.unit)
                return 0, {
                    "term": args.term,
                    "unit": args.unit,
                    "results": [_public(item) for item in results],
                }
            case "lookup":
                found = service.lookup(args.term, args.reading)
                code = {
                    "match": 0,
                    "not_found": EXIT_NOT_FOUND,
                    "reading_mismatch": EXIT_NOT_FOUND,
                    "no_dictionary": EXIT_UNAVAILABLE,
                }[found.status]
                return code, match_payload(found)
            case "check-updates":
                checks = service.check_updates(args.id)
                code = max(
                    (error_code(item.error["kind"]) for item in checks if item.error), default=0
                )
                return code, {"updates": [asdict(item) for item in checks]}
            case "update":
                updated = service.update(args.id, replace_same_revision=args.replace)
                error = updated.check.error
                code = error_code(error["kind"]) if error and updated.result is None else 0
                return code, _public(updated)
            case "rebuild":
                return 0, _public(service.rebuild(args.id))
            case "remove":
                return 0, {"status": "removed", "installation": _public(service.remove(args.id))}
            case "priority":
                return 0, {"order": service.priority(tuple(args.ids) if args.ids else None)}
            case "user" if args.user_command in {"export", "import"}:
                from .engineering import transfer

                return transfer(args, service)
            case "user":
                return _user_command(args, service)
        raise AssertionError(args.dictionary_command)
    except KeyboardInterrupt:
        error = DictionaryError(ErrorKind.CANCELLED, "Словарная операция отменена.")
        return EXIT_UNAVAILABLE, {"error": error.to_json()}
    except DictionaryError as error:
        return error_code(error.kind), {"error": error.to_json()}


def _user_command(
    args: argparse.Namespace, service: "DictionaryService"
) -> tuple[int, dict[str, Any]]:
    action = args.user_command
    if action == "list":
        return 0, {"entries": [asdict(item) for item in service.user_entries()]}
    if action == "identify-contours":
        service.set_user_contour_semantics(args.sha256, args.semantics)
        return 0, {"status": "identified", "sha256": args.sha256, "semantics": args.semantics}
    previous = None
    if action in {"edit", "remove"}:
        previous = _previous_entry(args, service)
        if previous is None:
            return EXIT_NOT_FOUND, {"status": "not_found"}
        if action == "remove":
            service.remove_user_entry(previous)
            return 0, {"status": "removed", "entry": asdict(previous)}
    draft = _user_draft(args, previous)
    if action == "preview":
        return 0, _user_preview(draft)
    entry = service.save_user_entries((draft,), previous=previous)[0]
    return 0, {"status": "saved", "entry": asdict(entry)}


def _previous_entry(args: argparse.Namespace, service: "DictionaryService") -> "UserEntry | None":
    from anki_toolkit.dictionaries import DictionaryError, ErrorKind
    from anki_toolkit.dictionaries.user import UserEntry

    key = UserEntry(args.term, args.reading, (), None, args.unit, args.pos, args.sublemma).key
    candidates = [item for item in service.user_entries() if item.key == key]
    if args.pos is not None:
        exact = [item for item in candidates if item.pos == args.pos]
        if exact:
            candidates = exact
    if len(candidates) > 1:
        raise DictionaryError(
            ErrorKind.CONFLICT, "Найдено несколько личных записей; уточните часть речи."
        )
    return candidates[0] if candidates else None


def _user_draft(args: argparse.Namespace, previous: "UserEntry | None") -> "UserEntry":
    from anki_toolkit.dictionaries import DictionaryError, ErrorKind
    from anki_toolkit.dictionaries.user import validated

    term, reading, positions, frequency = _draft_values(args, previous)
    clear_refinements = args.user_command == "edit" and frequency is None
    pos, sublemma = _draft_refinements(args, previous)
    if clear_refinements:
        if args.user_command == "edit" and (
            args.new_pos is not None or args.new_sublemma is not None
        ):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Уточнения требуют частотности.")
        pos = sublemma = None
    try:
        return validated(
            term,
            reading,
            positions,
            frequency,
            args.unit,
            pos,
            sublemma,
        )
    except ValueError as error:
        raise DictionaryError(ErrorKind.INVALID_INPUT, str(error)) from error


def _draft_refinements(
    args: argparse.Namespace, previous: "UserEntry | None"
) -> tuple[str | None, str | None]:
    if previous is None:
        return args.pos, args.sublemma
    pos = previous.pos if args.new_pos is None else args.new_pos
    sublemma = previous.sublemma if args.new_sublemma is None else args.new_sublemma
    if args.clear_pos:
        pos = None
    if args.clear_sublemma:
        sublemma = None
    return pos, sublemma


def _draft_values(
    args: argparse.Namespace, previous: "UserEntry | None"
) -> tuple[str, str, tuple[int | str, ...], int | None]:
    positions = tuple(
        int(item) if re.fullmatch(r"\d{1,9}", item, re.ASCII) else item
        for item in (args.position or [])
    )
    frequency = args.frequency
    if previous:
        if not positions and not args.clear_accent:
            positions = previous.positions
        if frequency is None and not args.clear_frequency:
            frequency = previous.frequency
    term = args.new_term if previous and args.new_term is not None else args.term
    reading = args.new_reading if previous and args.new_reading is not None else args.reading
    return term, reading, positions, frequency


def _user_preview(draft: "UserEntry") -> dict[str, Any]:
    from anki_toolkit.modules.pitch_accent import interpret, segment_morae

    morae = segment_morae(normalize_kana_width(draft.reading)) if draft.positions else ()
    return {
        "entry": asdict(draft),
        "morae": [asdict(mora) for mora in morae],
        "contours": [asdict(interpret(item, len(morae))) for item in draft.positions],
    }


def error_code(kind: str | None) -> int:
    """Код завершения по машинному `kind`; документированные значения 0–5 не меняются."""
    from anki_toolkit.dictionaries import ErrorKind

    try:
        category = ErrorKind(kind)
    except ValueError:
        return EXIT_UNAVAILABLE
    if category in {
        ErrorKind.INVALID_ARCHIVE,
        ErrorKind.ARCHIVE_CORRUPT,
        ErrorKind.STORAGE_CORRUPT,
        ErrorKind.SCHEMA_UNSUPPORTED,
        ErrorKind.METADATA_MISMATCH,
        ErrorKind.INDEX_MISMATCH,
        ErrorKind.UNSAFE_URL,
        ErrorKind.INTEGRITY,
        ErrorKind.CONFLICT,
        ErrorKind.INVALID_INPUT,
    }:
        return EXIT_INVALID
    return EXIT_UNAVAILABLE
