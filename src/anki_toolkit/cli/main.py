"""CLI ``anki-toolkit``: показ и проверка конфигурации."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from anki_toolkit._version import __version__
from anki_toolkit.core.config import Config, default_config, load_config_file
from anki_toolkit.core.errors import ConfigError

EXIT_OK = 0
EXIT_CONFIG_ERROR = 1


def installed_version() -> str:
    """Версия установленных метаданных с запасным значением из дерева исходников."""
    try:
        return version("anki-toolkit")
    except PackageNotFoundError:
        return __version__


def build_parser() -> argparse.ArgumentParser:
    """Собрать разборщик аргументов."""
    parser = argparse.ArgumentParser(
        prog="anki-toolkit",
        description="Инструменты для Anki: конфигурация и будущие компоненты.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"anki-toolkit {installed_version()}",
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
        command.add_argument(
            "-c",
            "--config",
            type=Path,
            metavar="PATH",
            help="явный локальный файл конфигурации",
        )
        command.add_argument(
            "--data-dir",
            type=Path,
            metavar="PATH",
            help="переопределить dictionaries.data_dir",
        )
        command.add_argument(
            "--json",
            action="store_true",
            help="вывести один JSON-документ в stdout",
        )
    return parser


def _resolve_config(args: argparse.Namespace) -> Config:
    """Прочитать файл (если задан) и наложить явные переопределения CLI."""
    config = default_config() if args.config is None else load_config_file(args.config)
    if args.data_dir is None:
        return config
    overrides = config.to_mapping()
    overrides["dictionaries"]["data_dir"] = str(args.data_dir)
    return Config.from_mapping(overrides, source="<cli>")


def _flatten(mapping: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    """Плоский список пар ``dotted.key`` → значение в порядке схемы."""
    items: list[tuple[str, Any]] = []
    for key, value in mapping.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, Mapping):
            items.extend(_flatten(value, name))
        else:
            items.append((name, value))
    return items


def _format_value(value: Any) -> str:
    """Человекочитаемое значение: ``null`` для отсутствия, иначе JSON-форма."""
    return "null" if value is None else json.dumps(value, ensure_ascii=False)


def _print_json(document: Mapping[str, Any]) -> None:
    """Единственный JSON-документ в stdout, без служебного текста."""
    sys.stdout.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")


def _print_error(error: ConfigError, *, as_json: bool) -> None:
    """Ошибка всегда в stderr; в JSON-режиме в stdout уходит только документ ошибки."""
    if as_json:
        _print_json({"error": error.to_json()})
        return
    detail = f" ({error.parameter})" if error.parameter else ""
    sys.stderr.write(f"ошибка конфигурации{detail}: {error.message}\n")


def _run(args: argparse.Namespace) -> int:
    """Выполнить команду; ожидаемые ошибки конфигурации дают код 1."""
    as_json = bool(getattr(args, "json", False))
    try:
        config = _resolve_config(args)
    except ConfigError as error:
        _print_error(error, as_json=as_json)
        return EXIT_CONFIG_ERROR

    if args.config_command == "show":
        if as_json:
            _print_json(config.to_mapping())
        else:
            for name, value in _flatten(config.to_mapping()):
                sys.stdout.write(f"{name} = {_format_value(value)}\n")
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
    return _run(args)


if __name__ == "__main__":
    raise SystemExit(main())
