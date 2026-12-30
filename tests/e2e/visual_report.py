"""Переносимая визуальная приёмка по завершённым захватам стенда."""

import argparse
import json
import platform
import re
import stat
import subprocess
from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile

from PIL import Image

from anki_toolkit.anki.localization import locale_for
from anki_toolkit.cli.arguments import local_path

from .desktop.live import LANGUAGES, THEMES
from .visual import _digest, _read, _sha, _source_state, frame_conditions
from .visual_images import compare, open_frame
from .visual_scenarios import BROWSER_SCENARIOS, NATIVE_SCENARIOS, REPORT_SCENARIOS, SCENARIOS

LOCAL = Path(__file__).resolve().parents[2] / ".codex/local"
TITLES = SCENARIOS | BROWSER_SCENARIOS | NATIVE_SCENARIOS | REPORT_SCENARIOS
SIDES = ("before", "after")
CHUNK = 1024**2
Record = dict[str, Any]


def commands(parsers: argparse._SubParsersAction) -> None:
    check = parsers.add_parser("report-check", help="проверить папку отчёта и соседний ZIP")
    check.add_argument("folder", type=Path)
    plan = parsers.add_parser("report-plan", help="определить ревизию и матрицу захвата")
    report = parsers.add_parser("report", help="собрать автономный отчёт и ZIP")
    for parser in (plan, report):
        parser.add_argument("--profile", choices=("compact", "full", "custom"), default="compact")
        parser.add_argument("--languages", nargs="+", choices=LANGUAGES)
        parser.add_argument("--themes", nargs="+", choices=THEMES)
    plan.add_argument("--revision", default="HEAD")
    for side in SIDES:
        report.add_argument("--" + side, action="append", default=[], metavar="[STATE=]CAPTURE")
        report.add_argument("--" + side + "-revision", required=side == "before", default="HEAD")
    for key in ("added", "removed", "gap"):
        report.add_argument("--" + key, action="append", default=[])
    preview = parsers.add_parser("report-capture", help="снять сам обозреватель в Chromium")
    preview.add_argument("folder", type=Path)
    preview.add_argument("--output", type=Path, required=True)
    preview.add_argument("--viewport", type=int, nargs=2, required=True)
    preview.add_argument(
        "--view",
        choices=("Рядом", "Граница", "Наложение", "До", "После", "Различия"),
        default="Рядом",
    )
    report.add_argument(
        "--image-format",
        choices=("png", "jpeg"),
        default="png",
        help="формат изображений экспорта (исходные захваты и сравнение остаются PNG)",
    )
    report.add_argument(
        "--variant",
        action="append",
        default=[],
        metavar="SCENARIO@WIDTHxHEIGHT/DPI",
        help="включить вариант во всех сочетаниях профиля, сохранив остальные прогоны в реестре",
    )
    report.add_argument("--analysis", required=True, help="итог проверки и наблюдения")
    report.add_argument("--output", type=Path, required=True)


def matrix(args: argparse.Namespace) -> list[list[str]]:
    languages, themes = args.languages, args.themes
    if args.profile == "custom":
        if not languages or not themes or any(len(set(v)) != len(v) for v in (languages, themes)):
            raise ValueError("Для custom задайте языки и темы без повторов.")
    elif languages or themes:
        raise ValueError("Выбор языков и тем разрешён только для custom.")
    elif args.profile == "full":
        languages, themes = LANGUAGES, THEMES
    else:
        languages, themes = ["ru_RU"], ["dark"]
    return [list(pair) for pair in product(languages, themes)]


def revision(ref: str) -> Record:
    head = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}"], text=True
    ).strip()
    source = subprocess.check_output(
        ["git", "show", head + ":src/anki_toolkit/_version.py"], encoding="utf-8"
    )
    match = re.search(r'__version__ = "([^"]+)"', source)
    if not match:
        raise ValueError("Не найдена версия сборки.")
    return dict(head=head, version=match[1])


def encoded(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def fingerprint(value: object) -> str:
    return sha256(encoded(value).encode()).hexdigest()


def snapshot(
    folder: Path, data: Record, frame: Record, rev: Record, *, removed: bool
) -> tuple[Record, bytes]:
    name = frame["file"]
    if not re.fullmatch(r"[\w.-]+\.png", name):
        raise ValueError("Недопустимое имя снимка.")
    path = local_path(folder / name)
    if not path.is_file():
        raise ValueError("Нет файла снимка.")
    image = path.read_bytes()
    conditions, build, valid = frame_conditions(data, path, image, removed=removed)
    source = build.get("source") or {}
    theme = data["host_theme"] if data["theme"] == "inherit" else data["theme"]
    language = data["language"]
    if not (
        valid
        and frame.get("complete") is True
        and frame.get("passed") is True
        and not frame.get("errors")
        and data.get("ok", True) is True
        and source.get("dirty") is False
        and build["git_head"] == rev["head"]
        and data.get("product", data.get("project_version")) == rev["version"]
        and language in LANGUAGES
        and theme in THEMES
        and data["host_theme"] in THEMES
        and theme == frame["effective_theme"]
        and frame["locale"]
        == data["locale"]
        == locale_for(language)
        == locale_for(data["host_language"])
        and data.get("evidence", {name: frame["sha256"]}).get(name) == frame["sha256"]
    ):
        raise ValueError("Не подтверждены условия, сборка или контрольная сумма.")
    if source.get("tracked_diff_sha256") != sha256(b"").hexdigest() or source.get(
        "untracked_sha256"
    ):
        raise ValueError("Исходники не соответствуют чистой ревизии.")
    size = open_frame(path, data=image).size
    conditions["requested"] = fingerprint(conditions["requested"])
    conditions.update(
        font=frame["font"],
        effective_theme=theme,
        image=data.get("image"),
        playwright=data.get("playwright"),
        pyqt=data.get("pyqt"),
        query_sha256=data.get("query_sha256"),
    )
    build["source"] = {key: source[key] for key in ("head", "dirty", "tracked_diff_sha256")}
    build["card_bundle"] = data.get("card_bundle")
    build["version"] = rev["version"]
    return dict(
        conditions=conditions,
        build=build,
        size=list(size),
        sha256=frame["sha256"],
        file=name,
        passed=True,
        complete=True,
    ), image


def collect(args: argparse.Namespace, manifest: Record, root: Path) -> dict:
    groups: dict = {}
    seen = set()
    captures: dict[Path, str] = {}
    variants = set(args.variant)
    observed = set()
    for side in SIDES:
        for spec in getattr(args, side):
            state, _, raw = (
                spec.partition("=") if "=" in spec and not Path(spec).is_file() else ("", "", spec)
            )
            path = local_path(Path(raw))
            if captures.setdefault(path, side) != side:
                raise ValueError("Один захват нельзя использовать с обеих сторон.")
            raw_capture = path.read_bytes()
            data = json.loads(raw_capture.decode("utf-8-sig"))
            frames = data.get("frames", data.get("scenarios"))
            if not frames:
                raise ValueError("Нет кадров. Укажите пропуск через --gap.")
            run: Record = dict(
                side=side, state=state, capture_sha256=sha256(raw_capture).hexdigest(), frames=[]
            )
            manifest["runs"].append(run)
            for frame in frames:
                scenario = frame["scenario"]
                mode, theme = data["mode"], data["theme"]
                effective = data["host_theme"] if theme == "inherit" else theme
                language = data["language"]
                width, height = data["viewport"]
                if not all(type(v) is int and v > 0 for v in (width, height, data["dpi"])):
                    raise ValueError("Некорректное окно или DPI.")
                key = (scenario, state, mode, width, height, data["dpi"], theme == "inherit")
                identity = (*key, language, effective)
                if (side, identity) in seen:
                    raise ValueError(f"Дубликат состояния: {identity}")
                seen.add((side, identity))
                variant = f"{scenario}@{width}x{height}/{data['dpi']}"
                observed.add(variant)
                selected = not variants or variant in variants
                included = selected and [language, effective] in manifest["matrix"]
                info: Record = dict(
                    scenario=scenario,
                    language=language,
                    theme=effective,
                    included=included,
                    mode=mode,
                    viewport=[width, height],
                    dpi=data["dpi"],
                    requested_theme=theme,
                )
                run["frames"].append(info)
                try:
                    token = scenario + (":" + state if state else "")
                    details, image = snapshot(
                        path.parent,
                        data,
                        frame,
                        manifest[side],
                        removed=side == "before"
                        and token in args.removed
                        and scenario not in TITLES,
                    )
                except (OSError, ValueError, SyntaxError, argparse.ArgumentTypeError) as error:
                    info.update(passed=False, reason="Снимок недоступен или недостоверен")
                    if isinstance(error, ValueError):
                        info["reason"] = str(error).split(":")[0]
                else:
                    info.update(details)
                    if included:
                        target = f"{side}/{fingerprint(identity)}.png"
                        (root / target).write_bytes(image)
                        info["path"] = target
                if selected:
                    groups.setdefault(key, {}).setdefault((language, effective), {})[side] = info
    if missing := variants - observed:
        raise ValueError("Нет захватов для вариантов: " + ", ".join(sorted(missing)))
    return groups


def classify(row: Record, sides: Record, args: argparse.Namespace, root: Path) -> None:
    row.update(status="missing", reason="Нет подтверждённого захвата")
    for side, info in sides.items():
        row[side] = info
        if not info["passed"]:
            row["reason"] = info["reason"]
    if not sides or not all(item["passed"] for item in sides.values()):
        return
    token = row["scenario"] + (":" + row["state"] if row["state"] else "")
    if token in args.added or token in args.removed:
        status = "added" if token in args.added else "removed"
        if set(sides) != {"after" if status == "added" else "before"}:
            raise ValueError(f"Состав кадров противоречит объявлению: {token}")
        row.update(status=status, reason="")
        return
    if len(sides) != 2:
        return
    first, last = (sides[side] for side in SIDES)
    a, b = first["conditions"], last["conditions"]
    mismatch = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    if first["size"] != last["size"]:
        mismatch.append("разрешение PNG")
    if mismatch:
        row.update(status="incompatible", reason="Различаются условия: " + ", ".join(mismatch))
        return
    folder = "comparisons/" + row["id"]
    metrics = compare(root / first["path"], root / last["path"], root / folder, save_copies=False)
    row.update(
        status="changed" if metrics["changed_pixels"] else "unchanged",
        reason="",
        metrics=metrics,
        diff=folder + "/diff.png",
        pair=folder + "/side-by-side.png",
    )


def rows(groups: dict, args: argparse.Namespace, root: Path, manifest: Record) -> list[Record]:
    result = []
    tokens = {s + (":" + t if t else "") for s, t, *_ in groups}
    if set(args.added) & set(args.removed) or (set(args.added) | set(args.removed)) - tokens:
        raise ValueError("Неоднозначное или неизвестное состояние.")
    for key, variants in groups.items():
        scenario, state, mode, w, h, dpi, inherit = key
        for language, theme in manifest["matrix"]:
            row = dict(
                id=fingerprint((*key, language, theme)),
                scenario=scenario,
                state=state,
                title=TITLES.get(scenario, scenario),
                mode=mode,
                viewport=f"{w}×{h}",
                dpi=dpi,
                inherit=inherit,
                language=language,
                theme=theme,
            )
            classify(row, variants.get((language, theme), {}), args, root)
            result.append(row)
    return result


def page(manifest: Record) -> str:
    template = Path(__file__).with_name("visual_report.html").read_text("utf-8")
    jpeg = manifest.get("image_format") == "jpeg"
    template = (
        template.replace("@@EXT@@", "jpg" if jpeg else "png")
        .replace("@@FORMAT@@", "JPEG" if jpeg else "PNG")
        .replace("@@IMAGE_PATH@@", "imagePath" if jpeg else "png")
        .replace("@@DIFF_NOTE@@", '+" · метрики из PNG, показ в JPEG"' if jpeg else "")
    )
    return template.replace("@@REPORT@@", encoded(manifest).replace("<", r"\u003c"))


def complete(manifest: Record) -> bool:
    return (
        bool(manifest["rows"])
        and not manifest["gaps"]
        and all(r["status"] not in ("missing", "incompatible") for r in manifest["rows"])
        and all(f["passed"] for run in manifest["runs"] for f in run["frames"])
    )


def archive(root: Path) -> Path:
    return root.with_name(root.name + ".zip")


def files(root: Path) -> dict[str, Path]:
    result = {}
    for path in root.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError("Ссылки в отчёте запрещены.")
        if path.is_file():
            result[path.relative_to(root).as_posix()] = path
    return result


def export_jpeg(root: Path, manifest: Record) -> None:
    exported = {}
    for name, path in files(root).items():
        target = path.with_suffix(".jpg")
        with Image.open(path, formats=["PNG"]) as source:
            source.convert("RGB").save(target, "JPEG", quality=88, subsampling=0, optimize=True)
        path.unlink()
        exported[name] = (target.relative_to(root).as_posix(), _sha(target))
    for run in manifest["runs"]:
        for info in run["frames"]:
            if "path" in info:
                info["path"], info["export_sha256"] = exported[info["path"]]
    for row in manifest["rows"]:
        for field in ("diff", "pair"):
            if field in row:
                row[field] = exported[row[field]][0]


def jpeg_size(path: Path) -> tuple[int, int]:
    with Image.open(path, formats=["JPEG"]) as image:
        image.load()
        return image.size


def verify(root: Path) -> Record:
    paths = files(root)
    manifest = _read(paths["manifest.json"])
    hashes = manifest["sha256"]
    image_format = manifest.get("image_format", "png")
    jpeg = image_format == "jpeg"
    extension = "jpg" if jpeg else "png"
    if (
        manifest["schema"] != 1
        or image_format not in ("png", "jpeg")
        or not manifest["analysis"].strip()
    ):
        raise ValueError("Неизвестный формат или нет анализа.")
    if paths.keys() != hashes.keys() | {"index.html", "manifest.json"} or any(
        _sha(paths[name]) != digest for name, digest in hashes.items()
    ):
        raise ValueError("Нарушена целостность материалов.")
    if paths["index.html"].read_bytes() != page(manifest).encode() or (
        manifest["complete"] != complete(manifest)
    ):
        raise ValueError("HTML или итог расходится с реестром.")
    frames = Counter(
        (run["side"], run["state"], fingerprint(info))
        for run in manifest["runs"]
        for info in run["frames"]
        if info["included"]
    )
    expected = set()
    ids = set()
    for row in manifest["rows"]:
        key = row["id"]
        if key in ids or not re.fullmatch("[a-f0-9]{64}", key):
            raise ValueError("Некорректный идентификатор.")
        ids.add(key)
        for side in SIDES:
            info = row.get(side, {})
            if info:
                frames[side, row["state"], fingerprint(info)] -= 1
                if any(
                    info[field] != row[field]
                    for field in ("mode", "language", "theme", "scenario", "dpi")
                ):
                    raise ValueError("Условия кадра расходятся с прогоном.")
            if info.get("passed"):
                name = f"{side}/{key}.{extension}"
                digest = info["export_sha256"] if jpeg else info["sha256"]
                if (
                    info["path"] != name
                    or hashes[name] != digest
                    or not _digest(info["sha256"])
                    or info["build"]["git_head"] != manifest[side]["head"]
                    or info["build"]["version"] != manifest[side]["version"]
                ):
                    raise ValueError("Снимок не соответствует реестру.")
                size = jpeg_size(paths[name]) if jpeg else open_frame(paths[name]).size
                if list(size) != info["size"]:
                    raise ValueError("Снимок не соответствует реестру.")
                expected.add(name)
            elif "path" in info:
                raise ValueError("Ссылка на неподтверждённый снимок.")
        status = row["status"]
        present = {side for side in SIDES if row.get(side, {}).get("passed")}
        if status in ("added", "removed"):
            if present != {"after" if status == "added" else "before"}:
                raise ValueError("Неверное одностороннее состояние.")
        elif status == "missing":
            if len(present) == 2:
                raise ValueError("Оба кадра присутствуют.")
        elif status not in ("changed", "unchanged", "incompatible") or len(present) != 2:
            raise ValueError("Неверный статус пары.")
        if status not in ("changed", "unchanged") and ("diff" in row or "pair" in row):
            raise ValueError("Лишняя карта различий.")
        if row["status"] in ("changed", "unchanged"):
            if (
                row["before"]["conditions"] != row["after"]["conditions"]
                or row["before"]["size"] != row["after"]["size"]
                or bool(row["metrics"]["changed_pixels"]) != (row["status"] == "changed")
            ):
                raise ValueError("Противоречивое сравнение.")
            width, height = row["before"]["size"]
            for field, file, scale in (("diff", "diff", 1), ("pair", "side-by-side", 2)):
                name = f"comparisons/{key}/{file}.{extension}"
                if row[field] != name:
                    raise ValueError("Некорректная ссылка на сравнение.")
                if jpeg and jpeg_size(paths[name]) != (scale * width, height):
                    raise ValueError("Некорректный размер сравнения JPEG.")
                expected.add(name)
    if any(frames.values()) or expected != hashes.keys():
        raise ValueError("Неверный комплект файлов.")
    with ZipFile(local_path(archive(root))) as z:
        members = z.infolist()
        if sorted(info.filename for info in members) != sorted(paths):
            raise ValueError("Архив не совпадает с папкой.")
        for info in members:
            path = paths[info.filename]
            if (
                stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG)
                or info.file_size != path.stat().st_size
            ):
                raise ValueError("Архив не совпадает с папкой.")
            with z.open(info) as packed, path.open("rb") as source:
                while True:
                    left = packed.read(CHUNK)
                    if left != source.read(CHUNK):
                        raise ValueError("Архив не совпадает с папкой.")
                    if not left:
                        break
    return manifest


def viewer(args: argparse.Namespace) -> None:
    """Снять обозреватель на первой достоверной паре проверенного отчёта."""
    from playwright.sync_api import sync_playwright

    from anki_toolkit import __version__

    source = _source_state()
    folder = local_path(args.folder, directory=True)
    example = verify(folder)
    selected = next((i for i, row in enumerate(example["rows"]) if row.get("diff")), None)
    if selected is None or min(args.viewport) <= 0:
        raise ValueError("Нужны сопоставимая пара и положительный размер окна.")
    root = local_path(args.output, directory=True)
    if not root.is_relative_to(LOCAL):
        raise ValueError("Укажите новый каталог в .codex/local.")
    root.mkdir(parents=True)
    # Вход обозревателя — реестр примера; шаблон входит в сборку и сравнивается отдельно.
    digest = fingerprint(example)
    html_digest = _sha(folder / "index.html")
    width, height = args.viewport
    with sync_playwright() as pw, pw.chromium.launch() as browser:
        tab = browser.new_page(offline=True, viewport={"width": width, "height": height})
        tab.goto((folder / "index.html").as_uri())
        tab.locator("#list button").nth(selected).evaluate("button => button.click()")
        tab.locator("#modes").get_by_text(args.view, exact=True).click()
        tab.evaluate("Promise.all(Array.from(document.images, img => img.decode()))")
        image = tab.screenshot()
        requested = dict(view=args.view)
        frame = dict(
            scenario="report-viewer",
            file="viewer.png",
            viewport=args.viewport,
            dpi=96,
            dpr=tab.evaluate("devicePixelRatio"),
            locale=tab.locator("html").get_attribute("lang"),
            effective_theme="dark",
            font=tab.evaluate("getComputedStyle(document.body).fontFamily"),
            requested=requested,
            request_sha256=fingerprint(requested),
            sha256=sha256(image).hexdigest(),
            passed=True,
            complete=True,
        )
        record = dict(
            mode="chromium",
            os=platform.platform(),
            chromium=browser.version,
            language="ru_RU",
            host_language="ru_RU",
            locale="ru",
            theme="dark",
            host_theme="dark",
            dpi=96,
            viewport=args.viewport,
            font_sha256="system",
            input_sha256=dict(report=digest),
            input_origins=dict(report="real"),
            project_version=__version__,
            git_head=source["head"],
            source=source,
            bundle_sha256={"visual_report.html": _sha(Path(__file__).with_suffix(".html"))},
            complete=True,
            scenarios=[frame],
        )
    if source != _source_state() or html_digest != _sha(folder / "index.html"):
        raise ValueError("Во время съёмки изменились исходники или пример.")
    (root / "viewer.png").write_bytes(image)
    (root / "capture.json").write_text(encoded(record), "utf8")
    print(encoded(dict(capture=str(root / "capture.json"))))


def build(args: argparse.Namespace) -> Path:
    manifest: Record = dict(
        schema=1,
        profile=args.profile,
        matrix=matrix(args),
        before=revision(args.before_revision),
        after=revision(args.after_revision),
        analysis=args.analysis,
        gaps=args.gap,
        runs=[],
    )
    if not args.analysis.strip() or not (args.before or args.after or args.gap):
        raise ValueError("Нужны анализ и захваты или явная причина пропуска.")
    root = local_path(args.output, directory=True)
    if not root.is_relative_to(LOCAL) or archive(root).exists():
        raise ValueError("Нужен новый каталог в .codex/local без соседнего ZIP.")
    root.mkdir(parents=True)
    for side in SIDES:
        (root / side).mkdir()
    if args.variant:
        manifest["variants"] = args.variant
    groups = collect(args, manifest, root)
    manifest["rows"] = rows(groups, args, root, manifest)
    if args.image_format == "jpeg":
        manifest["image_format"] = "jpeg"
        export_jpeg(root, manifest)
    manifest["complete"] = complete(manifest)
    manifest["sha256"] = {name: _sha(path) for name, path in files(root).items()}
    (root / "manifest.json").write_bytes(encoded(manifest).encode())
    (root / "index.html").write_bytes(page(manifest).encode())
    with ZipFile(archive(root), "x") as z:
        for name, path in files(root).items():
            z.write(path, name)
    return root


def run(args: argparse.Namespace) -> None:
    try:
        if args.command == "report-capture":
            viewer(args)
            return
        if args.command == "report-plan":
            print(encoded(dict(revision=revision(args.revision), matrix=matrix(args))))
            return
        root = build(args) if args.command == "report" else local_path(args.folder, directory=True)
        manifest = verify(root)
        print(
            encoded(
                dict(
                    complete=manifest["complete"],
                    archive=str(archive(root)),
                    statuses=Counter(r["status"] for r in manifest["rows"]),
                )
            )
        )
    except (BadZipFile, KeyError, TypeError, AttributeError, IndexError) as error:
        raise ValueError(f"Неверная структура отчёта или захвата: {error}") from error
