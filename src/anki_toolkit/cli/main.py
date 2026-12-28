"""CLI ``anki-toolkit``: конфигурация, словари и анализ акцента."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

from anki_toolkit._version import __version__
from anki_toolkit.core.config import DEFAULT_MAPPING, Config, default_config, load_config_file
from anki_toolkit.core.errors import ConfigError

from . import audio, dictionary, pitch
from .arguments import InvalidInput, local_path

if TYPE_CHECKING:
    from anki_toolkit.modules.frequency import Result

EXIT_OK = 0
EXIT_CONFIG_ERROR = 1
EXIT_USAGE_ERROR = 2

# Сообщения argparse приходят на английском; ниже — только те, что CLI реально порождает.
_USAGE_MESSAGES = (
    (re.compile(r"argument (.+): expected one argument"), "аргумент {0}: ожидается одно значение"),
    (re.compile(r"expected one argument"), "ожидается одно значение"),
    (
        re.compile(r"argument (.+): expected at most one argument"),
        "аргумент {0}: ожидается не более одного значения",
    ),
    (re.compile(r"expected at most one argument"), "ожидается не более одного значения"),
    (
        re.compile(r"the following arguments are required: (.+)"),
        "не указаны обязательные аргументы: {0}",
    ),
    (re.compile(r"unrecognized arguments: (.+)"), "неизвестные аргументы: {0}"),
    (
        re.compile(r"one of the arguments (.+) is required"),
        "требуется один из аргументов: {0}",
    ),
    (
        re.compile(r"argument (.+): not allowed with argument (.+)"),
        "аргумент {0} несовместим с аргументом {1}",
    ),
    # Явное значение у булева флага: --json=false.
    (
        re.compile(r"argument (.+): ignored explicit argument (.+)"),
        "аргумент {0}: явное значение {1} не допускается",
    ),
)

# Сообщение о недопустимом значении разбирается без регулярного выражения:
# три жадные группы с разделителями, которые могут встречаться во входных
# значениях, дают сверхлинейный перебор с возвратом при неуспешном сопоставлении.
_INVALID_CHOICE_TEMPLATE = "аргумент {0}: недопустимое значение {1} (допустимо: {2})"
_ARGUMENT_PREFIX = "argument "
_VALUE_SEPARATOR = ": invalid choice: "
_OPTIONS_SEPARATOR = " (choose from "


def _printable(text: str) -> str:
    """Экранировать управляющие символы: недоверенный текст не должен управлять терминалом."""

    def escape(char: str) -> str:
        if char.isprintable():
            return char
        return f"\\x{ord(char):02x}" if ord(char) < 0x100 else f"\\u{ord(char):04x}"

    return "".join(escape(char) for char in text)


class _ArgumentParser(argparse.ArgumentParser):
    """Разборщик с русской справкой и русской диагностикой использования."""

    def __init__(self, **kwargs: Any) -> None:
        # Справка добавляется вручную: стандартный ключ argparse описывается по-английски.
        kwargs.setdefault("add_help", False)
        super().__init__(**kwargs)
        self._positionals.title = "позиции"
        self._optionals.title = "ключи"
        self.add_argument("-h", "--help", action="help", help="показать эту справку и выйти")

    # Python 3.15 передаёт сюда готовый formatter: сигнатура принимает его
    # прозрачно, чтобы переопределение оставалось совместимым с базовым методом.
    def format_usage(self, *args: Any, **kwargs: Any) -> str:
        return super().format_usage(*args, **kwargs).replace("usage: ", "использование: ", 1)

    def format_help(self, *args: Any, **kwargs: Any) -> str:
        return super().format_help(*args, **kwargs).replace("usage: ", "использование: ", 1)

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        # Текст ошибки содержит аргументы командной строки: в терминал он идёт экранированным.
        self.exit(
            EXIT_USAGE_ERROR,
            f"{self.prog}: ошибка: {_printable(_localize_usage_message(message))}\n",
        )


def _localize_usage_message(message: str) -> str:
    """Перевести стандартное сообщение argparse, сохранив машинные значения внутри него."""
    invalid_choice = _split_invalid_choice(message)
    if invalid_choice is not None:
        return _INVALID_CHOICE_TEMPLATE.format(*invalid_choice)
    for pattern, template in _USAGE_MESSAGES:
        matched = pattern.fullmatch(message)
        if matched:
            return template.format(*matched.groups())
    return message


def _split_invalid_choice(message: str) -> tuple[str, str, str] | None:
    """Разделить ``argument X: invalid choice: V (choose from C)`` на три захвата."""
    # Перевод строки не пропускала точка прежнего шаблона, поэтому формат не распознан.
    if "\n" in message or not message.startswith(_ARGUMENT_PREFIX):
        return None
    # Разделитель структуры ищется первым: недопустимое значение — это repr строки,
    # и такая же подстрока внутри него принадлежит значению, а не структуре сообщения.
    value_at = message.find(_VALUE_SEPARATOR, len(_ARGUMENT_PREFIX))
    if value_at <= len(_ARGUMENT_PREFIX):
        return None
    value_start = value_at + len(_VALUE_SEPARATOR)
    options_at = _quoted_literal_end(message, value_start)
    if options_at is None or not message.startswith(_OPTIONS_SEPARATOR, options_at):
        return None
    if not message.endswith(")"):
        return None
    choices_start = options_at + len(_OPTIONS_SEPARATOR)
    if choices_start >= len(message) - 1:
        return None
    return (
        message[len(_ARGUMENT_PREFIX) : value_at],
        message[value_start:options_at],
        message[choices_start:-1],
    )


def _quoted_literal_end(message: str, start: int) -> int | None:
    """Позиция сразу после закрывающей кавычки repr строки, начинающегося с ``start``."""
    if message[start : start + 1] not in {"'", '"'}:
        return None
    quote = message[start]
    position = start + 1
    while position < len(message):
        char = message[position]
        # Обратная косая черта экранирует следующий символ, включая саму кавычку.
        if char == "\\":
            position += 2
            continue
        if char == quote:
            return position + 1
        position += 1
    return None


def build_parser() -> argparse.ArgumentParser:
    """Собрать разборщик аргументов."""
    parser = _ArgumentParser(
        prog="anki-toolkit",
        description="Инструменты для Anki: конфигурация, локальные словари и анализ акцента.",
    )
    # Версия берётся из единственного источника; согласованность метаданных
    # установленного дистрибутива проверяется на артефакте сборки, а не здесь.
    parser.add_argument(
        "--version",
        action="version",
        version=f"anki-toolkit {__version__}",
        help="показать версию и выйти",
    )

    commands = parser.add_subparsers(dest="command", metavar="<команда>", required=True)
    config = commands.add_parser("config", help="работа с конфигурацией")
    config_commands = config.add_subparsers(
        dest="config_command", metavar="<действие>", required=True
    )

    for name, help_text in (
        ("show", "показать эффективную конфигурацию"),
        ("validate", "проверить конфигурацию"),
    ):
        command = config_commands.add_parser(name, help=help_text)
        _add_common_options(command)
    for action in ("set", "reset"):
        edit = config_commands.add_parser(action)
        edit.add_argument("key")
        if action == "set":
            edit.add_argument("value")
        edit.add_argument("-c", "--config", type=local_path, required=True)
        edit.add_argument("--json", action="store_true")
        edit.set_defaults(data_dir=None)
    _add_common_options(commands.add_parser("doctor", help="проверить локальное окружение"))
    audio.add_commands(
        commands.add_parser("audio", help="движок, голоса, синтез и обработка аудио"),
        _add_common_options,
    )
    dictionary.add_commands(
        commands.add_parser("dictionary", help="работа с локальными словарями"),
        _add_common_options,
    )
    frequency = commands.add_parser("frequency", help="оценить частотность слова или выражения")
    frequency.add_argument("text", help="японский текст")
    frequency.add_argument("--unit", choices=("auto", "word", "expression"), default="auto")
    frequency.add_argument("--reading", help="чтение леммы")
    frequency.add_argument("--pos", help="часть речи UniDic")
    frequency.add_argument("--sublemma", help="подтип леммы UniDic")
    _add_common_options(frequency)
    pitch.add_commands(
        commands.add_parser("pitch", help="анализ японского тонального акцента"),
        _add_common_options,
    )
    return parser


def _add_common_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "-c", "--config", type=Path, metavar="PATH", help="явный локальный файл конфигурации"
    )
    command.add_argument(
        "--data-dir", type=Path, metavar="PATH", help="переопределить dictionaries.data_dir"
    )
    command.add_argument("--json", action="store_true", help="вывести один JSON-документ в stdout")


def _resolve_config(args: argparse.Namespace) -> Config:
    """Прочитать файл (если задан) и наложить явные переопределения CLI."""
    overrides = {} if args.data_dir is None else {"dictionaries": {"data_dir": str(args.data_dir)}}
    if args.command == "audio":
        audio = {
            k: v for k, v in vars(args).items() if k in DEFAULT_MAPPING["audio"] and v is not None
        }
        if audio.get("endpoint") == "":
            audio["endpoint"] = None
        overrides["audio"] = audio
    if args.config is None:
        return Config.from_mapping(default_config().to_mapping() | overrides, source="<cli>")
    # Переопределение применяется до валидации: иначе корректный --data-dir не смог бы
    # исправить некорректное значение файла, хотя приоритет у него выше.
    if args.command == "doctor":
        args.explicit = set()
        return load_config_file(args.config, overrides=overrides, explicit=args.explicit)
    return load_config_file(args.config, overrides=overrides)


def _flatten(mapping: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    """Плоский список пар «имя параметра → значение» в порядке схемы."""
    items: list[tuple[str, Any]] = []
    for key, value in mapping.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            items.extend(_flatten(value, name))
        else:
            items.append((name, value))
    return items


def _print_json(document: Mapping[str, Any]) -> None:
    """Единственный JSON-документ в stdout, без служебного текста."""
    sys.stdout.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")


def _mutation_report(report: dict[str, Any]) -> None:
    try:
        _print_json(report)
        sys.stdout.flush()
    except OSError:
        sys.stderr.write(
            json.dumps({"version": 1, "applied": report["applied"], "error": "report_failed"})
            + "\n"
        )
        raise


def _print_error(error: ConfigError, *, as_json: bool) -> None:
    """В JSON-режиме документ ошибки уходит в stdout, иначе сообщение печатается в stderr."""
    if as_json:
        _print_json({"error": error.to_json()})
        return
    # Сообщение и параметр содержат данные из файла и аргументов: в человеческом режиме
    # они идут в терминал, поэтому управляющие символы экранируются.
    detail = f" ({_printable(error.parameter)})" if error.parameter else ""
    sys.stderr.write(f"ошибка конфигурации{detail}: {_printable(error.message)}\n")


def _configured_command(args: argparse.Namespace) -> Config | int:
    if getattr(args, "config_command", None) in {"set", "reset"}:
        from . import engineering

        config = _resolve_config(args) if args.config.exists() else default_config()
        report = engineering.change(args, config)
        _mutation_report(report)
        return 0
    config = _resolve_config(args)
    from anki_toolkit.core.diagnostics import current

    if trace := current.get():
        trace.event(
            "cli",
            "config",
            file=bool(args.config),
            override=bool(args.data_dir),
            values=config.to_mapping() if trace.detailed else None,
        )
    if args.command == "doctor":
        from . import engineering

        code, report = engineering.doctor(config, args)
        _print_json(report)
        return code
    if getattr(args, "pitch_command", None) == "analyze-batch":
        from . import engineering

        code, report = engineering.batch(args, config)
        _print_json(report)
        return code
    return config


def _run_dictionary(args: argparse.Namespace, config: Config, *, as_json: bool) -> int:
    code, result = dictionary.run(args, config.dictionaries)
    if "applied" in result:
        _mutation_report(result)
    elif as_json:
        sys.stdout.write(json.dumps(result, ensure_ascii=True, indent=2) + "\n")
    elif "error" in result:
        error = result["error"]
        detail = f" ({_printable(error['location'])})" if error["location"] else ""
        sys.stderr.write(f"ошибка словаря{detail}: {_printable(error['message'])}\n")
    else:
        for line in json.dumps(result, ensure_ascii=False, indent=2).split("\n"):
            sys.stdout.write(_printable(line) + "\n")
    return code


def _run_frequency(args: argparse.Namespace, config: Config, *, as_json: bool) -> int:
    from dataclasses import asdict

    from anki_toolkit.dictionaries import DictionaryError, DictionaryService

    try:
        from anki_toolkit.modules.frequency import Analyzer, Request

        request = Request(args.text, args.unit, args.reading, args.pos, args.sublemma)
        directory = config.dictionaries.data_dir
        with DictionaryService(Path(directory) if directory else None).frequency_snapshot() as view:
            report = Analyzer(view).analyze(request)
    except ImportError:
        message = "Для анализа установите anki-toolkit[frequency]."
        if as_json:
            _print_json({"error": {"kind": "morphology_unavailable", "message": message}})
        else:
            print(message, file=sys.stderr)
        return 4
    except DictionaryError as error:
        if as_json:
            _print_json({"error": error.to_json()})
        else:
            print(_printable(error.message), file=sys.stderr)
        return dictionary.error_code(error.kind)
    if as_json:
        _print_json(asdict(report))
    else:
        _print_frequency(report)
    return EXIT_OK


def _print_frequency(report: Result) -> None:
    if report.score is not None:
        print(f"Оценка — {report.score}. {report.reason}")
    elif report.preliminary is not None:
        print(f"Предварительно — {report.preliminary}. {report.reason}")
    else:
        print(f"Нет числовой оценки ({report.status}). {report.reason}")
    for candidate in (report.identity,) if report.identity else report.candidates:
        unit = "выражение" if candidate.unit == "expression" else "слово"
        details = [unit, candidate.reading, candidate.pos, candidate.sublemma]
        if candidate.origin == "user":
            details.append("личная запись")
        text = ", ".join(item for item in details if item)
        print(_printable(f"{candidate.lemma} ({text})"))
    for e in report.evidence:
        count = e.count if e.count is not None else "—"
        print(f"{e.source} {e.status} {count}/{e.tokens or '—'} {e.unit}")


def _run_pitch(args: argparse.Namespace, config: Config, *, as_json: bool) -> int:
    code, result = pitch.run(args.field, config.dictionaries)
    if as_json:
        sys.stdout.write(
            json.dumps(pitch.json_document(result), ensure_ascii=True, indent=2) + "\n"
        )
    else:
        stream = sys.stdout if code == EXIT_OK else sys.stderr
        for line in pitch.lines(result):
            stream.write(_printable(line) + "\n")
    return code


def _run(args: argparse.Namespace) -> int:
    """Выполнить команду; ожидаемые ошибки конфигурации дают код 1."""
    as_json = bool(getattr(args, "json", False))
    try:
        result = _configured_command(args)
    except ConfigError as error:
        if args.command == "doctor":
            _print_json({"version": 1, "ready": False, "reason": "configuration"})
        else:
            _print_error(error, as_json=as_json)
        return EXIT_CONFIG_ERROR

    if isinstance(result, int):
        return result
    config = result
    if args.command == "audio":
        return audio.run(args, config)
    if args.command == "dictionary":
        return _run_dictionary(args, config, as_json=as_json)

    if args.command == "frequency":
        return _run_frequency(args, config, as_json=as_json)

    if args.command == "pitch":
        return _run_pitch(args, config, as_json=as_json)

    return _config_report(args, config, as_json=as_json)


def _config_report(args: argparse.Namespace, config: Config, *, as_json: bool) -> int:
    if args.config_command == "show":
        if as_json:
            _print_json(config.to_mapping())
        else:
            for name, value in _flatten(config.to_mapping()):
                sys.stdout.write(f"{name} = {json.dumps(value, ensure_ascii=False)}\n")
        return EXIT_OK

    if as_json:
        _print_json({"valid": True, "config": config.to_mapping()})
    else:
        sys.stdout.write("конфигурация корректна\n")
    return EXIT_OK


def _configure_streams() -> None:
    """Перевести stdout/stderr в UTF-8, чтобы русский текст не падал в cp1252-консоли."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        # errors="replace": урезанный поток не должен ронять CLI из-за одного символа.
        reconfigure(encoding="utf-8", errors="replace")


def main(argv: Sequence[str] | None = None) -> int:
    """Точка входа CLI; возвращает код выхода."""
    _configure_streams()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_request:
        # argparse уже напечатал справку или ошибку использования в нужный поток.
        return int(exit_request.code or EXIT_OK)
    try:
        if getattr(args, "detailed", False) and not args.trace_output:
            return EXIT_USAGE_ERROR
        if getattr(args, "trace_output", None) or getattr(args, "profile", None):
            from .profiling import observe

            return observe(args, _run)
        return _run(args)
    except argparse.ArgumentTypeError as error:
        sys.stderr.write(f"{error}\n")
        return EXIT_USAGE_ERROR
    except InvalidInput:
        _print_json({"version": 1, "error": "invalid_input"})
        return 5
    except (OSError, KeyboardInterrupt):
        sys.stderr.write(
            "Сбой ввода-вывода или отмена. Перед повтором проверьте состояние данных.\n"
        )
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
