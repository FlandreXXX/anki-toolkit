"""Захват собранного интерфейса в Chromium с изолированным тестовым транспортом."""

import io
import json
import math
import platform
import sys
import wave
from array import array
from base64 import b64encode
from collections.abc import Callable, Mapping
from dataclasses import asdict
from hashlib import file_digest, sha256
from importlib.metadata import version
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from zipfile import ZipFile, ZipInfo

from playwright.sync_api import BrowserContext, Page, Route, sync_playwright

from anki_toolkit import __version__, default_config
from anki_toolkit.anki.localization import locale_for, localize
from anki_toolkit.anki.ui_model import UiModel, segmentation
from anki_toolkit.audio.transport import UNREACHABLE, AudioError
from anki_toolkit.core.config import Config
from anki_toolkit.core.errors import ConfigError
from anki_toolkit.core.speech import Profile
from anki_toolkit.dictionaries import DictionaryError
from anki_toolkit.dictionaries.model import Operation
from anki_toolkit.dictionaries.user import UserEntry

from .user_reference import main as load_words
from .visual_scenarios import (
    BROWSER_SCENARIOS,
    ISOLATED_SCENARIOS,
    assert_window_width,
    frame_metrics,
    has_japanese,
    perform,
    prepare_isolated,
    request_sha256,
    section,
    ui,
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
        self.deck_models = {"7": ["1", "2"], "8": ["1"]}
        self.input_hashes: dict[str, str] = {}
        self.origins: dict[str, str] = {}
        self.bulk_requests: list[dict[str, Any]] = []
        if not inputs.get("empty", False):
            with TemporaryDirectory(dir=directory.parent) as work:
                for name in ("kanjium", "jmdict", "words"):
                    if path := inputs.get(name):
                        snapshot = Path(work) / (name + Path(path).suffix)
                        copyfile(path, snapshot)
                        self.input_hashes[name] = sha(snapshot)
                        self.origins[name] = "real"
                        if name == "words":
                            load_words(snapshot, directory)
                        else:
                            self.model.service.import_archive(snapshot)
            if "words" not in self.origins:
                entries = self.model.service.save_user_entries(
                    (UserEntry("眉毛", "まゆげ", ("HLL",)), UserEntry("来客", "きゃく", (0, "HL")))
                )
                self.origins["words"] = "synthetic"
                self.input_hashes["words"] = sha256(
                    json.dumps([asdict(item) for item in entries], sort_keys=True).encode()
                ).hexdigest()
            if "kanjium" not in self.origins:
                self.origins["kanjium"] = "synthetic"
                self.input_hashes["kanjium"] = self._fixture(directory.parent / "dictionary.zip")

    @property
    def data(self) -> str:
        return data_mode(self.origins)

    def _fixture(self, dictionary: Path) -> str:
        with ZipFile(dictionary, "w") as archive:
            archive.writestr(
                ZipInfo("index.json"),
                json.dumps({"title": "Словарь примеров", "format": 3, "revision": "1"}),
            )
            pitches = [{"position": 0}, {"position": "HLL"}]
            archive.writestr(
                ZipInfo("term_meta_bank_1.json"),
                json.dumps([["眉毛", "pitch", {"reading": "まゆげ", "pitches": pitches}]]),
            )
        self.model.service.import_archive(dictionary, source_id="fixture")
        return sha(dictionary)

    def send(self, request: dict[str, Any]) -> dict[str, Any]:
        return localize(self._reply(request), locale_for(self.inputs.get("language", "ru_RU")))

    def _reply(self, request: dict[str, Any]) -> dict[str, Any]:
        action, args = request["action"], request["args"]
        try:
            match action:
                case "canPreview":
                    value = True
                case "bulkAudio":
                    scenario = self.inputs.get("scenario", "")
                    request = {
                        "operation": args["operation"],
                        "deck": args["deck"],
                        "mode": args["mode"],
                        "replace": args["replace"],
                        "token": args["token"],
                    }
                    self.bulk_requests.append(request)
                    if scenario == "speech-bulk-failure":
                        raise ValueError("Данные изменились. Выполните сканирование заново.")
                    value = _bulk_reply(scenario, args["replace"], args["operation"])
                    request["result_token"] = value["token"]
                case "audio":
                    scenario = self.inputs.get("scenario", "")
                    value = _audio_reply(scenario, args["operation"])
                    if args["operation"] == "add":
                        self.inputs["installed"] = True
                    elif args["operation"] == "list" and self.inputs.get("installed"):
                        value["models"][0]["version"] = "1.1"
                case "initialize":
                    value = {
                        "config": self.config.to_mapping(),
                        "profile": asdict(Profile()),
                        "defaults": default_config().to_mapping(),
                        "dark": self.inputs.get("dark", False),
                        "version": __version__,
                        "directory": "Изолированный тестовый профиль",
                    }
                case "saveConfig":
                    self.config = Config.from_mapping(args["config"])
                    value = self.config.to_mapping()
                case "noteTypes":
                    value = {
                        "collection": "test",
                        "decks": [
                            {"id": "7", "name": "日本語", "models": self.deck_models["7"]},
                            {"id": "8", "name": "日本語::語彙", "models": self.deck_models["8"]},
                        ],
                        "types": [
                            {
                                "name": "基本",
                                "model": "1",
                                "schema": "test",
                                "fields": ["表", "裏", "補足"],
                            },
                            {
                                "name": "Словарь",
                                "model": "2",
                                "schema": "test-2",
                                "fields": ["Слово", "Частотность", "Заметка"],
                            },
                        ],
                    }
                case "decks":
                    value = {
                        "decks": [
                            {"id": "7", "name": "日本語"},
                            {"id": "8", "name": "日本語::語彙"},
                        ]
                    }
                case "morphology":
                    value = True
                case "frequency":
                    from anki_toolkit.modules.frequency import Analyzer, Request

                    with self.model.service.frequency_snapshot() as snapshot:
                        value = asdict(Analyzer(snapshot).analyze(Request(**args)))
                case "claimCheck":
                    value = False
                case "segment":
                    value = segmentation(args.get("reading"))
                case "close" | "cancel" | "openDirectory" | "import" | "importDecision":
                    value = None
                case "copyText":
                    self.inputs["copiedText"] = args["text"]
                    value = None
                case "saveText":
                    self.inputs["savedText"] = [args["name"], args["text"]]
                    value = "license.txt"
                case "openUrl":
                    self.inputs["openedUrl"] = args["url"]
                    value = None
                case "install" | "update" | "check":
                    # Автономный стенд без сети воспроизводит настоящее сетевое
                    # сообщение продукта, не расширяя каталог ради теста.
                    return {
                        "ok": False,
                        "error": {"kind": "network", "message": "Истекло время загрузки."},
                    }
                case _:
                    value = self.model.run(action, args, Operation())
        except AudioError as error:
            return {"ok": False, "error": {"kind": "audio." + error.kind, "message": str(error)}}
        except ConfigError as error:
            return {"ok": False, "error": error.to_json()}
        except PermissionError:
            return {
                "ok": False,
                "error": {"kind": "unexpected", "message": "Не удалось выполнить операцию."},
            }
        except DictionaryError as error:
            return {"ok": False, "error": error.to_json()}
        except ValueError as error:
            return {"ok": False, "error": {"kind": "invalid_input", "message": str(error)}}
        return {"ok": True, "value": asdict(value) if isinstance(value, Config) else value}


_VOICE = "c552b328-3cb8-4a05-8830-c9c993197001"
_VOICE_OTHER = _VOICE[:-1] + "2"
_VOICE_ENDPOINT = "https://voice.example.org"
_VOICE_ENDPOINT_LONG = (
    "https://long-lived-japanese-speech-reading-and-dialogue-endpoint.production."
    "voice-testing.example.org"
)
_VOICE_ENDPOINT_INVALID = _VOICE_ENDPOINT + "/api/speech/japanese/reading/long-lived-endpoint/v1"
_FAILURES = {
    "speech-error": "audio.unavailable",
    "speech-failed": "audio.voice",
    "speech-rejected": "audio.checksum",
    "speech-denied": "unexpected",
}


def _speech_transport(work: Path, inputs: dict, language: str, scenario: str) -> Transport:
    active = Transport(
        work,
        {
            "dark": inputs.get("dark", False),
            "empty": True,
            "language": language,
            "scenario": scenario,
        },
    )
    name = "日本語 · Подробный профиль разговорной речи для изучения длинных выражений"
    style = {"model": _VOICE, "style_id": 7}
    profiles = {name: style}
    if scenario in ("speech-delete-many", "speech-delete-end"):
        profiles.update({f"{name} · {i}": style for i in range(1, 6)})
    active.config = Config.from_mapping(
        {
            "audio": {
                "endpoint": _VOICE_ENDPOINT
                if scenario
                in ("speech-external", "speech-external-long", "speech-external-invalid")
                else None,
                "cache_mib": 100 if scenario in ("speech-pinned", "speech-pruned") else 512,
                "profiles": profiles,
                "word_profile": name,
                "sentence_profile": name,
            }
        }
    )
    return active


def _signal(gain: float) -> dict:
    samples = array(
        "f", (gain * math.sin(i * 0.14) * math.sin(i * 0.001) ** 2 for i in range(16000))
    )
    blocks = [samples[i : i + 125] for i in range(0, len(samples), 125)]
    pcm = array("h", (int(max(-1, min(1, value)) * 32767) for value in samples))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes(pcm.tobytes())
    return {
        "rate": 16000,
        "channels": 1,
        "seconds": 1,
        "media": b64encode(buffer.getvalue()).decode(),
        "envelope": [(min(b), max(b)) for b in blocks],
        "lufs": -18 if gain > 0.5 else -24,
        "peak_dbtp": 20 * math.log10(gain),
    }


def _audio_reply(scenario: str, action: str) -> dict:
    if (scenario, action) == ("speech-error", "status"):
        raise AudioError("unavailable", UNREACHABLE)
    if (scenario, action) == ("speech-failed", "preview"):
        raise AudioError("voice", "Выбранный стиль не найден в движке")
    if (scenario, action) == ("speech-rejected", "add"):
        raise AudioError("checksum", "Не совпадает SHA-256")
    if (scenario, action) == ("speech-denied", "clear"):
        raise PermissionError
    if action == "hub":
        hub = {
            "name": "テスト音声",
            "version": "1.1",
            "uuid": _VOICE,
            "license_type": "CC0",
            "license_text": (
                "CC0 1.0 Universal\n\nNo Copyright - the person who associated a work "
                "with this deed has dedicated the work to the public domain."
            ),
            "source": f"https://hub.aivis-project.com/aivm-models/{_VOICE}",
            "fingerprint": "stub",
        }
        if scenario == "speech-license-url":
            hub["license_url"] = "https://example.org/license"
        return {"hub": hub}
    if action == "add":
        return {"details": {}}
    if action == "status":
        from anki_toolkit.audio.service import _status_value

        if scenario == "speech-stopped":
            return {
                "engine": _status_value(
                    {
                        "state": "stopped",
                        "executable": "C:/Program Files/AivisSpeech/run.exe",
                        "version": "1.3.1",
                        "installation": "managed",
                    }
                )
            }
        if scenario in ("speech-starting", "speech-unresponsive"):
            return {"engine": _status_value({"state": scenario.removeprefix("speech-")})}
        if scenario in ("speech-external", "speech-external-long", "speech-external-invalid"):
            return {
                "engine": _status_value(
                    {
                        "state": "external",
                        "version": "1.0.0",
                        "devices": {"cpu": True, "cuda": False},
                        "endpoint": _VOICE_ENDPOINT,
                    }
                )
            }
        if not scenario or scenario == "speech":
            return {"engine": _status_value({"state": "missing"})}
        return {
            "engine": _status_value(
                {
                    "state": "ready",
                    "restart_required": scenario == "speech-diagnostics",
                    "devices": {"cpu": True, "cuda": True},
                    "version": "1.0.0",
                    "device": "cpu",
                    "endpoint": "http://127.0.0.1:10101",
                    "pid": 4242,
                    "executable": "C:/Program Files/AivisSpeech/run.exe",
                    "port": 10101,
                    "threads": 4,
                }
            )
        }
    if action == "list":
        voice = {
            "name": "テスト音声 · Японский голос для чтения предложений и диалогов",
            "uuid": _VOICE,
            "version": "1.0",
            "architecture": "Style-Bert-VITS2",
            "license": "CC-BY-4.0",
            "source_url": f"https://hub.aivis-project.com/aivm-models/{_VOICE}",
            "loaded": True,
            "speakers": [
                {
                    "uuid": _VOICE,
                    "name": "テスト",
                    "styles": [{"name": "通常", "type": "talk", "id": 7}],
                    "languages": ["ja"],
                }
            ],
        }
        if scenario in ("speech-catalog", "speech-unused"):
            other = dict(
                voice,
                uuid=_VOICE_OTHER,
                name="あかり",
                loaded=False,
                license="CC0",
                source_url=f"https://hub.aivis-project.com/aivm-models/{_VOICE_OTHER}",
                update_available=True,
                latest_version="1.1",
            )
            return {"models": [voice, other]}
        if scenario == "speech-long-license":
            voice["license"] = (
                "Custom Voice License\n\nAttribution is required; redistribution "
                "must keep this notice."
            )
        if scenario == "speech-ambiguous":
            other_speaker = dict(
                voice["speakers"][0],
                uuid=_VOICE[:-1] + "3",
                name="Другой говорящий",
            )
            voice = dict(voice, speakers=[voice["speakers"][0], other_speaker])
        if scenario == "speech-mixed":
            other_speaker = dict(
                voice["speakers"][0],
                uuid=_VOICE[:-1] + "3",
                name="Другой говорящий",
                styles=[
                    {"name": "通常", "type": "talk", "id": 7},
                    {"name": "Другой", "type": "talk", "id": 8},
                ],
            )
            voice = dict(voice, speakers=[voice["speakers"][0], other_speaker])
        return {"models": [] if scenario == "speech-empty" else [voice]}
    if action == "preview":
        return {"source": _signal(0.4), "output": _signal(0.8)}
    if action in ("clear", "prune"):
        pinned = scenario == "speech-pinned"
        remaining = 80 if pinned else 56 if action == "prune" else 0
        return {
            "cache": {
                "entries": remaining,
                "sources": 0,
                "bytes": (120 if pinned else remaining) * 1048576,
                "source_bytes": 0,
                "limit": 100 * 1048576 if action == "prune" else 512 * 1048576,
                "removed": 156 - remaining,
            }
        }
    if action == "stats":
        return {
            "cache": {
                "entries": 156,
                "sources": 72,
                "bytes": 350 * 1048576,
                "source_bytes": 212 * 1048576,
                "limit": (100 if scenario in ("speech-pinned", "speech-pruned") else 512) * 1048576,
                "removed": 0,
            }
        }
    raise ValueError(action)


def _profile_page(page: Page, state: str) -> None:
    page.locator('[data-audio-tab="profiles"]').click()
    if state in ("rename", "restore"):
        page.locator(f'[data-profile="sp{state.title()}"]').click()
        if state == "restore":
            page.get_by_role("alertdialog").wait_for()
        return
    if state in ("signal", "limits", "bypass", "wav"):
        _effects_page(page, state)
        return
    if state == "sentence":
        page.locator("[data-sample-mode]").select_option("sentence")
    listen = page.locator("[data-listen]")
    listen.click()
    if state == "failed":
        page.locator("[data-notice][role=alert]").wait_for()
        return
    if state == "waiting":
        page.locator('[data-listen][data-state="busy"]').wait_for()
        return
    page.locator("[data-wave] svg").wait_for()
    if state == "playing":
        page.wait_for_function("""() => parseFloat(
          document.querySelector('[data-wave] span').style.left) > 10""")
        return
    page.locator('[data-listen][data-state="idle"]').wait_for()
    if state == "original":
        page.locator('[data-track="source"]').click()
    elif state == "metrics":
        page.locator("[data-metrics]").evaluate("e=>e.scrollIntoView({block:'end'})")
    elif state in ("stale", "refreshed"):
        page.locator("[data-sample-text]").fill("おはよう")
        if state == "refreshed":
            page.get_by_role("button", name=ui(ChromiumSurface(page), "spAgain")).click()
            page.locator('[data-listen][data-state="busy"]').wait_for()
            page.locator('[data-listen][data-state="idle"]').wait_for()
    elif state == "processing":
        page.locator('[data-band="db"]').first.fill("3")
        listen.scroll_into_view_if_needed()
    elif state in ("output", "dsp"):
        _effects_page(page, state)


def _effects_page(page: Page, state: str) -> None:
    if state == "signal":
        target = page.locator('[data-effects="synth"] details summary')
        target.click()
    elif state in ("output", "wav"):
        if state == "output":
            page.locator('[data-effects="dsp"] details summary').click()
        else:
            page.locator('[data-field="format"]').select_option("wav")
        target = page.locator('[data-effects="output"]')
    elif state == "bypass":
        target = page.get_by_role("switch", name=ui(ChromiumSurface(page), "spEq"))
        target.click()
    else:
        if state == "limits":
            rows = page.locator("[data-band-row]").all()
            for row, values in zip(
                rows, [("20", "24", "30"), ("20000", "-24", "0.1")], strict=True
            ):
                for name, value in zip(("hz", "db", "q"), values, strict=True):
                    row.locator(f'[data-band="{name}"]').fill(value)
        target = page.locator("[data-eq-curve]")
    target.evaluate("e=>e.scrollIntoView({block:'center'})")


def _confirm(page: Page) -> None:
    dialog = page.get_by_role("alertdialog")
    dialog.locator("[data-confirm-confirm]").click()
    dialog.wait_for(state="hidden")


def _model_page(page: Page, state: str) -> None:
    page.locator('[data-audio-tab="models"]').click()
    if state in ("models", "delete", "delete-many", "delete-end", "unused", "catalog"):
        card_id = _VOICE_OTHER if state in ("unused", "catalog") else _VOICE
        card = page.locator(f'[data-model="{card_id}"]')
        card.locator("summary").click()
        if state in ("delete", "delete-many", "delete-end", "unused"):
            card.locator("[data-delete]").click()
            dialog = page.get_by_role("alertdialog")
            dialog.wait_for()
            if state == "delete-end":
                body = dialog.locator("[data-confirm-body]")
                body.evaluate("node => { node.scrollTop = node.scrollHeight; }")
        return
    if state == "empty":
        return
    page.locator("[data-add]").click()
    form = page.locator("[data-install]")
    if state in ("file", "https"):
        form.locator("select").select_option(state)
        if state == "https":
            form.locator("input").fill("https://example.org/voice.aivmx")
    elif state != "add":
        form.locator("input").fill(_VOICE)
        form.locator("[data-install-check]").click()
        form.locator("[data-license]").wait_for()
        if state != "hub":
            form.locator("[data-install-confirm]").click()
            if state == "replace":
                page.get_by_role("alertdialog").wait_for()
                return
            _confirm(page)
            if state != "install":
                page.locator("[data-notice]").wait_for()
    if state in ("file", "https", "hub"):
        form.evaluate("e=>e.scrollIntoView({block:'center'})")


def _bulk_reply(scenario: str, replace: bool, operation: str) -> dict:
    from anki_toolkit.anki.audio_batch import Result

    result = Result(token=f"{operation}-{int(replace)}-plan")
    if scenario != "speech-bulk-zero":
        result.found, result.unique, result.ready, result.missing = 230, 120, 83, 37
        result.files, result.existing = 83, 12
        if replace:
            result.notes, result.ambiguous = 72, 4
        result.generated, result.source = 34, 3
    if scenario == "speech-bulk-plan-error":
        result.files, result.existing = 50, 0
        result.errors = 1
        result.error = {"kind": "audio.space", "message": "Недостаточно места на диске."}
    if scenario == "speech-bulk-partial":
        result.cancelled, result.copied = True, 34
    return asdict(result)


def _bulk_page(page: Page, state: str) -> None:
    _cache_page(page, "cache")
    generating = state in ("zero", "scan", "generating", "generated")
    if state in ("generating", "copying"):
        page.evaluate(
            """operation => {
                const send = window.ankiToolkitTransport;
                window.ankiToolkitTransport = (request, receive) => {
                    if (request.args.operation !== operation) return send(request, receive);
                    setTimeout(() => window.dispatchEvent(new CustomEvent('anki-toolkit:progress',
                        {detail:{id:request.id, phase:'fill', completed:18, total:37,
                                 ready:83, generated:16, source:2, errors:0}})), 0);
                };
            }""",
            "generate" if generating else "export",
        )
    if generating:
        page.locator("[data-bulk-scan]").click()
        page.locator("[data-bulk-summary]").wait_for()
        if state.startswith("generat"):
            page.locator("[data-generate]").click()
    else:
        page.locator("[data-setup]").click()
        if state != "files":
            page.locator("[data-export] input").check()
        if state not in ("files", "links"):
            page.locator("[data-copy]").click()
            page.locator(
                "[data-bulk-error]" if state == "failure" else "[data-export-summary]"
            ).wait_for()
        if state in ("copying", "partial"):
            page.locator("[data-copy]").click()
    if state in ("generating", "copying"):
        page.locator("[data-bulk-progress] progress[value]").wait_for()
    if state in ("generated", "partial"):
        page.locator("[data-bulk-summary]" if generating else "[data-export-summary]").wait_for()
    page.locator("[data-bulk]" if generating else "[data-export]").evaluate(
        "e=>e.scrollIntoView({block:'end'})"
    )


def _cache_page(page: Page, state: str) -> None:
    page.locator('[data-audio-tab="cache"]').click()
    page.locator("[data-clear]:enabled").wait_for()
    if state == "budget":
        budget = page.locator('[data-field="cache_mib"]')
        budget.fill("128")
        budget.evaluate("e=>e.scrollIntoView({block:'end'})")
        return
    if state in ("pinned", "pruned"):
        page.locator("[data-prune]").click()
    elif state != "cache":
        page.locator("[data-clear]").click()
        if state == "clear":
            page.get_by_role("alertdialog").wait_for()
            return
        _confirm(page)
    if state != "cache":
        page.locator("[data-notice]").wait_for()


def _speech_page(page: Page, surface: ChromiumSurface, scenario: str) -> dict:
    state = scenario.removeprefix("speech-")
    if state in ("waiting", "install"):
        page.evaluate(
            """operation => {
            const send = window.ankiToolkitTransport;
            window.ankiToolkitTransport = (request, receive) => {
                if (request.args.operation !== operation) send(request, receive);
            };
        }""",
            "preview" if state == "waiting" else "add",
        )
    section(surface, "speech")
    page.locator("[data-configure]").wait_for()
    page.locator(".speech [role=status]").wait_for(state="hidden")
    if state in ("settings", "external", "external-long", "external-invalid", "path"):
        page.locator("[data-configure]").click()
        if state == "path":
            page.locator("#engine-path").fill(
                "C:/Program Files/AivisSpeech/AivisSpeech-Engine/run.exe"
            )
        if state == "external-long":
            address = page.locator('[data-field="endpoint"]')
            address.fill(_VOICE_ENDPOINT_LONG)
            address.locator("..").evaluate("node => node.scrollIntoView({block:'center'})")
            address.press("End")
        if state == "external-invalid":
            address = page.locator('[data-field="endpoint"]')
            address.fill(_VOICE_ENDPOINT_INVALID)
            address.press("End")
    elif state == "diagnostics":
        page.locator("[data-diagnostics]").click()
    elif state == "focus":
        page.locator('[data-audio-tab="profiles"]').focus()
        page.keyboard.press("Shift+Tab")
        page.locator('[data-audio-tab="models"]').hover()
    elif state == "draft":
        page.locator(".speech [role=switch]").click()
        section(surface, "appearance")
        page.locator(".footer-actions button").first.wait_for()
    elif state.startswith("bulk-"):
        _bulk_page(page, state.removeprefix("bulk-"))
    elif state in ("cache", "clear", "cleared", "pinned", "pruned", "denied", "budget"):
        _cache_page(page, state)
    elif state in (
        "models",
        "empty",
        "add",
        "delete",
        "delete-many",
        "delete-end",
        "unused",
        "catalog",
        "file",
        "https",
        "hub",
        "install",
        "installed",
        "rejected",
        "replace",
    ):
        _model_page(page, state)
    elif state not in ("ready", "stopped", "starting", "unresponsive", "error"):
        _profile_page(page, state)
    requested = {"state": state}
    if scenario in _FAILURES:
        requested["response"] = _FAILURES[scenario]
    return requested


def scenario_transport(
    work: Path, scenario: str, inputs: dict[str, Any], language: str
) -> Transport | None:
    """Собственный транспорт сценария: загрузка и изолированные данные ему не нужны общие."""
    if scenario in BROWSER_SCENARIOS and scenario.startswith("speech-"):
        return _speech_transport(work / scenario, inputs, language, scenario)
    if scenario not in ISOLATED_SCENARIOS and scenario != "progress":
        return None
    root = work / scenario
    active = Transport(
        root, {"dark": inputs.get("dark", False), "empty": True, "language": language}
    )
    if scenario in ISOLATED_SCENARIOS:
        active.input_hashes[scenario] = prepare_isolated(scenario, root)
        active.origins[scenario] = "synthetic"
    return active


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def data_mode(origins: Mapping[str, str]) -> str:
    kinds = set(origins.values())
    return "mixed" if len(kinds) > 1 else next(iter(kinds), "empty")


def provide_bundle(
    context: BrowserContext,
    bundle: Path | Mapping[str, bytes],
    send: Callable[[dict[str, Any]], dict[str, Any]],
    language: str = "ru_RU",
) -> None:
    assets = (
        {name: (bundle / name).read_bytes() for name in ASSETS}
        if isinstance(bundle, Path)
        else bundle
    )

    def serve(route: Route) -> None:
        url = route.request.url
        name = url.removeprefix(URL) or "index.html"
        if url.startswith(URL) and name in ASSETS:
            route.fulfill(body=assets[name], content_type=ASSETS[name])
        else:
            route.abort()

    context.add_init_script(f"""document.addEventListener('readystatechange', () => {{
        const meta = document.createElement('meta');
        meta.name = 'anki-toolkit-locale';
        meta.content = '{locale_for(language)}';
        document.head.append(meta);
    }}, {{once: true}})""")
    context.route("**/*", serve)
    context.expose_function("visualRequest", send)
    context.add_init_script(
        "window.ankiToolkitTransport = (request, receive) => "
        "window.visualRequest(request).then(receive)"
    )


def _progress(page: Page, surface: ChromiumSurface) -> None:
    # В автономном хосте загрузка остаётся активной до снятия кадра.
    page.evaluate("""() => {
        const send = window.ankiToolkitTransport;
        window.ankiToolkitTransport = (request, receive) => {
            if (request.action !== 'install') return send(request, receive);
            queueMicrotask(() => window.dispatchEvent(new CustomEvent('anki-toolkit:progress', {
                detail: {id: request.id, phase: 'download', unit: 'bytes',
                         completed: 4096, total: 8192}
            })));
        };
    }""")
    section(surface, "dictionaries")
    page.get_by_role("button", name=ui(surface, "install"), exact=True).first.click()
    progress = page.get_by_role("progressbar", name=ui(surface, "progress"))
    progress.wait_for()
    assert progress.get_attribute("value") == "4096"
    assert page.get_by_role("button", name=ui(surface, "stop"), exact=True).is_visible()


def ready_frame(page: Page) -> None:
    page.evaluate("document.fonts.ready")
    page.wait_for_function(
        """!document.getAnimations().some(animation => animation.playState === 'running'
            && Number.isFinite(animation.effect?.getComputedTiming().endTime))"""
    )
    page.evaluate("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def _require_contour(scenario: str, geometry: dict) -> None:
    """Сценарий с найденным акцентом обязан содержать хотя бы один контур."""
    if scenario in {"analysis", "analysis-partial"} and not geometry["contours"]:
        raise ValueError("Не найден контур результата анализа.")


def _save_materials(
    output: Path,
    scenario: str,
    context: Any,
    console: Any,
    failures: Any,
    geometry: dict,
    *,
    passed: bool,
    complete: bool,
) -> None:
    """Сохранить материалы кадра, отметив полноту только после их записи."""
    failure = sys.exc_info()[1]
    try:
        context.tracing.stop(path=output / f"{scenario}.zip")
        (output / f"{scenario}-console.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in console.lines + failures.lines),
            "utf-8",
        )
    except OSError as error:
        complete = False
        if failure is None:
            failure = error
        else:
            failure.add_note(f"Не удалось сохранить материалы кадра: {error}")
    try:
        (output / f"{scenario}-assertions.json").write_text(
            json.dumps(
                dict(
                    version=1,
                    passed=passed,
                    complete=complete,
                    truncated=console.truncated
                    or failures.truncated
                    or geometry.get("truncated", False),
                )
            ),
            "utf-8",
        )
    except OSError as error:
        if failure is None:
            raise
        failure.add_note(f"Не удалось записать состояние кадра: {error}")
    if failure is not None and sys.exc_info()[1] is None:
        raise failure


def capture(
    bundle: Path,
    scenarios: list[str],
    theme: str,
    viewport: tuple[int, int],
    dpi: int,
    inputs: dict[str, Any],
    output: Path,
) -> dict[str, Any]:
    assets = {name: (bundle / name).read_bytes() for name in ASSETS}
    hashes = {name: sha256(data).hexdigest() for name, data in assets.items()}
    output.mkdir(parents=True, exist_ok=True)
    language = inputs.get("language", "ru_RU")
    if theme != "inherit":
        inputs = {**inputs, "dark": theme == "dark"}
    request = inputs.get("query", "まゆげ{眉毛}")
    results = []
    with TemporaryDirectory() as work, sync_playwright() as playwright:
        base = (
            inputs
            if any(case not in ISOLATED_SCENARIOS for case in scenarios)
            else {"empty": True, "language": language}
        )
        transport = Transport(Path(work) / "dictionaries", base)
        active = transport
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": viewport[0], "height": viewport[1]},
            device_scale_factor=dpi / 96,
            reduced_motion="reduce",
        )
        provide_bundle(context, assets, lambda request: active.send(request), language)
        for scenario in scenarios:
            active = scenario_transport(Path(work), scenario, inputs, language) or transport
            page = context.new_page()
            inspect = inputs.get("inspect", False)
            passed = False
            from .visual_inspection import Messages, check_geometry

            console = Messages()
            geometry = {}
            complete = False
            if inspect:
                from .visual_inspection import OBSERVE

                context.tracing.start(screenshots=True, snapshots=True)
                page.add_init_script(OBSERVE)
                page.on(
                    "console",
                    lambda message, logs=console: logs.append(message.text),
                )
            failures = Messages()
            errors = failures.lines
            page.on("pageerror", lambda error, logs=failures: logs.append(str(error)))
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
                if scenario in BROWSER_SCENARIOS and scenario.startswith("speech-"):
                    requested = _speech_page(page, surface, scenario)
                elif scenario == "progress":
                    _progress(page, surface)
                    requested = {"phase": "download", "completed": 4096, "total": 8192}
                else:
                    requested = perform(surface, scenario, theme, request)
                ready_frame(page)
                assert not errors, errors
                assert_window_width(surface)
                japanese = has_japanese(scenario) or (
                    scenario == "words" and page.locator("tbody tr").count() > 0
                )
                metrics = frame_metrics(surface, japanese=japanese)
                assert metrics["locale"] == locale_for(language)
                assert metrics["effective_theme"] == ("dark" if inputs.get("dark") else "light")
                frame = output / f"{scenario}-{theme}.png"
                page.screenshot(path=frame, animations="disabled")
                if inspect:
                    from .visual_inspection import GEOMETRY

                    geometry = page.evaluate(GEOMETRY)
                    (output / f"{scenario}-geometry.json").write_text(json.dumps(geometry), "utf-8")
                    (output / f"{scenario}.html").write_text(page.content(), "utf-8")
                passed = True
                if inspect:
                    check_geometry(geometry)
                    _require_contour(scenario, geometry)
                    if console.truncated or failures.truncated or errors:
                        raise ValueError("Усечён журнал Chromium или произошла ошибка страницы.")
                complete = True
                results.append(
                    {
                        "scenario": scenario,
                        "file": frame.name,
                        **metrics,
                        "sha256": sha(frame),
                        "request_sha256": request_sha256(scenario, request),
                        "requested": requested,
                        "input_sha256": active.input_hashes,
                        "input_origins": active.origins,
                        "ready_seconds": ready,
                        "interaction_and_capture_seconds": perf_counter() - started,
                        "errors": errors,
                    }
                )
            finally:
                try:
                    if inspect:
                        _save_materials(
                            output,
                            scenario,
                            context,
                            console,
                            failures,
                            geometry,
                            passed=passed,
                            complete=complete,
                        )
                finally:
                    page.close()
        input_hashes = {
            key: value for frame in results for key, value in frame["input_sha256"].items()
        }
        origins = {key: value for frame in results for key, value in frame["input_origins"].items()}
        report = {
            "mode": "chromium",
            "host_language": language,
            "locale": locale_for(language),
            "data": data_mode(origins),
            "os": platform.platform(),
            "bundle_sha256": hashes,
            "input_sha256": input_hashes,
            "input_origins": origins,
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
        }
        browser.close()
    return report
