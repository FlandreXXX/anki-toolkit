"""Захват собранного интерфейса в Chromium с изолированным тестовым транспортом."""

import json
import platform
from dataclasses import asdict
from hashlib import file_digest, sha256
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from zipfile import ZipFile

from playwright.sync_api import BrowserContext, Page, Route, sync_playwright

from anki_toolkit import __version__, default_config
from anki_toolkit.anki.ui_model import UiModel, segmentation
from anki_toolkit.core.config import Config
from anki_toolkit.dictionaries import DictionaryError
from anki_toolkit.dictionaries.model import Operation
from anki_toolkit.dictionaries.user import UserEntry

from .user_reference import main as load_words
from .visual_images import open_frame
from .visual_scenarios import (
    assert_window_width,
    frame_metrics,
    has_japanese,
    perform,
    request_sha256,
)

URL = "http://anki-toolkit.test/"
ASSETS = {
    "index.html": "text/html",
    "configuration.css": "text/css",
    "configuration.js": "text/javascript",
}


class ChromiumSurface:
    def __init__(self, page: Page) -> None:
        self.page = page

    def evaluate(self, expression: str) -> Any:
        return self.page.evaluate(expression)

    def wait(self, expression: str) -> None:
        self.page.wait_for_function(f"() => ({expression})")

    def click(self, selector: str) -> None:
        self.page.locator(selector).first.click()

    def fill(self, selector: str, value: str) -> None:
        self.page.locator(selector).first.fill(value)


class Transport:
    """Синтетический словарь для быстрых состояний и настоящие локальные операции."""

    def __init__(self, directory: Path, inputs: dict[str, Any]) -> None:
        self.config = default_config()
        self.model = UiModel(directory)
        self.inputs = inputs
        if not inputs.get("empty", False):
            for name in ("kanjium", "jmdict"):
                if path := inputs.get(name):
                    self.model.service.import_archive(Path(path))
            if path := inputs.get("words"):
                load_words(Path(path), directory)
            else:
                self.model.service.save_user_entries(
                    (UserEntry("眉毛", "まゆげ", ("HLL",)), UserEntry("来客", "きゃく", (0, "HL")))
                )
            if "kanjium" not in inputs:
                self._fixture(dictionary=directory.parent / "dictionary.zip")

    def _fixture(self, dictionary: Path) -> None:
        with ZipFile(dictionary, "w") as archive:
            archive.writestr(
                "index.json",
                json.dumps({"title": "Словарь примеров", "format": 3, "revision": "1"}),
            )
            pitches = [{"position": 0}, {"position": "HLL"}]
            archive.writestr(
                "term_meta_bank_1.json",
                json.dumps([["眉毛", "pitch", {"reading": "まゆげ", "pitches": pitches}]]),
            )
        self.model.service.import_archive(dictionary, source_id="fixture")

    def send(self, request: dict[str, Any]) -> dict[str, Any]:
        action, args = request["action"], request["args"]
        try:
            match action:
                case "initialize":
                    value = {
                        "config": self.config.to_mapping(),
                        "defaults": default_config().to_mapping(),
                        "dark": self.inputs.get("dark", False),
                        "version": __version__,
                        "directory": "Изолированный тестовый профиль",
                    }
                case "saveConfig":
                    self.config = Config.from_mapping(args["config"])
                    value = self.config.to_mapping()
                case "claimCheck":
                    value = False
                case "segment":
                    value = segmentation(args.get("reading"))
                case "close" | "cancel" | "openDirectory" | "import" | "importDecision":
                    value = None
                case "install" | "update" | "check":
                    return {
                        "ok": False,
                        "error": {
                            "kind": "offline",
                            "message": "Сеть отключена в автономном сценарии.",
                        },
                    }
                case _:
                    value = self.model.run(action, args, Operation())
        except DictionaryError as error:
            return {"ok": False, "error": error.to_json()}
        except ValueError as error:
            return {"ok": False, "error": {"kind": "invalid_input", "message": str(error)}}
        return {"ok": True, "value": asdict(value) if isinstance(value, Config) else value}


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def provide_bundle(context: BrowserContext, bundle: Path, transport: Transport) -> None:
    def serve(route: Route) -> None:
        url = route.request.url
        name = url.removeprefix(URL) or "index.html"
        if url.startswith(URL) and name in ASSETS:
            route.fulfill(path=bundle / name, content_type=ASSETS[name])
        else:
            route.abort()

    context.route("**/*", serve)
    context.expose_function("visualRequest", transport.send)
    context.add_init_script(
        "window.ankiToolkitTransport = (request, receive) => "
        "window.visualRequest(request).then(receive)"
    )


def ready_frame(page: Page) -> None:
    page.evaluate("document.fonts.ready")
    page.wait_for_function(
        """!document.getAnimations().some(animation => animation.playState === 'running'
            && Number.isFinite(animation.effect?.getComputedTiming().endTime))"""
    )
    page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def capture(
    bundle: Path,
    scenarios: list[str],
    theme: str,
    viewport: tuple[int, int],
    dpi: int,
    inputs: dict[str, Any],
    output: Path,
) -> list[Path]:
    hashes = {name: sha(bundle / name) for name in sorted(ASSETS)}
    input_hashes = {
        key: sha(Path(path)) for key in ("kanjium", "jmdict", "words") if (path := inputs.get(key))
    }
    output.mkdir(parents=True, exist_ok=True)
    request = inputs.get("query", "まゆげ{眉毛}")
    results, paths = [], []
    with TemporaryDirectory() as work, sync_playwright() as playwright:
        transport = Transport(Path(work) / "dictionaries", inputs)
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": viewport[0], "height": viewport[1]},
            device_scale_factor=dpi / 96,
            reduced_motion="reduce",
        )
        provide_bundle(context, bundle, transport)
        for scenario in scenarios:
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda error, errors=errors: errors.append(str(error)))
            loaded: set[str] = set()

            def resource(
                response: Any, loaded: set[str] = loaded, errors: list[str] = errors
            ) -> None:
                name = response.url.removeprefix(URL) or "index.html"
                if name in ASSETS:
                    if response.ok:
                        loaded.add(name)
                    else:
                        errors.append(f"{name}: HTTP {response.status}")

            page.on("response", resource)
            try:
                started = perf_counter()
                page.goto(URL)
                surface = ChromiumSurface(page)
                surface.wait("Boolean(document.querySelector('[data-ready], .boot[role=alert]'))")
                assert page.locator("[data-ready]").count(), page.locator(".boot").inner_text()
                ready_frame(page)
                assert loaded == ASSETS.keys(), f"Не загружены ресурсы: {ASSETS.keys() - loaded}"
                ready = perf_counter() - started
                started = perf_counter()
                perform(surface, scenario, theme, request)
                ready_frame(page)
                assert not errors, errors
                assert_window_width(surface)
                metrics = frame_metrics(surface, japanese=has_japanese(scenario))
                frame = output / f"{scenario}-{theme}.png"
                page.screenshot(path=frame, animations="disabled")
                open_frame(frame)
                paths.append(frame)
                results.append(
                    {
                        "scenario": scenario,
                        "file": frame.name,
                        **metrics,
                        "sha256": sha(frame),
                        "request_sha256": request_sha256(scenario, request),
                        "ready_seconds": ready,
                        "interaction_and_capture_seconds": perf_counter() - started,
                        "errors": errors,
                    }
                )
            finally:
                page.close()
        (output / "capture.json").write_text(
            json.dumps(
                {
                    "mode": "chromium",
                    "data": "local-inputs" if input_hashes else "synthetic",
                    "os": platform.platform(),
                    "bundle_sha256": hashes,
                    "input_sha256": input_hashes,
                    "query_sha256": sha256(request.encode("utf-8")).hexdigest(),
                    "font_sha256": "system",
                    "host_theme": "dark" if inputs.get("dark") else "light",
                    "project_version": __version__,
                    "playwright": version("playwright"),
                    "chromium": browser.version,
                    "theme": theme,
                    "viewport": viewport,
                    "dpi": dpi,
                    "dpr": dpi / 96,
                    "scenarios": results,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        browser.close()
    return paths
