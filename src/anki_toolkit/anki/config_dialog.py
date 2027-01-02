"""Штатное окно конфигурации Anki и ограниченный мост к WebView."""

import json
import logging
import os
import re
import sys
from collections.abc import Callable
from concurrent.futures import Future, wait
from contextlib import suppress
from contextvars import copy_context
from copy import deepcopy
from dataclasses import asdict, replace
from functools import partial
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Lock, current_thread, main_thread
from time import monotonic
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import uuid4

from anki_toolkit import __version__
from anki_toolkit.audio import cache
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.diagnostics import Trace
from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.core.diagnostics import operation as trace_operation
from anki_toolkit.core.errors import ConfigError
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.core.speech import Profile
from anki_toolkit.dictionaries import DictionaryError, ErrorKind
from anki_toolkit.dictionaries.model import Operation, Progress

from . import audio_ui, batch, card_pitch, dictionary_directory, morphology, resolution
from .lifetime import lifetime
from .localization import host_locale, label, localize, translate
from .ui_model import UiModel, segmentation, source_id

_aqt = import_module("aqt")
_qt = import_module("aqt.qt")
_webview = import_module("aqt.webview")
_theme = import_module("aqt.theme")
_utils = import_module("aqt.utils")
_LOG = logging.getLogger(__name__)
_ASSETS = resources_dir() / "configuration"
_ASSET_NAMES = ("configuration.css", "configuration.js")
_PREFIX = "anki-toolkit:"
_WAIT = "Дождитесь завершения текущей операции."
_INSTALL_STOP_TIMEOUT = 8.0
_PLAN_JOBS = {"scan", "fill", "reviewPage", "exportAudio"}
_EDITOR_JOBS = _PLAN_JOBS | {"bulkAudio"}
_BATCH = {"scan", "fill", "batchPage", "reviewPage", "reviewApply", "reviewEdit"}
_BACKGROUND = {
    "sources": "sources",
    "entries": "entries",
    "entry": "entry",
    "personalExample": "entries",
    "existing": "entry",
    "analyze": "analysis",
    "frequency": "analysis",
    "morphology": "component",
    "installMorphology": "mutation",
    "priority": "mutation",
    "saveEntry": "mutation",
    "removeEntry": "mutation",
    "install": "mutation",
    "verify": "mutation",
    "rebuild": "mutation",
    "removeSource": "mutation",
    "update": "mutation",
    "check": "updates",
}


def _initialize_defaults(path: Path) -> None:
    if path.exists():
        return
    temporary = None
    try:
        with NamedTemporaryFile(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            mode="w",
            encoding="utf-8",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(default_config().to_mapping(), stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        with suppress(FileExistsError):
            path.hardlink_to(temporary)
    finally:
        if temporary is not None:
            temporary.unlink()


def _config_for_window(get_config: Callable[[], Config]) -> Config | None:
    try:
        config = get_config()
    except (ConfigError, ValueError) as error:
        reason = error.message if isinstance(error, ConfigError) else str(error)
        warning = translate(reason, host_locale(), "config")
        if isinstance(error, ConfigError) and error.parameter:
            warning = f"{error.parameter}: {warning}"
        _utils.showWarning(warning, parent=_aqt.mw)
        return None
    if not all((_ASSETS / name).is_file() for name in _ASSET_NAMES):
        _utils.showWarning(
            translate("В установленной сборке отсутствуют ресурсы окна.", host_locale()),
            parent=_aqt.mw,
        )
        return None
    return config


def _ensure_engine_stops(hook: Any, retry: Callable[[Any, str], None]) -> None:
    generation = sys.modules.get("anki_toolkit.audio.generation")
    if generation is not None and not generation.shutdown_stops(_INSTALL_STOP_TIMEOUT):
        hook.append(retry)
        raise TimeoutError(
            "Не удалось дождаться остановки движка. Повторите установку и перезапустите Anki."
        )


def _guard_install(
    manager: Any,
    addon: str,
    current: Callable[[], "ConfigDialog | None"],
    stop_audio: Callable[[], bool | None] | None = None,
) -> None:
    hook = _aqt.gui_hooks.addon_manager_will_install_addon

    def close() -> None:
        if (window := current()) is not None:
            window.done(0)

    def before_install(owner: Any, package: str) -> None:
        if owner is not manager or package != addon:
            return
        stopped: bool | None = True
        if stop_audio:
            if current_thread() is main_thread():
                stopped = stop_audio()
            else:
                stopped = _stop_audio_on_main(stop_audio)
        if stopped is False:
            hook.append(before_install)
            raise TimeoutError(
                "Не удалось подтвердить остановку воспроизведения. "
                "Дождитесь окончания звука и повторите установку."
            )
        idle = lifetime.stop()
        _aqt.mw.taskman.run_on_main(close)
        if not idle:
            # Anki удаляет обработчик, прервавший установку исключением.
            hook.append(before_install)
            raise TimeoutError("Anki Toolkit остановлен. Повторите установку и перезапустите Anki.")
        _ensure_engine_stops(hook, before_install)

    hook.append(before_install)


def _stop_audio_on_main(stop_audio: Callable[[], bool | None]) -> bool | None:
    done: Future[bool | None] = Future()
    started = False
    cancelled = False
    lock = Lock()

    def run() -> None:
        nonlocal started
        with lock:
            if cancelled:
                return
            started = True
        try:
            result = stop_audio()
        except Exception as exc:
            done.set_exception(exc)
        except BaseException as exc:
            done.set_exception(exc)
            raise
        else:
            done.set_result(result)

    _aqt.mw.taskman.run_on_main(run)
    wait([done], timeout=_INSTALL_STOP_TIMEOUT)
    with lock:
        if not started:
            cancelled = True
            return False
    return done.result()


def _answer(pending: Future[bool], operation: Operation) -> bool:
    while not pending.done():
        if operation.cancelled and operation.cancelled():
            return False
        try:
            return pending.result(timeout=0.1)
        except TimeoutError:
            continue
    return pending.result()


def _bounded_text(value: object, purpose: str) -> str:
    if not isinstance(value, str) or len(value) > 200_000:
        raise ValueError(f"Недопустимый текст для {purpose}.")
    return value


def _request(command: str, last_id: int) -> tuple[int, str, dict[str, Any]]:
    if len(command) > 256_000:
        raise ValueError("Запрос превышает допустимый размер.")
    request = json.loads(command.removeprefix(_PREFIX))
    if not isinstance(request, dict) or set(request) != {"id", "action", "args"}:
        raise ValueError("Неверный формат запроса.")
    rid, action, args = (request[key] for key in ("id", "action", "args"))
    if (
        type(rid) is not int
        or not last_id < rid < 2**53
        or not isinstance(action, str)
        or not isinstance(args, dict)
    ):
        raise ValueError("Неверный идентификатор или аргументы запроса.")
    return rid, action, args


def _web_exports(asset_dir: str, card_dir: str) -> str:
    return "|".join(
        re.escape(f"{directory}/{file}")
        for directory, files in (
            (asset_dir, _ASSET_NAMES),
            (card_dir, card_pitch.ASSET_NAMES),
        )
        for file in files
    )


def _bulk_args(args: dict[str, Any]) -> tuple[str, str, str, bool, str]:
    action, deck, mode, replace_fields, token = (
        args.get(key) for key in ("operation", "deck", "mode", "replace", "token")
    )
    if (
        action not in ("scan", "generate", "preview", "export")
        or not isinstance(deck, str)
        or not isinstance(token, str)
        or mode not in ("all", "word", "sentence")
        or type(replace_fields) is not bool
        or (action in ("preview", "export") and mode != "all")
        or (action in ("scan", "generate") and replace_fields)
    ):
        raise ValueError("Недопустимые параметры обработки аудио.")
    return action, deck, mode, replace_fields, token


def _stored_config(manager: Any, addon: str) -> Config:
    stored = manager.getConfig(addon)
    if stored is None:
        raise ValueError("Anki не удалось прочитать конфигурацию дополнения.")
    return Config.from_mapping(stored)


def _dictionary_path(folder: Path, config: Config) -> Path:
    directory = config.dictionaries.data_dir
    return Path(directory) if directory else dictionary_directory(folder)


def _claim_automatic_check(state: list[float | None]) -> bool:
    now = monotonic()
    last = state[0]
    if last is not None and now - last < 3600:
        return False
    state[0] = now
    return True


def _restart_warning() -> None:
    _utils.showWarning(
        translate("Для продолжения работы перезапустите Anki.", host_locale()),
        parent=_aqt.mw,
    )


def _create_config_dialog(
    addon: str,
    asset_dir: str,
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
    claim_check: Callable[[], bool],
) -> "ConfigDialog | None":
    with lifetime.use() as allowed:
        if not allowed:
            return None
        config = _config_for_window(get_config)
        if config is None:
            return None
        dialog = ConfigDialog(addon, asset_dir, get_path(config), config, claim_check)
        dialog.setWindowModality(_qt.Qt.WindowModality.WindowModal)
        return dialog


def register(module: str) -> None:
    manager = _aqt.mw.addonManager
    addon = manager.addonFromModule(module)
    folder = Path(manager.addonsFolder(addon))
    root = resources_dir().resolve().relative_to(folder.resolve()).as_posix()
    asset_dir = f"{root}/configuration"
    card_dir = f"{root}/card-pitch"
    exports = _web_exports(asset_dir, card_dir)
    manager.setWebExports(addon, rf"^(?:{exports})$")
    _initialize_defaults(folder / "config.json")

    def get_config() -> Config:
        return _stored_config(manager, addon)

    def get_path(config: Config) -> Path:
        return _dictionary_path(folder, config)

    audio = card_pitch.register(
        get_config,
        get_path,
        f"/_addons/{quote(addon)}/{quote(card_dir)}",
        resources_dir() / "card-pitch",
        audio_packages=folder / "user_files" / "audio",
    )

    active: ConfigDialog | None = None
    check_state: list[float | None] = [None]

    _guard_install(manager, addon, lambda: active, audio.shutdown if audio else None)

    def claim_check() -> bool:
        return _claim_automatic_check(check_state)

    def open_config() -> None:
        nonlocal active
        if lifetime.stopped.is_set():
            _restart_warning()
            return
        if active is not None:
            active.raise_()
            active.activateWindow()
            return
        active = _create_config_dialog(addon, asset_dir, get_config, get_path, claim_check)
        if active is None:
            return
        try:
            active.exec()
        finally:
            active.deleteLater()
            active = None

    def from_toolbar() -> None:
        # WebEngine завершает вызов моста до входа в модальный цикл окна.
        _qt.QTimer.singleShot(0, open_config)

    def add_link(links: list[str], toolbar: Any) -> None:
        command = "anki-toolkit-config"
        links.append(toolbar.create_link(command, "Anki Toolkit", from_toolbar, id=command))

    _aqt.gui_hooks.top_toolbar_did_init_links.append(add_link)
    manager.setConfigAction(addon, open_config)


def _failure(error: Exception) -> dict[str, Any]:
    if isinstance(error, AudioError):
        payload: dict[str, Any] = {"kind": "audio." + error.kind, "message": str(error)}
        if error.reason is not None:
            payload["reason"] = error.reason
        return {"ok": False, "error": payload}
    if isinstance(error, ConfigError | DictionaryError):
        return {"ok": False, "error": error.to_json()}
    if isinstance(error, ValueError | RecursionError):
        return {"ok": False, "error": {"kind": "invalid_input", "message": str(error)}}
    _LOG.error("Ошибка операции окна конфигурации.", exc_info=error)
    return {
        "ok": False,
        "error": {"kind": "unexpected", "message": "Не удалось выполнить операцию."},
    }


def _note_types(*, discover: bool = True) -> dict[str, Any]:
    mw = _aqt.mw
    col = mw.col
    collection = sha256(f"{mw.pm.profileFolder()}|{col.crt}".encode()).hexdigest()
    types = []
    for model in col.models.all():
        fields = [(field.get("id"), field["name"]) for field in model["flds"]]
        schema = sha256(json.dumps(fields).encode()).hexdigest()
        types.append(
            {
                "model": str(model["id"]),
                "name": model["name"],
                "schema": schema,
                "fields": [name for _, name in fields],
            }
        )
    decks: dict[str, dict[str, Any]] = {
        str(d.id): {"id": str(d.id), "name": d.name, "models": []}
        for d in col.decks.all_names_and_ids(include_filtered=False)
    }
    if discover:
        direct: dict[str, set[str]] = {}
        for deck, mid in col.db.all(
            "SELECT DISTINCT coalesce(nullif(c.odid,0),c.did), n.mid "
            "FROM cards c JOIN notes n ON n.id=c.nid"
        ):
            if str(deck) in decks:
                direct.setdefault(str(deck), set()).add(str(mid))
        scopes = batch.deck_scopes(list(decks.values()))
        for deck_id, item in decks.items():
            item["models"] = sorted(
                {model for member in scopes[deck_id] for model in direct.get(member, ())}
            )
    return {"collection": collection, "types": types, "decks": list(decks.values())}


def _decks() -> dict[str, Any]:
    return {
        "decks": [
            {"id": str(d.id), "name": d.name}
            for d in _aqt.mw.col.decks.all_names_and_ids(include_filtered=False)
        ]
    }


def _validate_rules(old: Config, new: Config) -> None:
    if old.frequency.rules == new.frequency.rules:
        return
    context = _note_types(discover=False)
    scope = context["collection"]
    if [r for r in old.frequency.rules if r.collection != scope] != [
        r for r in new.frequency.rules if r.collection != scope
    ]:
        raise ValueError("Нельзя менять правила другой коллекции.")
    models = {m["model"]: m for m in context["types"]}
    for rule in new.frequency.rules:
        if rule in old.frequency.rules:
            continue
        model = models.get(rule.model)
        if (
            not model
            or rule.name != model["name"]
            or rule.schema != model["schema"]
            or not any(d["id"] == rule.deck for d in context["decks"])
            or not {rule.source, *rule.hints, *rule.targets} <= set(model["fields"])
        ):
            raise ValueError("Тип заметки или его поля изменились. Откройте настройки заново.")


class ConfigDialog(_qt.QDialog):
    def __init__(
        self,
        addon: str,
        asset_dir: str,
        path: Path,
        config: Config,
        claim_check: Callable[[], bool],
    ) -> None:
        super().__init__(_aqt.mw)
        self.addon = addon
        self.path = path
        self.config = config
        self.claim_check = claim_check
        self.locale = host_locale()
        self.model = UiModel(path)
        self.plan: batch.Plan | None = None
        self.window_id = uuid4().hex
        self.jobs: dict[int, tuple[str, Event]] = {}
        self.last_id = 0
        self.alive = True
        self.ready = False
        self.import_confirmation: tuple[int, bool, Future[bool]] | None = None
        self.blocked_windows: list[Any] = []
        self.pending_fill: int | None = None

        self.setWindowTitle("Anki Toolkit")
        self.setMinimumSize(430, 390)
        self.resize(1100, 760)
        layout = _qt.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.web = _webview.AnkiWebView(parent=self)
        layout.addWidget(self.web)
        self.web.set_bridge_command(self._bridge, self)
        prefix = f"/_addons/{quote(addon, safe='')}/{quote(asset_dir)}"
        css, script = _ASSET_NAMES
        theme = self._apply_theme()
        self.web.stdHtml(
            '<div id="app"></div>',
            head=(
                f'<script>document.documentElement.dataset.theme="{theme}"</script>'
                '<meta name="anki-toolkit-host" content="anki">'
                f'<meta name="anki-toolkit-locale" content="{self.locale}">'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                f'<link rel="stylesheet" href="{prefix}/{css}">'
                f'<script type="module" src="{prefix}/{script}"></script>'
            ),
            default_css=False,
        )

        _aqt.gui_hooks.theme_did_change.append(self._theme_changed)
        if hasattr(_aqt.gui_hooks, "av_player_will_play"):
            _aqt.gui_hooks.av_player_will_play.append(self._interrupt_preview)

    def _interrupt_preview(self, _tag: Any) -> None:
        self._send("interruptPreview", None)

    def _apply_theme(self) -> str:
        theme = "dark" if _theme.theme_manager.night_mode else "light"
        color = _qt.QColor("#1b1b20" if theme == "dark" else "#ffffff")
        palette = self.palette()
        palette.setColor(_qt.QPalette.ColorRole.Window, color)
        self.setPalette(palette)
        self.web.page().setBackgroundColor(color)
        return theme

    def _theme_changed(self) -> None:
        self._apply_theme()
        self._send("theme", bool(_theme.theme_manager.night_mode))

    def reject(self) -> None:
        if self.ready and not lifetime.stopped.is_set():
            self._send("closeRequested", None)
        else:
            self.done(0)

    def done(self, result: int) -> None:
        if not self.alive:
            return
        _aqt.gui_hooks.theme_did_change.remove(self._theme_changed)
        if hasattr(_aqt.gui_hooks, "av_player_will_play"):
            _aqt.gui_hooks.av_player_will_play.remove(self._interrupt_preview)
        self.alive = False
        if trace := active_trace.get():
            trace.event(
                "bridge", "close", source="anki", window=self.window_id, pending=list(self.jobs)
            )
        for _, cancelled in self.jobs.values():
            cancelled.set()
        if self.pending_fill is not None:
            rid = self.pending_fill
            self.pending_fill = None
            if rid in self.jobs:
                failed: Future[Any] = Future()
                failed.set_exception(
                    DictionaryError(ErrorKind.CANCELLED, "Словарная операция отменена.")
                )
                self._finish_job(rid, failed)
            else:
                self._unblock_windows()
        if not self._plan_busy():
            self._forget()
        self._dismiss_import()
        self.web.cleanup()
        super().done(result)

    def _send(self, name: str, data: Any) -> None:
        if self.alive and not lifetime.stopped.is_set():
            detail = json.dumps(data, ensure_ascii=True, allow_nan=False)
            self.web.eval(
                f"window.dispatchEvent(new CustomEvent('{_PREFIX}{name}', {{detail:{detail}}}))"
            )

    def _bridge(self, command: str) -> dict[str, Any] | None:
        with lifetime.use() as allowed:
            if allowed:
                return self._dispatch(command)
        self.done(0)
        return None

    def _trace_request(self, rid: int, action: str) -> None:
        if trace := active_trace.get():
            trace.event(
                "bridge",
                "request",
                source="anki",
                window=self.window_id,
                rid=rid,
                action=action
                if action in _BACKGROUND
                or action in _BATCH
                or action
                in {
                    "initialize",
                    "audio",
                    "bulkAudio",
                    "audioFile",
                    "canPreview",
                    "copyText",
                    "saveText",
                    "openUrl",
                    "openCache",
                    "noteTypes",
                    "decks",
                    "saveConfig",
                    "segment",
                    "claimCheck",
                    "openDirectory",
                    "importDecision",
                    "cancel",
                    "close",
                    "import",
                }
                else "unknown",
            )

    def _dispatch(self, command: str) -> dict[str, Any] | None:
        if not self.alive or not command.startswith(_PREFIX):
            return None
        try:
            rid, action, args = _request(command, self.last_id)
            self.last_id = rid
            self._trace_request(rid, action)
            if self._audio_action(rid, action, args):
                return None
            if action in _BATCH:
                return self._batch(rid, action, args)
            if action in _BACKGROUND:
                self._start(rid, _BACKGROUND[action], lambda op: self.model.run(action, args, op))
                return None
            if action == "noteTypes":
                self._start(rid, "noteTypes", lambda op: _note_types())
                return None
            if action == "decks":
                self._start(rid, "decks", lambda op: _decks())
                return None
            if action == "import":
                if self._busy("mutation"):
                    raise ValueError("Дождитесь завершения текущего изменения словаря.")
                identifier = source_id(args["id"]) if "id" in args else None
                selected, _ = _qt.QFileDialog.getOpenFileName(
                    self,
                    translate("Выберите архив словаря, XML JMdict или частотный TSV", self.locale),
                    "",
                    translate(
                        "Словари (*.zip *.xml *.gz *.jmdict *.tsv);;Все файлы (*)", self.locale
                    ),
                )
                if selected:
                    self._start(
                        rid,
                        "mutation",
                        lambda op: self._import(rid, Path(selected), identifier, op),
                    )
                    return None
                return {"ok": True, "value": None}
            return {"ok": True, "value": self._local(action, args)}
        except Exception as error:
            return self._localized(_failure(error))

    def _audio_action(self, rid: int, action: str, args: dict[str, Any]) -> bool:
        if action == "bulkAudio":
            self._bulk_audio(rid, args)
            return True
        if action == "audio":
            if self._busy("bulkAudio") or self._busy("exportAudio"):
                raise ValueError(_WAIT)
            self._audio(rid, args)
            return True
        return False

    def _bulk_audio(self, rid: int, args: dict[str, Any]) -> None:
        if self._plan_busy() or self._busy("audio") or self._busy("mutation"):
            raise ValueError(_WAIT)
        action, deck, mode, replace_fields, token = _bulk_args(args)
        mw = _aqt.mw
        config = replace(
            self.config, dictionaries=replace(self.config.dictionaries, data_dir=str(self.path))
        )
        packages = Path(mw.addonManager.addonsFolder(self.addon)) / "user_files" / "audio"
        try:
            audio_ui.load_psutil(packages)
        except ImportError as exc:
            raise AudioError("psutil", "Установите psutil в user_files/audio") from exc
        from . import audio_batch

        work = audio_batch.Work(mw.col, config, deck, mode, replace_fields, action, token, Event())
        self.audio_work = work
        group = "exportAudio" if action == "export" and replace_fields else "bulkAudio"
        self._start(rid, group, partial(self._bulk_execute, work, config, action), work.cancel)

    def _bulk_check(self, work: Any, config: Config) -> None:
        mw = _aqt.mw
        if not self.alive or mw.col is not work.col:
            raise ValueError(batch.STALE)
        stored = Config.from_mapping(mw.addonManager.getConfig(self.addon) or {})
        if stored.audio != config.audio or stored.dictionaries != self.config.dictionaries:
            raise ValueError(batch.STALE)

    def _bulk_execute(self, work: Any, config: Config, action: str, op: Operation) -> Any:
        run = self._collection_runner(
            op, partial(self._bulk_check, work, config), writing=action == "export"
        )
        return asdict(work.run(op, run))

    def _audio(self, rid: int, args: dict[str, Any]) -> None:
        folder = Path(_aqt.mw.addonManager.addonsFolder(self.addon))
        config = replace(
            self.config, dictionaries=replace(self.config.dictionaries, data_dir=str(self.path))
        )
        cancelled = Event()
        self._start(
            rid,
            "audio",
            lambda _: audio_ui.run(config, folder / "user_files" / "audio", args, cancelled),
            cancelled,
        )

    def _forget(self) -> None:
        if self.plan:
            self.plan.close()
            self.plan = None

    def _check_plan(self, plan: batch.Plan) -> None:
        mw = _aqt.mw
        if not self.alive or mw.col is not plan.col:
            raise ValueError(batch.STALE)
        stored = Config.from_mapping(mw.addonManager.getConfig(self.addon) or {})
        if stored.frequency != plan.config or stored.dictionaries != self.config.dictionaries:
            raise ValueError(batch.STALE)
        plan.validate(_note_types(discover=False))

    def _collection_runner(
        self, op: Operation, check: Callable[[], None], *, writing: bool = False
    ) -> Callable:
        taskman = _aqt.mw.taskman

        def run(fn: Callable, *args: Any) -> Any:
            done: Future[Any] = Future()

            def read() -> Any:
                op.check()
                check()
                return fn(*args)

            def submit() -> None:
                try:
                    taskman.run_in_background(read, done.set_result, uses_collection=True)
                except Exception as exc:
                    done.set_exception(exc)

            taskman.run_on_main(submit)
            while not done.done():
                if not writing:
                    op.check()
                wait([done], timeout=0.1)
            return done.result().result()

        return run

    def _scan(self, plan: batch.Plan, op: Operation) -> Any:
        run = self._collection_runner(op, lambda: self._check_plan(plan))
        with morphology.series(self.model.service, op) as analyzer:
            summary = plan.scan(analyzer, op, run)
            resolution.prepare(plan, analyzer, op)
        run(op.check)
        self._sources_current(plan)
        return summary

    def _sources_current(self, plan: batch.Plan) -> None:
        if self.model.service.frequency_generations() != plan.generations:
            raise ValueError(batch.STALE)

    def _fill(self, plan: batch.Plan, op: Operation) -> Any:
        def check() -> None:
            self._check_plan(plan)
            self._sources_current(plan)

        with self.model.service.frequency_snapshot() as view:
            if view.generations() != plan.generations or not morphology.installed():
                raise ValueError(batch.STALE)
            return plan.fill(op, check, translate("Заполнение частотности", self.locale))

    def _review(self, plan: batch.Plan, args: dict, op: Operation) -> dict:
        def check():
            self._check_plan(plan)
            self._sources_current(plan)

        check()
        with self.model.service.frequency_snapshot() as view:
            if (
                view.generations() != plan.generations
                or not morphology.installed()
                or (view.revisions() | {"sudachi": morphology.VERSIONS}) != plan.revisions
            ):
                raise ValueError(batch.STALE)
            if "actions" in args:
                return resolution.apply(
                    plan,
                    args["actions"],
                    op,
                    check,
                    translate("Заполнение частотности", self.locale),
                )
            return resolution.page(plan, view, args["after"], args["category"], op, check=check)

    def _edit_note(self, plan: batch.Plan, nid: int) -> None:
        if not self.alive or self.plan is not plan:
            return
        try:
            try:
                self._check_plan(plan)
                resolution.row_for(plan, nid)
            except ValueError:
                _utils.showWarning(translate(batch.STALE, self.locale), parent=self)
                return
            note = plan.col.get_note(nid)
            card = next(iter(note.cards()), None)
            _aqt.dialogs.open("Browser", _aqt.mw, card=card, search=(f"nid:{nid}",))
        except Exception:
            _LOG.exception("Не удалось открыть заметку %s в Anki Browser.", nid)
            _utils.showWarning(label("reviewOpenFailed", self.locale), parent=self)

    def _review_mode(self, current: batch.Plan, action: str, args: dict[str, Any]) -> str:
        if current.state == "scanning":
            raise ValueError(batch.STALE)
        expected = {
            "reviewEdit": ({"id", "note"}, False),
            "reviewPage": ({"id", "after", "category"}, False),
            "reviewApply": ({"id", "actions", "confirmed"}, True),
        }
        entry = expected.get(action)
        if entry is None:
            raise ValueError(batch.STALE)
        keys, confirmed = entry
        if set(args) != keys or (confirmed and args.get("confirmed") is not True):
            raise ValueError(batch.STALE)
        if action == "reviewEdit":
            resolution.row_for(current, args["note"])
        return action

    @staticmethod
    def _fill_allowed(current: batch.Plan, action: str, args: dict[str, Any]) -> bool:
        return (
            action == "fill"
            and set(args) == {"id", "confirmed"}
            and args["confirmed"] is True
            and current.valid
        )

    def _batch(self, rid: int, action: str, args: dict[str, Any]) -> Any:
        if self._busy("mutation") or self._plan_busy():
            raise ValueError(_WAIT)
        if action == "scan" and not args:
            self._forget()
            plan = batch.Plan(_aqt.mw.col, self.config.frequency, _note_types(discover=False))
            self.plan = plan
            self._start(rid, "scan", lambda op: self._scan(plan, op))
            return None
        current = self.plan
        if not current or args.get("id") != current.id:
            raise ValueError(batch.STALE)
        if action.startswith("review"):
            mode = self._review_mode(current, action, args)
            if mode == "reviewEdit":
                _qt.QTimer.singleShot(0, partial(self._edit_note, current, args["note"]))
                return {"ok": True, "value": None}
            self._start(
                rid,
                "reviewPage" if mode == "reviewPage" else "fill",
                lambda op: self._review(current, args, op),
            )
            return None
        if action == "batchPage" and args.keys() <= {"id", "after", "limit"}:
            return {"ok": True, "value": current.page(args.get("after", 0), args.get("limit", 50))}
        if not self._fill_allowed(current, action, args):
            raise ValueError(batch.STALE)
        current.valid = False
        self._start(rid, "fill", lambda op: self._fill(current, op))
        return None

    def _localized(self, reply: dict[str, Any]) -> dict[str, Any]:
        """Перевести копию ответа: исходный остаётся резервом при сбое проекции."""
        try:
            return localize(deepcopy(reply), self.locale)
        except Exception:
            _LOG.exception("Не удалось перевести ответ окна конфигурации.")
            return reply

    def _local(self, action: str, args: dict[str, Any]) -> Any:
        match action:
            case "initialize":
                self.ready = True
                default = default_config().to_mapping()
                return {
                    "config": self.config.to_mapping(),
                    "defaults": default,
                    "profile": asdict(Profile()),
                    "dark": bool(_theme.theme_manager.night_mode),
                    "version": __version__,
                    "directory": str(self.path),
                }
            case "saveConfig":
                return self._save_config(args)
            case "segment":
                return segmentation(args.get("reading"))
            case "claimCheck":
                return self.config.dictionaries.check_for_updates and self.claim_check()
            case "canPreview":
                return import_module("aqt.sound").av_player.current_player is None
            case "audioFile" | "copyText" | "saveText" | "openUrl" | "openCache" | "openDirectory":
                return self._local_ui(action, args)
            case "importDecision":
                return self._confirm_import(args)
            case "cancel":
                return self._cancel_job(args)
            case "close":
                _qt.QTimer.singleShot(0, lambda: self.done(0) if self.alive else None)
                return None
            case _:
                raise ValueError("Неизвестная операция.")

    def _local_ui(self, action: str, args: dict[str, Any]) -> Any:
        match action:
            case "audioFile":
                return self._pick_audio_file(args)
            case "copyText":
                return self._copy_text(args)
            case "saveText":
                return self._save_text(args)
            case "openUrl":
                return self._open_url(args)
            case "openCache":
                return self._open_cache()
            case "openDirectory":
                return self._open_directory()
            case _:
                raise ValueError("Неизвестная операция.")

    def _pick_audio_file(self, args: dict[str, Any]) -> str:
        if args.get("model") is True:
            title = label("spPickModelFile", self.locale)
            return _qt.QFileDialog.getOpenFileName(self, title, "", "*.aivmx")[0]
        return _qt.QFileDialog.getOpenFileName(self, label("spPickEngineFile", self.locale))[0]

    @staticmethod
    def _copy_text(args: dict[str, Any]) -> None:
        _qt.QApplication.clipboard().setText(_bounded_text(args.get("text"), "копирования"))

    def _save_text(self, args: dict[str, Any]) -> str | None:
        text = _bounded_text(args.get("text"), "сохранения")
        name = args.get("name", "license.txt")
        if not isinstance(name, str):
            raise ValueError("Недопустимый текст для сохранения.")
        title = label("spSaveTextTitle", self.locale)
        path, _ = _qt.QFileDialog.getSaveFileName(
            self,
            title,
            Path(name).name or "license.txt",
            label("spLicenseFile", self.locale),
        )
        if not path:
            return None
        target = Path(path)
        if target.suffix.lower() != ".txt":
            target = target.with_name(target.name + ".txt")
            if target.exists() and not self._confirm_overwrite(title, target.name):
                return None
        target.write_text(text, encoding="utf-8")
        return str(target)

    def _confirm_overwrite(self, title: str, name: str) -> bool:
        box = _qt.QMessageBox
        answer = box.question(
            self,
            title,
            f"{label('spOverwriteText', self.locale)}\n{name}",
            box.StandardButton.Yes | box.StandardButton.No,
            box.StandardButton.No,
        )
        return answer == box.StandardButton.Yes

    @staticmethod
    def _open_url(args: dict[str, Any]) -> None:
        url = args.get("url")
        parts = urlsplit(url) if isinstance(url, str) and len(url) <= 2048 else None
        if parts is None or parts.scheme != "https" or not parts.netloc:
            raise ValueError("Недопустимая ссылка.")
        if not _qt.QDesktopServices.openUrl(_qt.QUrl(url)):
            raise ValueError("Не удалось открыть ссылку.")

    @staticmethod
    def _open_cache() -> None:
        if not _qt.QDesktopServices.openUrl(_qt.QUrl.fromLocalFile(str(cache.directory()))):
            raise ValueError("Не удалось открыть каталог кэша.")

    def _open_directory(self) -> None:
        if not self.path.is_dir():
            raise ValueError("Каталог появится после установки словаря.")
        if not _qt.QDesktopServices.openUrl(_qt.QUrl.fromLocalFile(str(self.path))):
            raise ValueError("Не удалось открыть каталог словарей.")

    def _save_config(self, args: dict[str, Any]) -> dict[str, Any]:
        if self._plan_busy():
            raise ValueError(_WAIT)
        data = args.get("config")
        if not isinstance(data, dict):
            raise ValueError("Не переданы параметры конфигурации.")
        config = Config.from_mapping(data)
        _validate_rules(self.config, config)
        if config.dictionaries.data_dir != self.config.dictionaries.data_dir:
            raise ValueError("Каталог словарей нельзя менять из черновика оформления.")
        manager = _aqt.mw.addonManager
        # DownloaderInstaller включает progress до фонового чтения meta.json.
        if _aqt.mw.progress.busy():
            raise ValueError(_WAIT)
        manager.writeConfig(self.addon, config.to_mapping())
        confirmed = Config.from_mapping(manager.getConfig(self.addon) or {})
        if confirmed != config:
            raise ValueError("Anki не подтвердила сохранение параметров.")
        if self.config.frequency != confirmed.frequency:
            self._forget()
        self.config = confirmed
        return confirmed.to_mapping()

    def _confirm_import(self, args: dict[str, Any]) -> None:
        rid, answer = args.get("id"), args.get("confirmed")
        pending = self.import_confirmation
        if type(rid) is not int or type(answer) is not bool:
            raise ValueError("Недопустимое подтверждение импорта.")
        if pending is None or pending[0] != rid or pending[1] is not args.get("origin", False):
            raise ValueError("Нет ожидающего подтверждения импорта.")
        self._dismiss_import(answer)

    def _cancel_job(self, args: dict[str, Any]) -> None:
        rid = args.get("id")
        if type(rid) is not int:
            raise ValueError("Недопустимый идентификатор отмены.")
        if item := self.jobs.get(rid):
            item[1].set()
            trace = active_trace.get()
            if trace:
                trace.event("bridge", "cancel", source="anki", window=self.window_id, rid=rid)
            if self.import_confirmation is not None and self.import_confirmation[0] == rid:
                self._dismiss_import()
            if item[0] in _EDITOR_JOBS and self.pending_fill == rid:
                self.pending_fill = None
                failed: Future[Any] = Future()
                failed.set_exception(
                    DictionaryError(ErrorKind.CANCELLED, "Словарная операция отменена.")
                )
                self._finish(rid, item[1], trace, failed)

    def _plan_busy(self) -> bool:
        return any(group in _PLAN_JOBS or group == "bulkAudio" for group, _ in self.jobs.values())

    def _busy(self, group: str) -> bool:
        return any(current == group for current, _ in self.jobs.values())

    def _progress_callback(self, rid: int) -> Callable[[Progress], None]:
        taskman = _aqt.mw.taskman
        last_report = 0.0

        def progress(event: Progress) -> None:
            nonlocal last_report
            now = monotonic()
            if now - last_report >= 0.1 or event.completed == event.total:
                last_report = now
                taskman.run_on_main(lambda: self._send("progress", {"id": rid, **asdict(event)}))

        return progress

    def _start(
        self,
        rid: int,
        group: str,
        execute: Callable[[Operation], Any],
        cancelled: Event | None = None,
    ) -> None:
        # Частые запросы чтения применяются на странице только при совпадении их номера.
        if group in {"mutation", "updates"} and self._busy(group):
            raise ValueError(_WAIT)
        if group == "mutation":
            if self._plan_busy():
                raise ValueError(_WAIT)
            self._forget()
        cancelled = cancelled or Event()
        self.jobs[rid] = (group, cancelled)
        trace = active_trace.get()
        if trace:
            trace.event(
                "bridge", "start", source="anki", window=self.window_id, rid=rid, group=group
            )
        try:
            self._submit(rid, execute, cancelled, trace)
        except Exception:
            self.jobs.pop(rid)
            if group in _EDITOR_JOBS:
                if self.pending_fill == rid:
                    self.pending_fill = None
                self._unblock_windows()
            if trace:
                trace.event(
                    "bridge",
                    "finish",
                    "submit_error",
                    source="anki",
                    window=self.window_id,
                    rid=rid,
                )
            raise

    @staticmethod
    def _note_editors() -> list[Any]:
        editors: list[Any] = []
        try:
            dialogs = getattr(_aqt, "dialogs", None)
            get_instance = getattr(dialogs, "getInstance", None)
            if not callable(get_instance):
                return editors
            for name in ("Browser", "NewEditCurrent", "EditCurrent"):
                editor = getattr(get_instance(name), "editor", None)
                if editor is not None and all(editor is not seen for seen in editors):
                    editors.append(editor)
        except Exception:
            return editors
        return editors

    def _block_windows(self) -> None:
        # Смена windowModality у видимого окна не обновляет модальный стек Qt,
        # поэтому остальные окна закрываются на время записи явно.
        ancestors = {self}
        parent = self.parentWidget()
        while parent is not None:
            ancestors.add(parent)
            parent = parent.parentWidget()
        for window in _qt.QApplication.topLevelWidgets():
            if window in ancestors or not window.isVisible() or not window.isEnabled():
                continue
            owner = window
            while owner is not None and owner is not self:
                owner = owner.parentWidget()
            if owner is self:
                continue
            window.setEnabled(False)
            self.blocked_windows.append(window)

    def _unblock_windows(self) -> None:
        windows, self.blocked_windows = self.blocked_windows, []
        for window in windows:
            with suppress(RuntimeError):
                window.setEnabled(True)

    @staticmethod
    def _editor_has_note(editor: Any) -> bool:
        return editor is not None and (
            getattr(editor, "note", None) is not None or getattr(editor, "nid", None) is not None
        )

    def _resume_fill(
        self,
        rid: int,
        run: Callable[[], None],
        cancelled: Event,
        trace: Trace | None,
    ) -> None:
        if self.pending_fill != rid:
            return
        if cancelled.is_set() or rid not in self.jobs:
            self.pending_fill = None
            self._unblock_windows()
            return
        self.pending_fill = None
        if self.jobs[rid][0] not in ("fill", "exportAudio"):
            self._unblock_windows()
        try:
            run()
        except Exception as error:
            failed: Future[Any] = Future()
            failed.set_exception(error)
            self._finish(rid, cancelled, trace, failed)

    def _submit_fill(
        self,
        rid: int,
        editors: list[Any],
        run: Callable[[], None],
        cancelled: Event,
        trace: Trace | None,
    ) -> None:
        waiting = set(range(len(editors)))

        def resume(index: int) -> Callable[[], None]:
            def saved() -> None:
                if self.pending_fill != rid or index not in waiting:
                    return
                waiting.remove(index)
                if not waiting:
                    self._resume_fill(rid, run, cancelled, trace)

            return saved

        try:
            self.pending_fill = rid
            for index, editor in enumerate(editors):
                editor.call_after_note_saved(resume(index))
        except Exception:
            if self.pending_fill == rid:
                self.pending_fill = None
            _LOG.exception("Не удалось сохранить правки редактора перед записью.")
            raise

    def _submit(
        self, rid: int, execute: Callable[[Operation], Any], cancelled: Event, trace: Trace | None
    ) -> None:
        taskman = _aqt.mw.taskman
        progress = self._progress_callback(rid)
        request = f"{self.window_id}/{rid}" if trace else ""
        group = self.jobs[rid][0]

        def work() -> Any:
            with (
                lifetime.use(cancelled) as allowed,
                trace_operation("bridge", "worker", request, source="anki"),
            ):
                if not allowed:
                    return None
                return execute(Operation(progress, cancelled.is_set))

        def run() -> None:
            taskman.run_in_background(
                partial(copy_context().run, work),
                partial(self._finish, rid, cancelled, trace),
                uses_collection=group in {"fill", "reviewPage", "noteTypes", "decks"},
            )

        if group not in _EDITOR_JOBS:
            run()
            return
        # Перед записью и новым сканированием незавершённые правки открытых редакторов
        # ложатся в коллекцию раньше чтения, а ввод в другие окна закрыт на это время.
        editors = [editor for editor in self._note_editors() if self._editor_has_note(editor)]
        if not editors and group in {"reviewPage", "bulkAudio"}:
            run()
            return
        self._block_windows()
        if editors:
            self._submit_fill(rid, editors, run, cancelled, trace)
        else:
            if group == "scan":
                self._unblock_windows()
            run()

    def _reload_note_editors(self) -> None:
        # Новый редактор Anki не перечитывает заметку по operation_did_execute.
        for editor in self._note_editors():
            reload_note = getattr(editor, "reload_note", None)
            if callable(reload_note) and self._editor_has_note(editor):
                try:
                    reload_note()
                except Exception:
                    _LOG.exception(
                        "Не удалось перечитать заметку %s в редакторе %s.",
                        getattr(getattr(editor, "note", None), "id", None)
                        or getattr(editor, "nid", None),
                        type(editor).__name__,
                    )

    def _finish_job(self, rid: int, task: Future[Any]) -> None:
        job = self.jobs.pop(rid, None)
        if getattr(self, "pending_fill", None) == rid:
            self.pending_fill = None
        try:
            if job and job[0] == "exportAudio":
                self._apply_audio_changes(self.audio_work)
            elif job and job[0] in _PLAN_JOBS and self.plan:
                plan = self.plan
                if plan.changes is not None and _aqt.mw.col is plan.col:
                    import_module("aqt.operations").on_op_finished(_aqt.mw, plan.changes, None)
                    plan.changes = None
                    self._reload_note_editors()
                if not self.alive or (job[0] == "scan" and task.exception()):
                    self._forget()
        finally:
            if job and job[0] in _EDITOR_JOBS:
                self._unblock_windows()

    def _apply_audio_changes(self, work: Any) -> None:
        if work.changes is None or _aqt.mw.col is not work.col:
            return
        import_module("aqt.operations").on_op_finished(_aqt.mw, work.changes, None)
        self._reload_note_editors()

    def _finish(self, rid: int, cancelled: Event, trace: Trace | None, task: Future[Any]) -> None:
        self._finish_job(rid, task)
        if lifetime.stopped.is_set():
            if trace:
                trace.event(
                    "bridge",
                    "finish",
                    "stopped",
                    source="anki",
                    window=self.window_id,
                    rid=rid,
                    cancelled=cancelled.is_set(),
                )
            return
        try:
            reply = {"ok": True, "value": task.result()}
        except Exception as error:
            reply = _failure(error)
        if trace:
            trace.event(
                "bridge",
                "finish",
                "reply" if self.alive else "closed",
                source="anki",
                window=self.window_id,
                rid=rid,
                cancelled=cancelled.is_set(),
                ok=reply["ok"],
            )
        self._send("reply", {"id": rid, **self._localized(reply)})

    def _dismiss_import(self, answer: bool = False) -> None:
        if self.import_confirmation is not None:
            _, _, pending = self.import_confirmation
            self.import_confirmation = None
            pending.set_result(answer)

    def _import(self, rid: int, path: Path, identifier: str | None, operation: Operation) -> Any:
        def confirm(source: str, *, origin: bool = False) -> bool:
            pending: Future[bool] = Future()

            def ask() -> None:
                if not self.alive or (operation.cancelled and operation.cancelled()):
                    pending.set_result(False)
                    return
                self.import_confirmation = rid, origin, pending
                try:
                    self._send("confirmImport", {"id": rid, "source": source, "origin": origin})
                except Exception as error:
                    self.import_confirmation = None
                    pending.set_exception(error)

            _aqt.mw.taskman.run_on_main(ask)
            return _answer(pending, operation)

        result = self.model.service.import_archive(
            path,
            source_id=identifier,
            confirm_replace=confirm,
            confirm_origin=lambda: confirm(path.name, origin=True),
            operation=operation,
        )
        self.model.invalidate_entries()
        return asdict(result)
