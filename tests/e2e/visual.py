"""Сценарии, захват и сравнение кадров, запуск из корня проекта."""

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from hashlib import file_digest, sha256
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4
from zipfile import ZipFile

from anki_toolkit.anki.card_pitch import ASSET_NAMES
from anki_toolkit.cli.arguments import local_path
from anki_toolkit.core.errors import ConfigError
from anki_toolkit.core.paths import resources_dir

from .desktop.live import THEMES
from .visual_images import compare, contact_sheet, open_frame
from .visual_scenarios import BROWSER_SCENARIOS, NATIVE_SCENARIOS, REPORT_SCENARIOS, SCENARIOS

_HARNESS = Path(__file__).parent
_INPUT_FILES = ("anki", "wheel", "requirements", "kanjium", "jmdict", "package", "words")
_DESKTOP_FILES = (
    "run_desktop.sh",
    "desktop_addon.py",
    "deck_reference.py",
    "visual_native.py",
    "visual_inspection.py",
    "visual_scenarios.py",
    "historical-storage.zip",
    "user_reference.py",
)


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"В файле ожидается объект JSON: {path}")
    return value


def _write(path: Path, value: object) -> None:
    serialized = json.dumps(value, ensure_ascii=False, indent=2)
    path.write_text(serialized + "\n", encoding="utf-8")
    print(serialized)


def _write_card_batch(output: Path, summary: object, registry: object) -> None:
    serialized = json.dumps(summary, ensure_ascii=False, indent=2)
    with TemporaryDirectory(dir=output.parent) as work:
        stage = Path(work)
        (stage / "card-batch.json").write_text(serialized + "\n", encoding="utf-8")
        (stage / "guid-registry.json").write_text(
            json.dumps(registry, ensure_ascii=False), encoding="utf-8"
        )
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        stage.rename(output)
    print(serialized)


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _snapshot_file(path: Path, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    copyfile(path, target)
    return target


def _wheel_assets(
    path: Path, names: tuple[str, ...], group: str = "configuration"
) -> dict[str, str]:
    with ZipFile(path) as wheel:
        return {
            name: sha256(wheel.read(f"anki_toolkit/resources/{group}/{name}")).hexdigest()
            for name in names
        }


def _source_state() -> dict[str, Any]:
    try:

        def git(*args: str) -> bytes:
            return subprocess.check_output(["git", *args], cwd=_HARNESS, stderr=subprocess.PIPE)

        paths = (":/src", ":/frontend", ":/tests/e2e", ":/pyproject.toml", ":/uv.lock")
        status = git("status", "--porcelain=v1", "--untracked-files=all", "--", *paths)
        diff = git("diff", "--binary", "HEAD", "--", *paths)
        untracked = git(
            "ls-files", "--full-name", "--others", "--exclude-standard", "-z", "--", *paths
        )
        root = Path(git("rev-parse", "--show-toplevel").decode("utf-8").strip())
        return {
            "head": git("rev-parse", "HEAD").decode("ascii").strip(),
            "dirty": bool(status),
            "tracked_diff_sha256": sha256(diff).hexdigest(),
            "untracked_sha256": {
                name: _sha(root / name) for name in untracked.decode("utf-8").split("\0") if name
            },
            "status": status.decode("utf-8", errors="replace").splitlines(),
        }
    except (OSError, subprocess.SubprocessError):
        return {"head": None, "dirty": None}


def _inputs(file: Path | None) -> dict[str, Any]:
    if file is None:
        return {}
    values = _read(file)
    for name in (*_INPUT_FILES, "wheelhouse", "crowdanki"):
        if name in values:
            target = Path(values[name])
            values[name] = (file.parent / target).resolve()
    return values


def _mount_path(path: Path, root: str | None) -> str:
    """Путь, видимый движку: префикс диска для удалённого Docker или исходный путь."""
    resolved = path.resolve()
    if not root:
        return str(resolved)
    drive = resolved.drive.rstrip(":")
    if len(drive) != 1:
        raise ValueError(f"Путь не виден удалённому движку без диска Windows: {resolved}")
    rest = resolved.as_posix().split(":/", 1)[1]
    return f"{root.rstrip('/')}/{drive.lower()}/{rest}"


def _native(
    args: argparse.Namespace, settings: dict[str, Any], inputs: dict[str, Any]
) -> dict[str, Any]:
    if not args.image:
        raise ValueError("Для режима native укажите Docker-образ через --image.")
    required = ("anki", "wheel", "wheelhouse", "requirements", "kanjium", "jmdict", "package")
    missing = [key for key in required if key not in inputs]
    if missing:
        raise ValueError("В JSON входов не заданы: " + ", ".join(missing))
    output = args.output.resolve()
    docker = ["docker"]
    run_id = f"anki-toolkit-visual-{uuid4().hex[:12]}"

    def translate(path: Path) -> str:
        return _mount_path(path, args.mount_root)

    reference = None
    if "crowdanki" in inputs:
        deck = inputs["crowdanki"]
        reference = _sha(deck / "deck.json" if deck.is_dir() else deck)
    with TemporaryDirectory() as work:
        stage = Path(work)
        snapshots = {}
        for key in _INPUT_FILES:
            if key in inputs:
                root = stage / key
                root.mkdir()
                path = root / inputs[key].name
                copyfile(inputs[key], path)
                snapshots[key] = path
        hashes = {key: _sha(path) for key, path in snapshots.items()}
        bundled = _wheel_assets(snapshots["wheel"], ("configuration.css", "configuration.js"))
        card_bundle = _wheel_assets(snapshots["wheel"], ASSET_NAMES, "card-pitch")
        font = "system"
        font_path = None
        if args.font:
            font_path = stage / "font.ttc"
            copyfile(args.font, font_path)
            font = _sha(font_path)

        harness = stage / "harness"
        (harness / "fixtures").mkdir(parents=True)
        for name in _DESKTOP_FILES:
            copyfile(_HARNESS / name, harness / name)
        native = stage / "visual.json"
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
        mounts = {
            translate(snapshots[key] if key in snapshots else inputs[key]): f"{path}:ro"
            for key, path in files.items()
        }
        mounts.update(
            {
                translate(native): "/input/visual.json:ro",
                translate(output): "/output",
                translate(harness): "/harness:ro",
            }
        )
        env = ["-e", "ANKI_PITCH_E2E_VISUAL_ONLY=1"]
        if "words" in inputs:
            mounts[translate(snapshots["words"])] = "/input/words.json:ro"
            env.extend(["-e", "ANKI_PITCH_E2E_USER_ENTRIES=/input/words.json"])
        if font_path is not None:
            mounts[translate(font_path)] = "/usr/share/fonts/truetype/visual-japanese.ttc:ro"
        bind = [param for path, target in mounts.items() for param in ("-v", f"{path}:{target}")]
        command = [
            *docker,
            "run",
            "--rm",
            # Буферы композиции QtWebEngine в Xvfb разделяют /dev/shm между окнами.
            "--shm-size=512m",
            "--network",
            "none",
            "--tmpfs",
            "/harness/fixtures:ro",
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
    if report["wheel_sha256"] != hashes.pop("wheel"):
        raise ValueError("Установленное колесо отличается от переданного стенду.")
    if report["bundle"] != bundled or report["card_bundle"] != card_bundle:
        raise ValueError("Установленные ресурсы Anki отличаются от ресурсов колеса.")
    if report["package_sha256"] != hashes["package"]:
        raise ValueError("Загруженный APKG отличается от переданного стенду.")
    report.update(
        data="real",
        input_sha256=hashes,
        input_origins=dict.fromkeys(hashes, "real"),
        reference_sha256={"crowdanki": reference} if reference else {},
        image=args.image,
        font_sha256=font,
        query_sha256=sha256(settings["query"].encode("utf-8")).hexdigest(),
    )
    fixture_hashes = {}
    for frame in report["frames"]:
        frame["input_sha256"] = hashes.copy()
        frame["input_origins"] = report["input_origins"].copy()
        if fixture := frame.pop("isolated_fixture", None):
            name = frame["scenario"]
            frame["input_sha256"][name] = fixture
            frame["input_origins"][name] = "synthetic"
            fixture_hashes[name] = fixture
    if fixture_hashes:
        report["data"] = "mixed"
        hashes.update(fixture_hashes)
        report["input_origins"].update(dict.fromkeys(fixture_hashes, "synthetic"))
    return report


def _viewport(args: argparse.Namespace) -> tuple[int, int]:
    width, height = args.viewport
    if not (430 <= width <= 2400 and 390 <= height <= 1800 and 72 <= args.dpi <= 192):
        raise ValueError("Допустимы размеры 430×390–2400×1800 и DPI от 72 до 192.")
    return width, height


def _new_directory(path: Path, *, existing: bool = False) -> None:
    path = local_path(path, directory=True)
    path.mkdir(mode=0o700, parents=True, exist_ok=existing)
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError("Выберите новый или закрытый каталог для результатов.")
    if any(path.iterdir()):
        raise ValueError("Выберите пустой каталог для нового прогона.")


def _required(root: Path, mode: str, names: list[str], inputs: dict) -> set[str]:
    expected = {"trace.jsonl"} if mode == "native" else {name + ".zip" for name in names}
    if mode == "chromium":
        for name in names:
            expected.update(
                name + s for s in ("-assertions.json", "-console.jsonl", ".html", "-geometry.json")
            )
    if mode == "native":
        inspected = {name for name in names if name != "file-dialog"}
        if inputs.get("pitch_field") and inspected & {"card-front", "card-back"}:
            expected.add("pitch-native-hosts.json")
            for host in (
                "layout-front",
                "layout-back",
                "reviewer-front",
                "reviewer-back",
                "disabled",
                "typed",
                "empty",
                "multiple",
            ):
                inspected.add("pitch-" + host)
                expected.add("pitch-" + host + ".png")
        for scenario in inspected:
            expected.update({scenario + ".html", scenario + "-geometry.json"})
            observation = _read(root / (scenario + "-geometry.json"))
            from .visual_inspection import check_geometry

            check_geometry(observation)
            if observation["contours"]:
                expected.add(scenario + "-overlay.png")
    return expected


def _reference(path: Path, key: str) -> dict[str, Any]:
    record = _read(path)
    evidence = record.get("evidence")
    if (
        record.get("complete") is not True
        or not isinstance(record.get(key), dict)
        or record[key].get("version") != 1
        or not record.get("chromium")
        or not isinstance(evidence, dict)
        or not evidence
    ):
        raise ValueError("Некорректный или незавершённый эталон.")
    frames = record.get("frames", record.get("scenarios"))
    if key == "identity":
        if (
            not isinstance(frames, dict)
            or type(record[key].get("inspect")) is not bool
            or not record.get("counts")
            or "analysis.jsonl" not in evidence
        ):
            raise ValueError("Нет результатов эталонного анализа.")
        for index, frame in frames.items():
            if (
                not isinstance(frame, dict)
                or frame.get("complete") is not True
                or frame.get("passed") is not True
                or type(frame.get("instances")) is not int
                or frame["instances"] < 0
                or not isinstance(frame.get("files"), dict)
            ):
                raise ValueError("Не подтверждён эталонный кадр.")
            required = render_files(record[key]["inspect"], frame["instances"])
            if not required <= frame["files"].keys() or any(
                evidence.get(f"{index}/{name}") != frame["files"][name] for name in required
            ):
                raise ValueError("Неполный комплект файлов кадра.")
    elif (
        not isinstance(frames, list)
        or not frames
        or not all(
            isinstance(item, dict) and item.get("passed") is True and item.get("complete") is True
            for item in frames
        )
    ):
        raise ValueError("Нет подтверждённых кадров захвата.")
    if key == "replay":
        for frame in frames:
            if (
                not isinstance(frame.get("file"), str)
                or not _digest(frame.get("sha256"))
                or evidence.get(frame["file"]) != frame["sha256"]
            ):
                raise ValueError("Нет подтверждения снимка эталона.")
    for name, digest in evidence.items():
        target = path.parent / name
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or not _digest(digest)
            or not target.resolve().is_relative_to(path.parent.resolve())
            or not target.is_file()
            or _sha(target) != digest
        ):
            raise ValueError("Не подтверждены материалы эталона.")
    _check_observation(path.parent, evidence)
    return record


def _check_observation(folder: Path, evidence: dict[str, str]) -> None:
    """Внутренние признаки полноты сохранённых материалов эталона."""
    from .visual_inspection import check_geometry

    for name in evidence:
        if name.endswith("-assertions.json"):
            record = _read(folder / name)
            if (
                record.get("version") != 1
                or record.get("passed") is not True
                or record.get("complete") is not True
                or record.get("truncated") is not False
            ):
                raise ValueError("Неполное наблюдение эталонного кадра.")
        elif name.endswith(("-geometry.json", "/geometry.json")):
            check_geometry(_read(folder / name))
        elif name.endswith("/console.json"):
            record = _read(folder / name)
            if (
                record.get("errors")
                or record.get("truncated") is not False
                or record.get("passed") is not True
            ):
                raise ValueError("Неполный журнал эталонного кадра.")


def render_files(inspect: bool, instances: int) -> set[str]:
    required = {"index.html", "clean.png", "console.json"}
    if inspect:
        required.update({"geometry.json", "dom.html", "playwright.zip"})
        if instances:
            required.add("overlay.png")
    return required


def _image_id(args: argparse.Namespace) -> str:
    image = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", args.image or ""],
        timeout=15,
        text=True,
    ).strip()
    if not re.fullmatch("sha256:[0-9a-f]{64}", image):
        raise ValueError("Не подтверждён идентификатор образа.")
    return image


def _capture(args: argparse.Namespace) -> None:
    available = SCENARIOS | (NATIVE_SCENARIOS if args.mode == "native" else BROWSER_SCENARIOS)
    names = list(available) if args.scenarios == ["all"] else args.scenarios
    if len(set(names)) != len(names) or set(names) - available.keys():
        raise ValueError(f"Выберите уникальные доступные сценарии: {', '.join(available)}")
    if args.command == "capture" and len(names) != 1:
        raise ValueError("Для команды capture нужно выбрать ровно один сценарий.")
    width, height = _viewport(args)
    if args.mode != "native" and (args.font or args.anki_dark):
        raise ValueError("Параметры --font и --anki-dark применяются в режиме native.")
    inputs = _inputs(args.inputs)
    language = getattr(args, "language", "ru_RU")
    dark = args.theme == "dark" or (args.theme == "inherit" and args.anki_dark)
    if (
        args.mode == "native"
        and inputs.get("pitch_mutations")
        and inputs.get("pitch_count", 1) == 0
    ):
        raise ValueError("Для pitch_mutations укажите положительный pitch_count.")
    repeats = inputs.get("review_repeats", 0)
    if (
        type(repeats) is not int
        or not 0 <= repeats <= 500
        or (
            repeats
            and not (
                args.mode == "native"
                and getattr(args, "inspect", False)
                and inputs.get("pitch_field")
                and "card-back" in names
            )
        )
    ):
        raise ValueError("Для 1–500 повторов нужны native, --inspect, pitch_field и card-back.")
    reference = None
    replay = None
    if getattr(args, "inspect", False) or getattr(args, "verify", None):
        replay = dict(
            version=1,
            mode=args.mode,
            scenarios=names,
            theme=args.theme,
            dpi=args.dpi,
            viewport=[width, height],
            dark=dark,
            language=language,
            image=_image_id(args) if args.mode == "native" else None,
            configuration={
                name: _sha(args.bundle / name)
                for name in ("index.html", "configuration.js", "configuration.css")
            }
            if args.mode == "chromium"
            else None,
            font=_sha(args.font) if args.font else None,
            inputs={
                k: (_sha(v / "deck.json" if v.is_dir() else v) if isinstance(v, Path) else v)
                for k, v in inputs.items()
                if k != "wheelhouse"
            },
        )
        if args.mode == "native":
            args.image = replay["image"]
        reference = _reference(args.verify, "replay") if args.verify else None
        if reference and reference["replay"] != replay:
            raise ValueError("Входы или условия повторения отличаются.")
    if reference:
        args.inspect = True
        required = _required(args.verify.parent, args.mode, names, inputs)
        if not required <= reference["evidence"].keys():
            raise ValueError("Нет обязательных материалов эталона.")
    source = _source_state()
    _new_directory(args.output, existing=True)
    if getattr(args, "inspect", False):
        (args.output / "summary.json").write_text(
            json.dumps(dict(version=1, complete=False, mode=args.mode, requested=names)), "utf-8"
        )
    if args.mode == "native":
        settings = {
            "scenarios": names,
            "viewport": [width, height],
            "theme": args.theme,
            "dpi": args.dpi,
            "query": inputs.get("query", "まゆげ{眉毛}"),
            "card_index": inputs.get("card_index", 0),
            "pitch_field": inputs.get("pitch_field"),
            "pitch_count": inputs.get("pitch_count", 1),
            "pitch_front_count": inputs.get("pitch_front_count", 0),
            "review_repeats": repeats,
            "pitch_selector": inputs.get("pitch_selector", "*"),
            "pitch_template": inputs.get("pitch_template"),
            "pitch_mutations": inputs.get("pitch_mutations", False),
            "inspect": getattr(args, "inspect", False),
            "anki_dark": dark,
            "language": language,
        }
        details = _native(args, settings, inputs)
    else:
        from .visual_browser import capture

        inputs["language"] = language
        inputs["inspect"] = getattr(args, "inspect", False)
        wheel = inputs["wheel"].read_bytes() if "wheel" in inputs else None
        details = capture(
            args.bundle, names, args.theme, (width, height), args.dpi, inputs, args.output
        )
        if wheel is not None:
            with ZipFile(BytesIO(wheel)) as packaged:
                for name, digest in details["bundle_sha256"].items():
                    if (
                        digest
                        != sha256(
                            packaged.read(f"anki_toolkit/resources/configuration/{name}")
                        ).hexdigest()
                    ):
                        raise ValueError(f"Файл {name} не совпадает с ресурсом указанного колеса.")
            details["wheel_sha256"] = sha256(wheel).hexdigest()
    details["language"] = language
    if reference:
        host = (
            "os",
            "chromium",
            "anki",
            "qt",
            "pyqt",
            "python",
            "webengine",
            "host_theme",
            "host_language",
            "locale",
            "playwright",
            "input_sha256",
            "bundle",
            "card_bundle",
            "bundle_sha256",
            "font_sha256",
            "query_sha256",
        )

        def observed(data: dict) -> list:
            return [
                [
                    frame.get(k)
                    for k in (
                        "scenario",
                        "viewport",
                        "dpr",
                        "dpi",
                        "effective_theme",
                        "locale",
                        "glyph_family",
                        "font",
                        "request_sha256",
                    )
                ]
                for frame in data.get("frames", data.get("scenarios", []))
            ]

        if any(reference.get(key) != details.get(key) for key in host) or observed(
            reference
        ) != observed(details):
            raise ValueError("Фактические условия повторения отличаются.")
    for frame in details.get("frames", details.get("scenarios", [])):
        frame.update(passed=True, complete=True)
    details["verification"] = "matched" if reference else "unchecked"
    if getattr(args, "inspect", False):
        details["replay"] = replay
        details["evidence"] = {
            p.name: _sha(p)
            for p in args.output.iterdir()
            if p.is_file() and p.name != "summary.json"
        }
        expected = _required(args.output, args.mode, names, inputs)
        if not expected <= details["evidence"].keys():
            raise ValueError("Нет диагностических материалов.")
    report_path = args.output / "capture.json"
    frames = details.get("frames", details.get("scenarios", ()))
    if len(frames) != len(names) or {frame["scenario"] for frame in frames} != set(names):
        raise ValueError("Выполнены не все запрошенные сценарии захвата.")
    snapshots = {}
    for frame in frames:
        filename = f"{frame['scenario']}-{args.theme}.png"
        if frame["file"] != filename:
            raise ValueError(f"Непредусмотренное имя кадра: {frame['file']}")
        frame_path = args.output / filename
        data = frame_path.read_bytes()
        if frame["sha256"] != sha256(data).hexdigest():
            raise ValueError(f"Изменилась контрольная сумма кадра: {frame_path}")
        open_frame(frame_path, data=data)
        snapshots[frame_path] = data
    paths = list(snapshots)
    sheet = args.output / "contact-sheet.png"
    if args.command == "capture-batch":
        contact_sheet(paths, sheet, snapshots=snapshots)
    result = {
        "mode": args.mode,
        "images": list(map(str, paths)),
        "capture": str(args.output / "capture.json"),
    }
    if sheet.is_file():
        result["contact_sheet"] = str(sheet)
    serialized = json.dumps(result, ensure_ascii=False, indent=2)
    (args.output / "result.json").write_text(serialized, "utf-8")
    if source["head"] is None or source != _source_state():
        raise ValueError("Не удалось подтвердить неизменность исходников во время захвата.")
    details.update(source=source, git_head=source["head"], complete=True)
    pending = report_path.with_suffix(".tmp")
    try:
        pending.write_text(json.dumps(details, ensure_ascii=False, indent=2), "utf-8")
        pending.replace(report_path)
    finally:
        pending.unlink(missing_ok=True)
    if getattr(args, "inspect", False):
        (args.output / "summary.json").write_text(
            json.dumps(
                dict(
                    version=1,
                    complete=True,
                    mode=args.mode,
                    manifest="capture.json",
                    frames=len(frames),
                )
            ),
            "utf-8",
        )
    print(
        json.dumps(dict(version=1, complete=True, frames=len(frames)))
        if getattr(args, "inspect", False)
        else serialized
    )


def _digest(value: object, size: int = 64) -> bool:
    return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{size}}}", value) is not None


def _frame_conditions(path: Path, image: bytes) -> tuple[dict[str, Any], dict[str, Any], bool]:
    record = path.parent / "capture.json"
    try:
        data = _read(record)
    except (OSError, ValueError):
        return {}, {}, False
    return frame_conditions(data, path, image)


def frame_conditions(
    data: dict, path: Path, image: bytes, *, removed: bool = False
) -> tuple[dict, dict, bool]:
    bundle = data.get("bundle", data.get("bundle_sha256"))
    build = {
        "git_head": data.get("git_head"),
        "source": data.get("source"),
        "wheel_sha256": data.get("wheel_sha256"),
        "bundle_sha256": bundle,
    }
    mode = data.get("mode")
    if mode not in ("native", "chromium"):
        return {}, build, False
    required = (
        "language",
        "host_language",
        "locale",
        "mode",
        "os",
        "chromium",
        "theme",
        "host_theme",
        "font_sha256",
        "viewport",
        "dpi",
    )
    if mode == "native":
        required += ("anki", "qt", "webengine", "host_theme")
    frames = data.get("frames", data.get("scenarios"))
    if not isinstance(frames, list):
        return {}, build, False
    matches = [
        frame for frame in frames if isinstance(frame, dict) and frame.get("file") == path.name
    ]
    if len(matches) != 1:
        return {}, build, False
    frame = matches[0]
    if frame.get("sha256") != sha256(image).hexdigest():
        return {}, build, False

    hashes = frame.get("input_sha256", data.get("input_sha256"))
    origins = frame.get("input_origins", data.get("input_origins"))
    requested = frame.get("requested")
    conditions = {key: data[key] for key in required if data.get(key) is not None}
    scenario = frame.get("scenario")
    valid_scenario = isinstance(scenario, str) and (
        (removed and bool(re.fullmatch(r"[\w-]+", scenario)))
        or scenario in SCENARIOS
        or (mode == "native" and scenario in NATIVE_SCENARIOS)
        or (mode == "chromium" and scenario in (BROWSER_SCENARIOS | REPORT_SCENARIOS))
    )
    if valid_scenario:
        conditions["scenario"] = scenario
    if frame.get("locale"):
        conditions["actual_locale"] = frame["locale"]
    actual = {"actual_locale", "actual_viewport", "dpr", "actual_dpi"}
    viewport = frame.get("viewport")
    if (
        isinstance(viewport, list)
        and len(viewport) == 2
        and all(type(size) is int and size > 0 for size in viewport)
    ):
        conditions["actual_viewport"] = viewport
    for field, key in (("dpr", "dpr"), ("dpi", "actual_dpi")):
        value = frame.get(field)
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and 0 < value < float("inf")
        ):
            conditions[key] = value
    if mode == "native":
        actual.add("glyph_family")
        family = frame.get("glyph_family")
        if isinstance(family, str) and family.strip():
            conditions["glyph_family"] = family
    valid_request = _digest(frame.get("request_sha256")) and isinstance(requested, dict)
    if valid_request:
        conditions.update(requested=requested, request_sha256=frame["request_sha256"])
    valid_card = True
    if mode == "native" and scenario in ("card-front", "card-back"):
        actual.update(("card_id", "card_index", "side"))
        card_id, card_index, side = (frame.get(key) for key in ("card_id", "card_index", "side"))
        if type(card_id) is int and card_id > 0:
            conditions["card_id"] = card_id
        if type(card_index) is int and card_index >= 0:
            conditions["card_index"] = card_index
        if side in ("question", "answer"):
            conditions["side"] = side
        expected_side = "front" if scenario == "card-front" else "back"
        valid_card = (
            isinstance(requested, dict)
            and type(requested.get("card_index")) is int
            and requested["card_index"] == card_index
            and requested.get("side") == expected_side
            and side == ("question" if expected_side == "front" else "answer")
        )
    valid_inputs = (
        isinstance(hashes, dict)
        and all(map(_digest, hashes.values()))
        and isinstance(origins, dict)
        and hashes.keys() == origins.keys()
        and all(value in ("real", "synthetic") for value in origins.values())
    )
    if valid_inputs:
        conditions.update(input_sha256=hashes, input_origins=origins)
    keys = {"configuration.css", "configuration.js"}
    if mode == "chromium" and valid_scenario and scenario in REPORT_SCENARIOS:
        keys = {"visual_report.html"}
    elif mode == "chromium":
        keys.add("index.html")
    source = build["source"]
    valid_build = (
        isinstance(bundle, dict)
        and bundle.keys() == keys
        and all(map(_digest, bundle.values()))
        and _digest(build["git_head"], 40)
        and isinstance(source, dict)
        and source.get("head") == build["git_head"]
        and _digest(source.get("tracked_diff_sha256"))
        and (
            (mode == "chromium" and build["wheel_sha256"] is None) or _digest(build["wheel_sha256"])
        )
    )
    valid_frame = (
        frame.get("effective_theme") in ("dark", "light")
        and bool(frame.get("font"))
        and valid_scenario
        and actual <= conditions.keys()
        and valid_card
    )
    verified = (
        data.get("complete") is True
        and all(key in conditions for key in required)
        and valid_build
        and valid_frame
        and valid_request
        and valid_inputs
    )
    return conditions, build, verified


def _compare(args: argparse.Namespace) -> None:
    before = args.before.read_bytes()
    after = before if args.before.samefile(args.after) else args.after.read_bytes()
    first, first_build, first_verified = _frame_conditions(args.before, before)
    second, second_build, second_verified = _frame_conditions(args.after, after)
    mismatch = sorted(key for key in first.keys() & second.keys() if first[key] != second[key])
    if mismatch:
        raise ValueError("У кадров разные условия захвата: " + ", ".join(mismatch))
    result = compare(args.before, args.after, args.output, snapshots=(before, after))
    result.update(
        compared_capture_metadata=first_verified and second_verified,
        before_build=first_build,
        after_build=second_build,
    )
    _write(args.output / "comparison.json", result)


def _check_card(guid: str, actual: tuple, expected: tuple) -> None:
    if actual != expected:
        raise ValueError(f"Представление карточки расходится с эталоном у GUID {guid}.")


def _card_batch(args: argparse.Namespace) -> None:
    from html import unescape
    from time import perf_counter

    from anki_toolkit import __version__
    from anki_toolkit.anki.card_pitch import CardPitch, pending_field
    from anki_toolkit.anki.localization import host_locale
    from anki_toolkit.core.config import default_config
    from anki_toolkit.dictionaries import DictionaryService
    from anki_toolkit.dictionaries.service import PitchSnapshot

    from .user_reference import load as users
    from .user_reference import main as load_words
    from .verify_reference import (
        _check_coverage,
        _coverage,
        _load_raw,
        _user_pairs,
        _width_key,
        expected_card,
    )

    class ObservedCard(CardPitch):
        status: str | None = None
        mode: str | None = None
        pairs: tuple[str, ...] = ()

        def analyze(self, field: str, path: Path, snapshot: PitchSnapshot):
            result = super().analyze(field, path, snapshot)
            self.status = result.status
            self.mode = result.mode
            self.pairs = result.pair_statuses
            return result

    inputs = _inputs(args.inputs)
    # Автономный прогон без Anki ожидает английскую карточку. Предусловие
    # проверяется явно, а не выводится из случайного состояния процесса.
    language = getattr(sys.modules.get("anki.lang"), "current_lang", None)
    if language is not None or host_locale() != "en":
        raise ValueError(
            f"Автономная карточка ожидает отсутствие языка хоста Anki, получено {language!r}."
        )
    reference_bytes = args.reference.read_bytes()
    reference = json.loads(reference_bytes.decode("utf-8-sig"))
    if not isinstance(reference, dict):
        raise ValueError(f"В файле ожидается объект JSON: {args.reference}")
    reference_sha256 = sha256(reference_bytes).hexdigest()
    if _sha(inputs["package"]) != reference["apkg_sha256"]:
        raise ValueError("APKG отличается от эталона.")
    deck = inputs["crowdanki"]
    if _sha(deck / "deck.json" if deck.is_dir() else deck) != reference["crowdanki_sha256"]:
        raise ValueError("CrowdAnki отличается от эталона.")

    with TemporaryDirectory() as work:
        source_dir = Path(work) / "sources"
        source_paths = {
            "kanjium": inputs.get("kanjium"),
            "jmdict": inputs.get("jmdict"),
            "user": inputs.get("words"),
        }
        snapshots = {
            name: _snapshot_file(path, source_dir / name / path.name)
            for name, path in source_paths.items()
            if path is not None
        }
        for name in ("kanjium", "jmdict", "user"):
            path = snapshots.get(name)
            if reference["sources"].get(name) != (_sha(path) if path else None):
                raise ValueError(f"Вход {name} отличается от эталона.")

        entries = reference["notes"]
        raw = _load_raw(
            snapshots["kanjium"],
            {_width_key(item["term"]) for item in entries.values() if item["term"]},
        )
        user = {}
        if "user" in snapshots:
            user = _user_pairs(users(snapshots["user"]))

        args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError(args.output)
        data = Path(work) / "dict"
        service = DictionaryService(data)
        for name in ("kanjium", "jmdict"):
            service.import_archive(snapshots[name])
        if "user" in snapshots:
            load_words(snapshots["user"], data)
        renderer = ObservedCard()
        config = default_config()
        registry = []
        seconds = 0.0
        for guid, expected in entries.items():
            status, text, contours, pairs = expected_card(expected, raw, user)
            field = expected["value"]
            renderer.status = None
            start = perf_counter()
            html = renderer.show(pending_field(field, field), config, data)
            seconds += perf_counter() - start
            actual = [
                {key: value for key, value in json.loads(unescape(match)).items() if key != "style"}
                for match in re.findall(r'data-atk-pitch="([^"]*)"', html)
            ]
            observed_text = (
                html if renderer.status is None else unescape(re.sub(r"<[^>]*>", "", html))
            )
            observed_status = renderer.status or (
                "invalid_input" if field.strip() else "empty_input"
            )
            mode = renderer.mode if renderer.status else observed_status
            observed_pairs = list(renderer.pairs) if renderer.status else []
            _check_card(
                guid,
                (observed_status, observed_text, actual, mode, observed_pairs),
                (
                    status,
                    text,
                    [dict(item, locale="en") for item in contours],
                    expected["mode"],
                    pairs,
                ),
            )
            registry.append(
                {
                    "guid": guid,
                    "category": observed_status,
                    "mode": mode,
                    "pair_statuses": observed_pairs,
                }
            )
    coverage = _coverage(registry)
    _check_coverage(coverage, reference["criteria"])
    _write_card_batch(
        args.output,
        {
            **coverage,
            "level": "pending_field + CardPitch.show",
            "prepare_seconds": seconds,
            "product": __version__,
            "apkg_sha256": reference["apkg_sha256"],
            "reference_sha256": reference_sha256,
            "sources": reference["sources"],
            "source": _source_state(),
        },
        registry,
    )


def _doctor(args: argparse.Namespace) -> None:
    from shutil import which

    report: dict[str, Any] = dict(version=1, mode=args.mode, node=bool(which("node")), ready=False)
    if args.mode == "chromium":
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError:
            print(json.dumps(report | dict(reason="playwright_missing")))
            raise SystemExit(1) from None
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                report.update(chromium=browser.version, ready=True)
                browser.close()
        except (Error, OSError):
            report["reason"] = "launch_failed"
    else:
        inputs = _inputs(args.inputs)
        required = ("anki", "wheel", "wheelhouse", "requirements", "kanjium", "jmdict", "package")
        missing = [key for key in required if key not in inputs or not inputs[key].exists()]
        docker = ["docker"]
        report.update(
            missing=missing, anki="unverified", mount_root=getattr(args, "mount_root", None)
        )
        try:
            check = subprocess.run(
                [*docker, "image", "inspect", args.image or ""], capture_output=True, timeout=15
            )
            report.update(image=check.returncode == 0, ready=not missing and check.returncode == 0)
        except (OSError, subprocess.TimeoutExpired):
            report["reason"] = "docker_unavailable"
    print(json.dumps(report))
    if not report["ready"]:
        raise SystemExit(1)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="проверить предпосылки стенда")
    doctor.add_argument("--mode", choices=("chromium", "native"), required=True)
    doctor.add_argument("--image")
    doctor.add_argument("--inputs", type=Path)
    doctor.add_argument("--mount-root", help="префикс видимости диска Windows на движке")
    for mode in ("render", "render-batch"):
        render = commands.add_parser(mode, help="автономная карточка в Chromium")
        if mode == "render":
            render.add_argument("query")
        else:
            render.add_argument("--input", type=Path, required=True)
            render.add_argument("--select", action="append", default=[])
        render.add_argument("--config", type=Path)
        render.add_argument("--data-dir", type=Path)
        render.add_argument("--css", type=Path)
        render.add_argument("--output", type=Path, required=True)
        render.add_argument("--viewport", type=int, nargs=2, default=[900, 500])
        render.add_argument("--dpi", type=int, default=96)
        render.add_argument("--inspect", action="store_true")
        render.add_argument("--verify", type=Path)
    commands.add_parser("list-scenarios", help="показать режимы и сценарии")
    for name, count in (("capture", 1), ("capture-batch", "+")):
        capture_parser = commands.add_parser(name, help="захватить PNG из видимого интерфейса")
        capture_parser.add_argument("--mode", choices=("chromium", "native"), required=True)
        capture_parser.add_argument("--scenarios", nargs=count, required=True)
        capture_parser.add_argument("--language", default="ru_RU", help="язык Anki")
        capture_parser.add_argument("--theme", choices=("inherit", *THEMES), required=True)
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
        capture_parser.add_argument(
            "--inspect", action="store_true", help="подробные локальные данные"
        )
        capture_parser.add_argument(
            "--verify", type=Path, help="сверить параметры предыдущего захвата"
        )
        capture_parser.add_argument("--image", help="образ Docker для native")
        capture_parser.add_argument(
            "--mount-root", help="префикс видимости диска Windows на движке"
        )
        capture_parser.add_argument("--font", type=Path, help="локальный файл шрифта для Xvfb")
        capture_parser.add_argument(
            "--anki-dark", action="store_true", help="тёмная тема Anki в чистом профиле native"
        )
    comparison = commands.add_parser("compare", help="сравнить два PNG")
    comparison.add_argument("--before", type=Path, required=True)
    comparison.add_argument("--after", type=Path, required=True)
    comparison.add_argument("--output", type=Path, required=True)
    batch = commands.add_parser("card-batch", help="сверить представление карточек с эталоном")
    batch.add_argument("--inputs", type=Path, required=True)
    batch.add_argument("--reference", type=Path, required=True)
    batch.add_argument("--output", type=Path, required=True)
    from . import visual_report

    visual_report.commands(commands)
    args = parser.parse_args(argv)
    try:
        if args.command in {
            "render",
            "render-batch",
            "capture",
            "capture-batch",
            "card-batch",
            "compare",
        }:
            args.output = local_path(args.output, directory=True)
        if args.command in {"render", "render-batch"}:
            for key in ("config", "input", "css", "verify", "data_dir"):
                if value := getattr(args, key, None):
                    setattr(args, key, local_path(value, directory=key == "data_dir"))
        match args.command:
            case "report-capture" | "report" | "report-check" | "report-plan":
                visual_report.run(args)
            case "doctor":
                _doctor(args)
            case "render" | "render-batch":
                from .visual_render import render_queries

                render_queries(args)
            case "list-scenarios":
                print(
                    json.dumps(
                        {
                            "chromium": SCENARIOS | BROWSER_SCENARIOS,
                            "native": SCENARIOS | NATIVE_SCENARIOS,
                            "report-capture": REPORT_SCENARIOS,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            case "compare":
                _compare(args)
            case "card-batch":
                _card_batch(args)
            case _:
                _capture(args)
    except (
        OSError,
        ValueError,
        argparse.ArgumentTypeError,
        ConfigError,
        subprocess.SubprocessError,
    ) as error:
        parser.exit(1, f"Ошибка визуальной проверки: {error}\n")


if __name__ == "__main__":
    main()
