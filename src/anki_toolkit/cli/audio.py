"""Команды управления движком и голосами."""

import argparse
import json
import sys
from collections.abc import Callable

from anki_toolkit.audio.transport import AudioError, Progress
from anki_toolkit.core.config import Config

from . import speech


def add_commands(
    parser: argparse.ArgumentParser, common: Callable[[argparse.ArgumentParser], None]
) -> None:
    commands = parser.add_subparsers(dest="action", required=True)
    for name, description in speech.COMMANDS.items():
        command = commands.add_parser(name, help=description)
        common(command)
        speech.options(command, name)
    for name, description in {
        "discover": "найти движок",
        "verify": "проверить установку и зависимости",
        "install": "установить официальный движок",
        "update-engine": "обновить управляемую установку",
        "remove": "удалить управляемую установку",
        "status": "состояние, версия и устройства",
        "pending": "показать незавершённые операции с моделями",
        "recover": "очистить подтверждённые и завершившиеся операции в журнале",
        "start": "запустить движок",
        "restart": "применить настройки и перезапустить",
        "stop": "остановить свой процесс",
        "list": "показать установленные модели",
        "info": "сведения о модели",
        "hub": "найти модель по UUID или ссылке AivisHub",
        "add": "установить .aivmx, HTTPS или модель AivisHub",
        "check": "проверить сведения об обновлении",
        "update": "обновить модель",
        "delete": "удалить модель",
        "load": "загрузить в память",
        "unload": "выгрузить из памяти",
    }.items():
        command = commands.add_parser(name, help=description)
        common(command)
        if name in ("info", "hub", "add", "check", "update", "delete", "load", "unload"):
            command.add_argument("value", metavar="SOURCE" if name == "add" else "UUID")
        for key in ("endpoint", "executable", "port", "threads", "device", "timeout"):
            command.add_argument(
                "--" + key,
                type=int if key in ("port", "threads", "timeout") else str,
                help=(
                    'переопределить audio.endpoint ("" сбрасывает сохранённый адрес)'
                    if key == "endpoint"
                    else f"переопределить audio.{key}"
                ),
            )


def progress(event: Progress) -> None:
    suffix = f" {event.completed}/{event.total or '?'} Б" if event.completed else ""
    print(event.stage + suffix, file=sys.stderr)


def run(args: argparse.Namespace, config: Config) -> int:
    from anki_toolkit.audio.service import execute

    try:
        if args.action in speech.COMMANDS:
            result = speech.run(args, config)
        else:
            result = execute(config.audio, args.action, getattr(args, "value", ""), notify=progress)
    except (AudioError, KeyboardInterrupt, ValueError, OSError) as exc:
        if isinstance(exc, AudioError):
            kind = exc.kind
        elif isinstance(exc, KeyboardInterrupt):
            kind = "cancelled"
        else:
            kind = "file" if isinstance(exc, OSError) else "input"
        result = {"error": {"kind": kind, "message": str(exc) or "Операция прервана"}}
        print(
            json.dumps(result, ensure_ascii=args.json), file=sys.stdout if args.json else sys.stderr
        )
        return 4
    print(json.dumps(result, ensure_ascii=args.json, indent=2))
    return 0
