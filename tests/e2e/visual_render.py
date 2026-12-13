"""Автономная оболочка для установленного карточного бандла."""

import argparse
import json
import platform
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from html import escape
from importlib.metadata import version
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, Error, sync_playwright

from anki_toolkit import __version__, default_config
from anki_toolkit.anki.card_pitch import (
    ASSET_NAMES,
    CardPitch,
    _analyze,
    _check_size,
    _fallback,
    _reading,
    pending_field,
)
from anki_toolkit.cli import pitch
from anki_toolkit.cli.engineering import requests
from anki_toolkit.core.config import load_config_file
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.modules.pitch_accent import Analysis, RequestAnalysis

from .visual import _new_directory, _reference, _sha, _source_state, _viewport, render_files
from .visual_inspection import GEOMETRY, OBSERVE, OVERLAY, Messages, check_geometry


def _write(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2), "utf-8")


def _same_text(expected: str, actual: str) -> bool:
    """Сверить текст, сохранив обязательные пробелы между чтениями."""
    position = 0
    for char in expected:
        if char == " ":
            start = position
            while position < len(actual) and actual[position].isspace():
                position += 1
            if position == start:
                return False
            continue
        while position < len(actual) and actual[position].isspace():
            position += 1
        if position == len(actual) or actual[position] != char:
            return False
        position += 1
    return not actual[position:].strip()


def _expected(
    result: Analysis | RequestAnalysis, value: str, enabled: bool, *, limited: bool = False
) -> tuple[list[dict], str]:
    """Ожидаемые контуры и видимый текст подстановки по предметному результату."""
    if not enabled or limited:
        return [], value
    try:
        _check_size(value)
    except ValueError:
        return [], value
    items = result.analyses if isinstance(result, RequestAnalysis) else (result,)
    rows = list(map(_reading, items)) or list(_fallback(value, value))
    contours = [
        dict(morae=list(row.morae), tones=list(row.tones), following=row.following)
        for row in rows
        if row.tones
    ]
    return contours, " ".join("".join(row.morae) if row.tones else row.text for row in rows)


def _frame(
    context: BrowserContext,
    folder: Path,
    html: str,
    inspect: bool,
    expected: list[dict],
    text: str,
) -> dict[str, Any]:
    folder.mkdir(mode=0o700)
    target = folder / "index.html"
    target.write_text(html, "utf-8")
    page = context.new_page()
    errors = Messages()
    console = Messages()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda message: console.append(message.text))
    if inspect:
        context.tracing.start(snapshots=True, screenshots=True)
    passed = False
    geometry = {}
    try:
        page.add_init_script(OBSERVE)
        page.goto(target.resolve().as_uri())
        page.evaluate("document.fonts.ready")
        page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        page.screenshot(path=folder / "clean.png")
        geometry = page.evaluate(GEOMETRY)
        if inspect:
            _write(folder / "geometry.json", geometry)
            (folder / "dom.html").write_text(page.content(), "utf-8")
        actual = geometry["contours"]
        if (
            len(expected) != len(actual)
            or page.locator("[data-atk-pitch]").count() != len(expected)
            or page.locator("[data-atk-pitch-field]").count()
        ):
            raise ValueError("Число подстановок расходится с результатом анализа.")
        if not _same_text(text, geometry["text"]):
            raise ValueError("Текст подстановки расходится с результатом анализа.")
        for item, wanted in zip(actual, expected, strict=True):
            if (
                not item["data"]
                or any(item["data"].get(k) != v for k, v in wanted.items())
                or [g["text"] for g in item["glyphs"]] != wanted["morae"]
            ):
                raise ValueError("Данные подстановки расходятся с результатом анализа.")
        if errors.lines:
            raise ValueError("Ошибка страницы.")
        passed = True
        check_geometry(geometry)
        if inspect and actual:
            page.evaluate(OVERLAY)
            page.screenshot(path=folder / "overlay.png")
    finally:
        try:
            if inspect:
                context.tracing.stop(path=folder / "playwright.zip")
        finally:
            page.close()
            truncated = errors.truncated or console.truncated or geometry.get("truncated", False)
            _write(
                folder / "console.json",
                dict(
                    errors=errors.lines, console=console.lines, truncated=truncated, passed=passed
                ),
            )
    if truncated or errors.lines:
        raise ValueError("Неполный журнал или ошибка страницы.")
    required = render_files(inspect, len(expected))
    return {name: _sha(folder / name) for name in sorted(required)}


def _sources(service: DictionaryService) -> dict:
    with service.pitch_snapshot() as snapshot:
        generation = sha256(repr(snapshot.generation).encode()).hexdigest()
    return dict(
        generation=generation,
        archives=[[s.archive.sha256, s.priority, s.state] for s in service.list()],
    )


def render_queries(args: argparse.Namespace) -> None:
    output: Path = args.output
    config = load_config_file(args.config) if args.config else default_config()
    data = args.data_dir or config.dictionaries.data_dir
    if not data:
        raise ValueError("Укажите каталог данных.")
    path = Path(data).resolve()
    width, height = _viewport(args)
    single = args.command == "render"
    rows = [("1", args.query)] if single else requests(args.input)
    bundle = resources_dir() / "card-pitch"
    assets = {name: (bundle / name).read_bytes() for name in ASSET_NAMES}
    if args.css:
        assets["custom.css"] = args.css.read_bytes()
    settings = config.to_mapping()
    settings["dictionaries"]["data_dir"] = None
    service = DictionaryService(path)
    try:
        sources = _sources(service)
    except DictionaryError as error:
        raise ValueError(error.message) from error
    identity = dict(
        version=1,
        mode=args.command,
        inspect=args.inspect,
        select=getattr(args, "select", []),
        os=platform.platform(),
        playwright=version("playwright"),
        product=__version__,
        settings=settings,
        viewport=args.viewport,
        dpi=args.dpi,
        resources={k: sha256(v).hexdigest() for k, v in assets.items()},
        sources=sources,
        input=sha256(args.query.encode()).hexdigest() if single else _sha(args.input),
    )
    reference = _reference(args.verify, "identity") if args.verify else None
    if reference and reference["identity"] != json.loads(json.dumps(identity)):
        raise ValueError("Условия повторения отличаются.")
    _new_directory(output)
    for name, value in assets.items():
        (output / name).write_bytes(value)
    css = '<link rel="stylesheet" href="../custom.css">' if args.css else ""
    renderer = CardPitch()
    counts: Counter[str] = Counter()
    report: dict[str, Any] = dict(
        identity=identity, source=_source_state(), counts=counts, complete=False, frames={}
    )
    try:
        with (
            sync_playwright() as pw,
            (output / "analysis.jsonl").open("x", encoding="utf-8") as file,
        ):
            browser = pw.chromium.launch()
            report["chromium"] = browser.version
            if reference and reference.get("chromium") != browser.version:
                raise ValueError("Другая версия Chromium.")
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=args.dpi / 96,
                offline=True,
            )
            for i, (key, value) in enumerate(rows):
                code, result = pitch.run(
                    value,
                    replace(config.dictionaries, data_dir=str(path)),
                )
                counts[result.status] += 1
                file.write(
                    json.dumps(dict(id=key, index=i, code=code, result=pitch.json_document(result)))
                    + "\n"
                )
                if not single and key not in args.select:
                    continue
                if len(report["frames"]) >= 64:
                    raise ValueError("Лимит кадров.")
                body = renderer.show(pending_field(value, escape(value)), config, path)
                with service.pitch_snapshot() as snapshot:
                    limited = _analyze(value, snapshot).status == "limit"
                html = (
                    '<!doctype html><meta charset="utf-8">'
                    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
                    "script-src 'self'; style-src 'self' 'unsafe-inline'\">"
                    '<link rel="stylesheet" href="../card-pitch.css">'
                    + css
                    + '<script defer src="../card-pitch.js"></script><main id="qa">'
                    + body
                    + "</main>"
                )
                expected, text = _expected(
                    result, value, config.pitch_accent.enabled, limited=limited
                )
                files = _frame(context, output / str(i), html, args.inspect, expected, text)
                report["frames"][str(i)] = dict(
                    id=key,
                    files=files,
                    status=result.status,
                    instances=len(expected),
                    passed=True,
                    complete=True,
                )
            browser.close()
        if not counts or (
            not single and set(args.select) - {x["id"] for x in report["frames"].values()}
        ):
            raise ValueError("Нет заданных запросов.")
        if not single and identity["input"] != _sha(args.input):
            raise ValueError("Входной файл изменился во время анализа.")
        if sources != _sources(service):
            raise ValueError("Словари изменились во время анализа.")
        if reference:

            def observed(frames: dict) -> list:
                return [
                    (i, v.get("id"), v.get("status"), v.get("instances")) for i, v in frames.items()
                ]

            if reference["counts"] != counts or observed(reference["frames"]) != observed(
                report["frames"]
            ):
                raise ValueError("Не совпадают результаты и выборка повторного анализа.")
        report["verification"] = "matched" if reference else "unchecked"
        report["complete"] = True
    except (Error, DictionaryError) as error:
        raise ValueError(f"Ошибка рендера: {error}") from error
    finally:
        report["evidence"] = {
            p.relative_to(output).as_posix(): _sha(p) for p in output.rglob("*") if p.is_file()
        }
        _write(output / "summary.json", report)
    print(json.dumps(dict(version=1, counts=counts, frames=len(report["frames"]))))
