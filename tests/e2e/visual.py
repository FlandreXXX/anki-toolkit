"""Сценарии, захват и сравнение кадров, запуск из корня проекта."""

import argparse
import json
import subprocess
from collections.abc import Sequence
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4

from anki_toolkit.core.paths import resources_dir

from .visual_images import compare, contact_sheet, open_frame
from .visual_scenarios import NATIVE_SCENARIOS, SCENARIOS

_HARNESS = Path(__file__).parent
_INPUT_FILES = ("anki", "wheel", "requirements", "kanjium", "jmdict", "package", "words")


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"В файле ожидается объект JSON: {path}")
    return value


def _write(path: Path, value: object) -> None:
    serialized = json.dumps(value, ensure_ascii=False, indent=2)
    path.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _head() -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=_HARNESS, capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _inputs(file: Path | None) -> dict[str, Any]:
    if file is None:
        return {}
    values = _read(file)
    for name in (*_INPUT_FILES, "wheelhouse", "crowdanki"):
        if name in values:
            target = Path(values[name])
            values[name] = (file.parent / target).resolve()
    return values


def _native(
    args: argparse.Namespace, settings: dict[str, Any], inputs: dict[str, Any]
) -> list[Path]:
    if not args.image:
        raise ValueError("Для режима native укажите Docker-образ через --image.")
    required = ("anki", "wheel", "wheelhouse", "requirements", "kanjium", "jmdict", "package")
    missing = [key for key in required if key not in inputs]
    if missing:
        raise ValueError("В JSON входов не заданы: " + ", ".join(missing))
    output = args.output.resolve()
    docker = ["docker"] if not args.wsl else ["wsl.exe", "-d", args.wsl, "--exec", "docker"]
    run_id = f"anki-toolkit-visual-{uuid4().hex[:12]}"

    def translate(path: Path) -> str:
        if not args.wsl:
            return str(path.resolve())
        result = subprocess.check_output(
            ["wsl.exe", "-d", args.wsl, "--exec", "wslpath", "-a", str(path.resolve())]
        )
        return result.decode("utf-8").strip()

    hashes = {key: _sha(inputs[key]) for key in _INPUT_FILES if key in inputs}
    if "crowdanki" in inputs:
        deck = inputs["crowdanki"]
        hashes["crowdanki"] = _sha(deck / "deck.json" if deck.is_dir() else deck)
    with TemporaryDirectory() as work:
        native = Path(work) / "visual.json"
        native.write_text(
            json.dumps(
                {
                    "package": "/input/package.apkg",
                    "visual": settings,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        files = {
            "anki": "/input/anki.tar.zst",
            "wheel": f"/input/{inputs['wheel'].name}",
            "wheelhouse": "/wheelhouse",
            "requirements": "/input/requirements.txt",
            "kanjium": "/input/kanjium.zip",
            "jmdict": "/input/jmdict.gz",
            "package": "/input/package.apkg",
        }
        mounts = {translate(inputs[key]): f"{path}:ro" for key, path in files.items()}
        mounts.update(
            {
                translate(native): "/input/visual.json:ro",
                translate(output): "/output",
                translate(_HARNESS): "/harness:ro",
            }
        )
        env = ["-e", "ANKI_PITCH_E2E_VISUAL_ONLY=1"]
        if "words" in inputs:
            mounts[translate(inputs["words"])] = "/input/words.json:ro"
            env.extend(["-e", "ANKI_PITCH_E2E_USER_ENTRIES=/input/words.json"])
        if args.font:
            mounts[translate(args.font)] = "/usr/share/fonts/truetype/visual-japanese.ttc:ro"
        bind = [param for path, target in mounts.items() for param in ("-v", f"{path}:{target}")]
        command = [
            *docker,
            "run",
            "--rm",
            "--network",
            "none",
            "--name",
            run_id,
            "--label",
            f"anki-toolkit.e2e={run_id}",
            *env,
            *bind,
            args.image,
            "sh",
            "/harness/run_desktop.sh",
            files["anki"],
            files["wheel"],
            files["wheelhouse"],
            files["requirements"],
            "/input/visual.json",
            "/output",
            files["kanjium"],
            files["jmdict"],
        ]
        with (output / "container.log").open("wb") as log:
            try:
                subprocess.run(
                    command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600
                )
            finally:
                own = subprocess.check_output(
                    [
                        *docker,
                        "ps",
                        "-aq",
                        "--filter",
                        f"label=anki-toolkit.e2e={run_id}",
                    ]
                ).split()
                if own:
                    subprocess.run([*docker, "rm", "-f", run_id], stdout=log, check=True)
    report = _read(output / "desktop-visual.json")
    if not report["ok"]:
        raise ValueError(report["error"])
    report.update(inputs=hashes, git_head=_head(), image=args.image)
    (output / "capture.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")
    paths = [output / frame["file"] for frame in report["frames"]]
    for path in paths:
        open_frame(path)
    return paths


def _capture(args: argparse.Namespace) -> None:
    available = SCENARIOS | (NATIVE_SCENARIOS if args.mode == "native" else {})
    names = list(available) if args.scenarios == ["all"] else args.scenarios
    if len(set(names)) != len(names) or set(names) - available.keys():
        raise ValueError(f"Выберите уникальные доступные сценарии: {', '.join(available)}")
    if args.command == "capture" and len(names) != 1:
        raise ValueError("Для команды capture нужно выбрать ровно один сценарий.")
    width, height = args.viewport
    if not (430 <= width <= 2400 and 390 <= height <= 1800 and 72 <= args.dpi <= 192):
        raise ValueError("Допустимы размеры 430×390–2400×1800 и DPI от 72 до 192.")
    inputs = _inputs(args.inputs)
    args.output.mkdir(parents=True, exist_ok=True)
    if (args.output / "capture.json").exists() or (args.output / "desktop-visual.json").exists():
        raise ValueError("Выберите отдельный каталог для нового прогона.")
    if args.mode == "native":
        settings = {
            "scenarios": names,
            "viewport": [width, height],
            "theme": args.theme,
            "dpi": args.dpi,
            "query": inputs.get("query", "まゆげ{眉毛}"),
            "card_index": inputs.get("card_index", 0),
        }
        paths = _native(args, settings, inputs)
    else:
        from .visual_browser import capture

        paths = capture(
            args.bundle, names, args.theme, (width, height), args.dpi, inputs, args.output
        )
        report_path = args.output / "capture.json"
        details = _read(report_path)
        details.update(git_head=_head(), fixture=not bool(inputs.get("words")))
        report_path.write_text(json.dumps(details, ensure_ascii=False, indent=2), "utf-8")
    sheet = args.output / "contact-sheet.png"
    if args.command == "capture-batch":
        contact_sheet(paths, sheet)
    result = {
        "mode": args.mode,
        "images": list(map(str, paths)),
        "capture": str(args.output / "capture.json"),
    }
    if sheet.is_file():
        result["contact_sheet"] = str(sheet)
    _write(args.output / "result.json", result)


def _compare(args: argparse.Namespace) -> None:
    records = [path.parent / "capture.json" for path in (args.before, args.after)]
    verified = all(path.is_file() for path in records)
    if verified:
        first, second = map(_read, records)
        keys = (
            "mode",
            "platform",
            "os",
            "chromium",
            "viewport",
            "dpi",
            "theme",
            "input_sha256",
            "inputs",
            "package_sha256",
            "font_sha256",
        )
        mismatch = [key for key in keys if first.get(key) != second.get(key)]
        if mismatch:
            raise ValueError("У кадров разные условия захвата: " + ", ".join(mismatch))
    result = compare(args.before, args.after, args.output)
    result["compared_capture_metadata"] = verified
    _write(args.output / "comparison.json", result)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list-scenarios", help="показать режимы и сценарии")
    for name, count in (("capture", 1), ("capture-batch", "+")):
        capture_parser = commands.add_parser(name, help="захватить PNG из видимого интерфейса")
        capture_parser.add_argument("--mode", choices=("chromium", "native"), required=True)
        capture_parser.add_argument("--scenarios", nargs=count, required=True)
        capture_parser.add_argument("--theme", choices=("inherit", "light", "dark"), required=True)
        capture_parser.add_argument("--viewport", nargs=2, type=int, required=True)
        capture_parser.add_argument("--dpi", type=int, required=True)
        capture_parser.add_argument("--output", type=Path, required=True)
        capture_parser.add_argument("--inputs", type=Path, help="JSON с путями к данным")
        capture_parser.add_argument(
            "--bundle",
            type=Path,
            default=resources_dir() / "configuration",
            help="каталог собранных ресурсов для Chromium",
        )
        capture_parser.add_argument("--image", help="образ Docker для native")
        capture_parser.add_argument("--wsl", help="дистрибутив Docker при запуске из Windows")
        capture_parser.add_argument("--font", type=Path, help="локальный файл шрифта для Xvfb")
    comparison = commands.add_parser("compare", help="сравнить два PNG")
    comparison.add_argument("--before", type=Path, required=True)
    comparison.add_argument("--after", type=Path, required=True)
    comparison.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        match args.command:
            case "list-scenarios":
                print(
                    json.dumps(
                        {"chromium": SCENARIOS, "native": SCENARIOS | NATIVE_SCENARIOS},
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            case "compare":
                _compare(args)
            case _:
                _capture(args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Ошибка визуальной проверки: {error}\n")


if __name__ == "__main__":
    main()
