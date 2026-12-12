"""Автономная оболочка для установленного карточного бандла."""

import argparse
import json
from collections import Counter
from dataclasses import replace
from hashlib import sha256
from html import escape
from pathlib import Path
from typing import Any

from playwright.sync_api import BrowserContext, sync_playwright

from anki_toolkit import __version__, default_config
from anki_toolkit.anki.card_pitch import CardPitch, pending_field
from anki_toolkit.cli import pitch
from anki_toolkit.cli.engineering import requests
from anki_toolkit.core.config import load_config_file
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryError, DictionaryService

from .visual import _read, _sha, _source_state
from .visual_inspection import GEOMETRY, OBSERVE, OVERLAY


def _write(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2), "utf-8")


def _frame(context: BrowserContext, folder: Path, html: str, inspect: bool) -> dict[str, Any]:
    folder.mkdir()
    target = folder / "index.html"
    target.write_text(html, "utf-8")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)[:1024]) if len(errors) < 32 else None)
    if inspect:
        context.tracing.start(snapshots=True, screenshots=True)
    try:
        if inspect:
            page.add_init_script(OBSERVE)
        page.goto(target.resolve().as_uri())
        page.evaluate("document.fonts.ready")
        page.wait_for_function("""() => [...document.querySelectorAll('[data-atk-pitch]')]
            .every(root=>root.querySelector('.atk-contour-line path'))""")
        page.evaluate("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        page.screenshot(path=folder / "clean.png")
        if inspect:
            geometry = page.evaluate(GEOMETRY)
            _write(folder / "geometry.json", geometry)
            if not all(c.get("measurement") for c in geometry["contours"]):
                raise ValueError("Нет измерений контура.")
            if geometry["truncated"]:
                raise ValueError("Лимит событий WebView.")
            page.evaluate(OVERLAY)
            page.screenshot(path=folder / "overlay.png")
        if errors:
            raise ValueError("Ошибка страницы.")
    finally:
        try:
            if inspect:
                _write(folder / "console.json", dict(errors=errors))
                context.tracing.stop(path=folder / "playwright.zip")
        finally:
            page.close()
    return {f.name: _sha(f) for f in folder.iterdir()}


def render_queries(args: argparse.Namespace) -> None:
    output: Path = args.output
    config = load_config_file(args.config) if args.config else default_config()
    data = args.data_dir or config.dictionaries.data_dir
    if not data:
        raise ValueError("Укажите каталог данных.")
    path = Path(data).resolve()
    width, height = args.viewport
    if not (430 <= width <= 2400 and 390 <= height <= 1800 and 72 <= args.dpi <= 192):
        raise ValueError("Недопустимый размер кадра.")
    single = args.command == "render"
    rows = [("1", args.query)] if single else requests(args.input)
    bundle = resources_dir() / "card-pitch"
    assets = {name: (bundle / name).read_bytes() for name in ("card-pitch.css", "card-pitch.js")}
    if args.css:
        assets["custom.css"] = args.css.read_bytes()
    settings = config.to_mapping()
    settings["dictionaries"]["data_dir"] = None
    service = DictionaryService(path)
    try:
        sources = [(item.archive.sha256, item.priority, item.state) for item in service.list()]
    except DictionaryError as error:
        raise ValueError(error.kind) from error
    identity = dict(
        version=1,
        product=__version__,
        settings=settings,
        viewport=args.viewport,
        dpi=args.dpi,
        resources={k: sha256(v).hexdigest() for k, v in assets.items()},
        sources=sources,
        input=sha256(args.query.encode()).hexdigest() if single else _sha(args.input),
    )
    if args.verify and _read(args.verify).get("identity") != json.loads(json.dumps(identity)):
        raise ValueError("Условия повторения отличаются.")
    output.mkdir(parents=True)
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
            if args.verify and _read(args.verify).get("chromium") != browser.version:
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
                files = _frame(context, output / str(i), html, args.inspect)
                report["frames"][str(i)] = dict(id=key, files=files)
            browser.close()
        if not counts or (
            not single and set(args.select) - {x["id"] for x in report["frames"].values()}
        ):
            raise ValueError("Нет заданных запросов.")
        if not single and identity["input"] != _sha(args.input):
            raise ValueError("Входной файл изменился во время анализа.")
        if sources != [(s.archive.sha256, s.priority, s.state) for s in service.list()]:
            raise ValueError("Словари изменились во время анализа.")
        report["complete"] = True
    finally:
        _write(output / "summary.json", report)
    print(json.dumps(dict(version=1, counts=counts, frames=len(report["frames"]))))
