"""Команды подготовки, синтеза и обработки одиночной записи."""

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from typing import Any

from anki_toolkit.audio.transport import AudioError
from anki_toolkit.core.config import Config

from .arguments import local_path

COMMANDS = {
    "analyze": "выбрать чтение и акцент без движка",
    "prepare": "подготовить запрос AivisSpeech",
    "synthesize": "сохранить исходный WAV",
    "generate": "синтезировать и обработать запись",
    "process": "обработать сохранённый WAV",
    "measure": "измерить MP3 или WAV",
}


def options(command: argparse.ArgumentParser, name: str) -> None:
    from anki_toolkit.audio.dsp import DEFAULT_BINS, MAX_BINS

    if name in ("measure", "process"):
        command.add_argument("input", type=local_path)
    else:
        command.add_argument("text")
        accent = command.add_mutually_exclusive_group()
        accent.add_argument("--accent", type=int, help="позиция от 0 до числа мор")
        accent.add_argument("--variant", type=int, help="индекс словарного варианта от нуля")
        accent.add_argument("--engine-accent", action="store_true", help="доверить акцент движку")
    if name != "measure":
        command.add_argument("--mode", choices=("word", "sentence"), default="word")
    if name not in ("analyze", "measure"):
        command.add_argument("--profile", dest="speech_profile", help="имя профиля")
        command.add_argument(
            "--settings", default="{}", help="параметры профиля в JSON на один вызов"
        )
        if name != "process":
            command.add_argument("--style-id", type=int, help="ID стиля из audio list")
            command.add_argument("--model", help="требуемый UUID модели")
            command.add_argument("--endpoint")
            command.add_argument("--timeout", type=int)
    if name in ("generate", "process", "measure"):
        command.add_argument(
            "--bins",
            type=int,
            default=DEFAULT_BINS,
            help=f"число интервалов огибающей, 0–{MAX_BINS}",
        )
        command.add_argument("--ffmpeg", default="ffmpeg")
        command.add_argument("--ffprobe", default="ffprobe")
    if name in ("synthesize", "generate", "process"):
        command.add_argument("-o", "--output", type=local_path, required=True)
    if name == "generate":
        command.add_argument("--raw", type=local_path, help="дополнительно сохранить исходный WAV")


def _save(path: Path, data: bytes) -> None:
    try:
        target = local_path(path)
    except argparse.ArgumentTypeError as exc:
        raise AudioError("output", str(exc)) from exc
    # Готовая запись появляется целиком, даже если другой процесс успел занять имя.
    try:
        with NamedTemporaryFile(dir=target.parent, delete_on_close=False) as stream:
            stream.write(data)
            stream.close()
            target.hardlink_to(stream.name)
    except FileExistsError:
        raise
    except OSError as exc:
        raise AudioError("file", f"Не удалось записать файл {target}: {exc}") from exc


def _check_path(path: Path, fmt: str) -> None:
    if path.exists() or path.suffix.lower() != "." + fmt:
        raise AudioError("output", f"Укажите новый файл .{fmt}: {path}")


def _profile(args: argparse.Namespace, config: Config):
    try:
        settings = json.loads(args.settings)
    except json.JSONDecodeError as exc:
        raise AudioError("input", "Параметры --settings содержат некорректный JSON") from exc
    if not isinstance(settings, dict):
        raise AudioError("input", "Параметры должны быть объектом JSON")
    settings.update(
        {k: v for k, v in vars(args).items() if k in ("style_id", "model") and v is not None}
    )
    try:
        profile = config.audio.profile(args.mode, args.speech_profile).updated(settings)
    except ValueError as exc:
        raise AudioError("input", str(exc)) from exc
    if args.action != "prepare":
        _check_path(args.output, "wav" if args.action == "synthesize" else profile.format)
    if raw := getattr(args, "raw", None):
        _check_path(raw, "wav")
        if raw == args.output:
            raise AudioError("output", "Выберите разные пути для исходной и готовой записи")
    return profile


def run(args: argparse.Namespace, config: Config) -> dict[str, Any]:
    try:
        return _run(args, config)
    except OSError as exc:
        raise AudioError("file", f"Не удалось выполнить файловую операцию: {exc}") from exc


def _run(args: argparse.Namespace, config: Config) -> dict[str, Any]:
    from anki_toolkit.audio import dsp, speech

    dsp.check_bins(getattr(args, "bins", 0))
    if args.action == "measure":
        try:
            path = local_path(args.input)
        except argparse.ArgumentTypeError as exc:
            raise AudioError("file", str(exc)) from exc
        return asdict(dsp.Processor(args.ffmpeg, args.ffprobe).measure(path, args.bins))
    if args.action == "analyze":
        return asdict(_analyze(args, config))
    profile = _profile(args, config)
    result: dict[str, Any] = {}
    if args.action == "process":
        try:
            with args.input.open("rb") as stream:
                data = stream.read(dsp.MAX_SOURCE_BYTES + 1)
        except OSError as exc:
            raise AudioError("file", f"Не удалось прочитать файл {args.input}: {exc}") from exc
        dsp.check_source_size(len(data))
    else:
        print("Подготовка произношения", file=sys.stderr)
        plan = speech.prepare(config, _analyze(args, config), profile)
        result["request"] = asdict(plan)
        if args.action == "prepare":
            return result
        print("Синтез речи", file=sys.stderr)
        start = perf_counter()
        data = speech.synthesize(plan)
        result["synthesis_seconds"] = perf_counter() - start
        if raw := getattr(args, "raw", None):
            _save(raw, data)
            result["raw"] = str(raw)
    if args.action != "synthesize":
        print("Обработка и контроль дорожки", file=sys.stderr)
        start = perf_counter()
        data, report = dsp.Processor(args.ffmpeg, args.ffprobe).process(data, profile, args.bins)
        result["processing_seconds"] = perf_counter() - start
        result["processing"] = asdict(report)
    _save(args.output, data)
    result["output"] = str(args.output)
    return result


def _analyze(args: argparse.Namespace, config: Config):
    from anki_toolkit.audio.speech import analyze

    return analyze(
        config,
        args.text,
        args.mode,
        accent=args.accent,
        variant=args.variant,
        engine_accent=args.engine_accent,
    )
