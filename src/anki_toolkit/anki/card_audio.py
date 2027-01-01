"""Озвучивание подтверждённых подстановок через очередь Toolkit и AV Anki."""

from __future__ import annotations

import json
import logging
import re
import sys
import time
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from html import escape, unescape
from importlib import import_module, invalidate_caches
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from anki_toolkit.audio.executor import DaemonExecutor
from anki_toolkit.audio.transport import AUDIO_REASONS, AudioError
from anki_toolkit.core.config import Config
from anki_toolkit.core.speech import AUDIO_TEXT_LIMIT
from anki_toolkit.modules.pitch_accent.reading import parse_request

from .lifetime import lifetime
from .localization import host_locale, label

if TYPE_CHECKING:
    from anki_toolkit.audio.generation import GenerationQueue, Operation, Recording

_LOG = logging.getLogger(__name__)
# Ограничение длины сырого кандидата в квадратных скобках для линейного разбора;
# допустимый текст записи по-прежнему ограничен AUDIO_TEXT_LIMIT.
_MAX_BRACKET_SOURCE = 1800
REQUEST = re.compile(
    r"(?<![\w*{,\[])"
    rf"(?:[ぁ-ゖァ-ヺーゝゞヽヾｦ-ﾟ]{{0,{AUDIO_TEXT_LIMIT}}}"
    rf"\{{[^{{}}<>\[\]]{{1,{AUDIO_TEXT_LIMIT}}}\}}"
    rf"|\[(?!sound:|anki:|type:)[^<>{{}}\[\]]{{1,{_MAX_BRACKET_SOURCE}}}\]"
    r")_audio(?!\w)"
)
_MARK = re.compile(r'<span data-atk-pitch-field="@(audio|front)">([^<]*)</span>')
_MEDIA = re.compile(r"\[anki:play:([qa]):(\d+)\]")
_PREFIX = "atk-audio:"
_LABEL = "audio."
_IDLE_MS = 90_000
# Отдельные сроки ожидания WebView для обнаружения кнопок и окончательной
# проверки после готовности записи; подготовка записи в них не входит.
_VISIBILITY_WAIT_MS = 2000
_BUTTON_POLL_MS = 50
_DISCOVERY_ATTEMPTS = _VISIBILITY_WAIT_MS // _BUTTON_POLL_MS
_SESSION_CLOSE_TIMEOUT = 8.0


def _error_code(exc: Exception) -> str:
    if isinstance(exc, AudioError):
        return exc.reason or exc.kind
    return "psutil" if isinstance(exc, ImportError) else "generation"


def parse(raw: str) -> tuple[str, str] | None:
    value = unescape(raw.removesuffix("_audio"))
    if any(c in value for c in "<>\0"):
        return None
    if value.startswith("["):
        if not value.endswith("]") or value.startswith(("[sound:", "[anki:", "[type:")):
            return None
        text = value[1:-1]
        if "[" in text or "]" in text:
            return None
        return (text, "sentence") if text.strip() and len(text) <= AUDIO_TEXT_LIMIT else None
    try:
        if len(value) <= AUDIO_TEXT_LIMIT and parse_request(value).mode in ("single", "auto"):
            return value, "word"
    except ValueError:
        pass
    return None


@dataclass(eq=False)
class Button:
    request: tuple[str, str]
    front: bool
    before: int
    key: str = field(default_factory=lambda: uuid4().hex)
    active: bool = True
    state: str = "waiting"
    operation: Operation | None = None
    task: Future | None = None
    recording: Recording | None = None
    error: str = ""
    played: bool = False
    confirmed: bool = False
    dom: bool = True
    show: Any = None

    def cancel(self) -> None:
        self.active = False
        if self.operation:
            self.operation.cancel()
        if self.show is not None:
            self.show.update(self, "cancelled")

    def title(self) -> str:
        locale = host_locale()
        text = label(_LABEL + self.state, locale)
        if self.error:
            reasons = {
                "voice": "voice",
                "psutil": "psutil",
                "dictionary": "dictionary",
                "accent": "pronunciation",
                "reading": "pronunciation",
                "contour": "pronunciation",
                "variant": "pronunciation",
                "input": "pronunciation",
                "engine": "engine",
                "model": "engine",
                "unavailable": "engine",
                "inference": "engine",
                "tool": "processing",
                "processing": "processing",
                "measurement": "processing",
                "wav": "processing",
                "signal": "processing",
                "duration": "processing",
                "cache": "cache",
                "full": "queue",
            }
            reason = (
                self.error
                if self.error in AUDIO_REASONS
                else _LABEL + reasons.get(self.error, "failure")
            )
            return label("audio.errorTitle", locale).format(
                reason=label(reason, locale).rstrip(".。"), text=text
            )
        if self.recording and self.request[1] == "word":
            automatic = self.recording.identity.get("automatic")
            if automatic != "":
                text += " · " + label(
                    _LABEL + (automatic if automatic in ("reading", "accent") else "unknown"),
                    locale,
                )
        return text

    def html(self, hidden: bool = False) -> str:
        if hidden:
            return f'<span data-atk-audio="{self.key}"></span>'
        title = escape(self.title())
        icon = (
            '<svg class="playImage" viewBox="0 0 64 64" version="1.1" width="40" '
            'height="40" aria-hidden="true">'
            '<circle cx="32" cy="32" r="29" fill="#fff" stroke="#414141"/>'
            '<path d="M56.502,32.301l-37.502,20.101l0.329,-40.804l37.173,20.703Z" fill="#414141"/>'
            "</svg>"
        )
        icon = (
            f"<template>{icon}</template>"
            if self.state != "ready"
            else icon + "<template></template>"
        )
        return (
            f'<button type="button" class="replay-button atk-audio" data-atk-audio="{self.key}" '
            f'data-state="{self.state}" title="{title}" aria-label="{title}" '
            f'aria-disabled="{str(self.state not in ("ready", "error")).lower()}">'
            f"{icon}</button>"
        )


def positions(marked: str, answer: bool) -> list[Button]:
    buttons = []
    before = {"a": 0, "q": 0}
    start = 0
    for match in _MARK.finditer(marked):
        for media in _MEDIA.finditer(marked, start, match.start()):
            before[media[1]] = int(media[2]) + 1
        request = parse(unescape(match[2]))
        if request is None:
            return []
        front = match[1] == "front"
        buttons.append(Button(request, front, before["a" if answer and not front else "q"]))
        start = match.end()
    return buttons


def load_psutil(packages: Path) -> None:
    vendor = Path(__file__).resolve().parents[2]
    sys.path[:0] = [str(packages), str(vendor)]
    try:
        invalidate_caches()
        import_module("psutil")
    finally:
        sys.path.remove(str(packages))
        sys.path.remove(str(vendor))


def _shutdown_audio_stops() -> None:
    generation = sys.modules.get("anki_toolkit.audio.generation")
    if generation is not None and not generation.shutdown_stops(_SESSION_CLOSE_TIMEOUT):
        _LOG.error("Не удалось дождаться остановки движка перед выходом.")


class Session:
    """Создание и закрытие очередей выполняются последовательно вне Qt."""

    def __init__(self, packages: Path) -> None:
        self.packages = packages
        self.worker = DaemonExecutor()
        self.queues: list[GenerationQueue] = []
        self.closing: list[GenerationQueue] = []
        self.retired: list[GenerationQueue] = []
        self.engines: set[str] = set()
        self.stack = ExitStack()
        self.cancel_event = Event()
        self.engine_config: Any = None

    def submit(self, button: Button, config: Config) -> None:
        if not button.active or lifetime.stopped.is_set():
            return
        if not self.queues:
            self.cancel_event = Event()
            if not self.stack.enter_context(lifetime.use(self.cancel_event)):
                return
            load_psutil(self.packages)
        from anki_toolkit.audio.generation import GenerationQueue, Request

        queue = next((q for q in self.queues if q.config == config), None)
        if queue is None:
            queue = GenerationQueue(config, engines=self.engines, cancel=self.cancel_event)
            self.queues.append(queue)
            if not config.audio.endpoint:
                self.engine_config = config.audio
        button.operation = queue.submit(Request(*button.request))
        if not button.active:
            button.operation.cancel()

    def _stop_engines(self, deadline: float | None = None) -> Exception | None:
        if not self.engines or self.engine_config is None:
            return None
        from anki_toolkit.audio.generation import stop_engines

        if deadline is None:
            remaining = None
        else:
            remaining = max(0.0, deadline - time.monotonic())
            if remaining <= 0.0:
                return AudioError("busy", "Не удалось остановить движок вовремя")
        try:
            stop_engines(self.engine_config, self.engines, timeout=remaining)
        except Exception as exc:
            return exc
        self.engines.clear()
        return None

    def close(
        self,
        *,
        timeout: float | None = _SESSION_CLOSE_TIMEOUT,
        keep_pins: bool = False,
    ) -> None:
        deadline = None if timeout is None else time.monotonic() + timeout
        queues = [*self.queues, *self.closing]
        self.queues = []
        self.closing = []
        self.cancel_event.set()
        errors = self._cancel_queues(queues)
        remaining = []
        for queue in queues:
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            try:
                queue.close(cancel=True, timeout=left, keep_pins=keep_pins)
            except Exception as exc:
                errors.append(exc)
                remaining.append(queue)
            else:
                if keep_pins:
                    self.retired.append(queue)
        self.closing = remaining
        if remaining:
            raise AudioError("busy", "Очередь ещё завершает работу") from errors[0]
        engine_error = self._stop_engines(deadline)
        if engine_error is not None:
            errors.append(engine_error)
        if errors:
            raise AudioError("busy", "Не удалось освободить ресурсы озвучивания") from errors[0]
        self.engine_config = None
        self.stack.close()

    @staticmethod
    def _cancel_queues(queues: list[GenerationQueue]) -> list[Exception]:
        errors: list[Exception] = []
        for queue in queues:
            try:
                queue.cancel()
            except Exception as exc:
                errors.append(exc)
        return errors


@dataclass
class Show:
    card: Any
    answer: bool
    web: Any
    buttons: list[Button]
    host: Any = None
    config: Config | None = None
    visible: list[Button] = field(default_factory=list)
    repeated: bool = False
    expire_scheduled: bool = False

    def tags(self, native: list[Any], positions: list[int] | None = None) -> list[Any]:
        result = native.copy()
        for button in reversed(self.buttons):
            if not button.front:
                index = button.before
                if positions is not None:
                    index = positions[min(index, len(positions) - 1)]
                result.insert(index, button)
        return result

    def update(self, button: Button, state: str, *, force: bool = False) -> None:
        if button.state == state and not force:
            return
        button.state = state
        title = json.dumps(button.title())
        self.web.eval(
            f"""(() => {{
              const b = document.querySelector('[data-atk-audio="{button.key}"]');
              if (!b) return;
              b.dataset.state = '{state}';
              if (b.dataset.state === 'cancelled') {{
                b.remove();
                return;
              }}
              const slot = b.querySelector('template');
              if (slot) {{
                const icon = b.querySelector('svg.playImage') || slot.content.firstElementChild;
                if (icon) (b.dataset.state === 'ready' ? b : slot.content).append(icon);
              }}
              b.title = {title};
              b.setAttribute('aria-label', b.title);
              b.setAttribute('aria-disabled', String(!['ready','error'].includes(b.dataset.state)));
            }})()"""
        )


class Playback:
    """Место в штатной очереди до получения файла. Звук воспроизводит сам Anki."""

    def __init__(self, av: Any, valid: Callable[[Button], bool] | None = None) -> None:
        self.av = av
        self.valid = valid or (lambda _button: True)
        self.waiting: Button | None = None
        self.done: Callable | None = None
        self.playing: Button | None = None
        self.started = False
        self.handed = False
        self._busy = False
        self._deferred: list[tuple[Button, Callable]] = []

    def rank_for_tag(self, tag: Any) -> int | None:
        return 0 if isinstance(tag, Button) else None

    def play(self, tag: Button, on_done: Callable) -> None:
        if self._busy:
            self._deferred.append((tag, on_done))
            return
        self.waiting = tag
        self.done = on_done
        self._drain(self._advance_once)

    def advance(self) -> None:
        if self._busy:
            return
        self._drain(self._advance_once)

    def _drain(self, action: Callable[[], None]) -> None:
        self._busy = True
        try:
            action()
            while self._deferred:
                self.waiting, self.done = self._deferred.pop(0)
                self._advance_once()
        finally:
            self._busy = False

    def _advance_once(self) -> None:
        button = self.waiting
        if not button:
            return
        if button.active and self.valid(button):
            if button.recording:
                button.played = True
                self.playing = button
                self.started = False
                self.handed = False
                self.av.insert_file(str(button.recording.path))
            elif not button.error:
                return
        elif button.active:
            button.cancel()
        self._stop_once()

    def stop(self) -> None:
        if self._busy:
            self._stop_once()
            return
        self._drain(self._stop_once)

    def _stop_once(self) -> None:
        self.waiting = None
        done, self.done = self.done, None
        if done:
            done()

    def toggle_pause(self) -> None:
        # Пауза остаётся у штатного проигрывателя Anki.
        pass

    def seek_relative(self, _seconds: int) -> None:
        # Перемотка остаётся у штатного проигрывателя Anki.
        pass

    def shutdown(self) -> None:
        self.stop()


class CardAudio:
    def __init__(self, packages: Path, av: Any, timer: Any) -> None:
        self.session = Session(packages)
        self.player = Playback(av, self._can_play)
        self.timer = timer
        self.idle = timer()
        self.idle.setSingleShot(True)
        self.idle.timeout.connect(self.release)
        self.enabled: Callable[[], bool] = lambda: True
        self.shows: dict[Any, Show] = {}
        self.layouts: set[Any] = set()
        self.reviewer: Any = None
        self.history: dict[Any, Show] = {}
        self._closing = False
        self._shutdown_pending = False
        self._stop_requested = False
        self._close_future: Future | None = None
        self._worker_closed = False

    def _host_card(self, host: Any) -> Any:
        if host in self.layouts:
            return getattr(host, "rendered_card", None)
        if hasattr(host, "_web"):
            card = getattr(host, "card", None)
            return card() if callable(card) else None
        if hasattr(host, "web"):
            return getattr(host, "card", None)
        return None

    def _show_current(self, show: Show) -> bool:
        if show.host is None:
            return True
        if self.shows.get(show.host) is not show:
            return False
        return self._host_card(show.host) is show.card

    def _invalidate(self, show: Show, *, advance: bool = True) -> None:
        if show.host is not None and self.shows.get(show.host) is show:
            self.shows.pop(show.host, None)
        for button in show.buttons:
            button.cancel()
        if advance and self.player.waiting in show.buttons:
            self.player.advance()

    def _can_play(self, button: Button) -> bool:
        show = button.show
        if show is None:
            return button.active
        if not self._show_current(show):
            self._invalidate(show, advance=False)
            return False
        return button.active

    def layout(self, host: Any) -> None:
        self.layouts.add(host)
        host.finished.connect(lambda _: self.leave(host))

    def leave(self, host: Any) -> None:
        self.layouts.discard(host)
        self.history.pop(host, None)
        self.clear(host)
        if not self.shows:
            self.idle.start(_IDLE_MS)

    def clear(self, host: Any) -> None:
        old = self.shows.pop(host, None)
        if old:
            for button in old.buttons:
                button.cancel()
            if self.player.waiting in old.buttons:
                self.player.advance()

    def close(self) -> None:
        self.idle.stop()
        self._closing = True
        self._request_native_stop()
        while self.shows:
            host = next(iter(self.shows))
            self.clear(host)
        self.layouts.clear()
        self.history.clear()
        if not self.player.playing:
            self.release()

    def open(self) -> None:
        self._closing = False
        self._shutdown_pending = False
        players = getattr(self.player.av, "players", None)
        if isinstance(players, list) and self.player not in players:
            players.append(self.player)

    def _request_native_stop(self) -> None:
        button = self.player.playing
        if not button or self._stop_requested:
            return
        self._stop_requested = True
        try:
            self.player.av.stop_and_clear_queue()
        except Exception:
            self._stop_requested = False
            _LOG.exception("Не удалось остановить нативное воспроизведение.")
            return
        if self.player.playing is button and not self.player.handed:
            # Очередь Anki очищена синхронно, и файл ещё не передан исполнителю.
            self._finish_playback(button, update_ui=False)

    def _finish_playback(self, button: Button, *, update_ui: bool = True) -> None:
        if self.player.playing is not button:
            return
        self.player.playing = None
        self.player.started = False
        self.player.handed = False
        self._stop_requested = False
        if update_ui:
            for show in self.shows.copy().values():
                if button in show.visible:
                    if self._show_current(show):
                        show.update(button, "ready")
                    else:
                        self._invalidate(show)
        if self._closing or self._shutdown_pending or (not self.shows and not self.idle.isActive()):
            self.release()

    def _close_session(
        self, *, keep_pins: bool = False, timeout: float | None = _SESSION_CLOSE_TIMEOUT
    ) -> bool:
        try:
            self.session.close(timeout=timeout, keep_pins=keep_pins)
            return True
        except Exception:
            _LOG.exception("Не удалось освободить ресурсы озвучивания.")
            return False

    def _stop_worker(self) -> None:
        if self._worker_closed:
            return
        self._worker_closed = True
        self.session.worker.shutdown(wait=False)

    def _session_closed(self, future: Future) -> None:
        if future.cancelled() or future.exception() is not None:
            return
        if not future.result():
            return
        if self._shutdown_pending:
            self._stop_worker()

    def _submit_close(
        self, *, keep_pins: bool = False, timeout: float | None = _SESSION_CLOSE_TIMEOUT
    ) -> Future:
        future = self.session.worker.submit(
            self._close_session, keep_pins=keep_pins, timeout=timeout
        )
        future.add_done_callback(self._session_closed)
        self._close_future = future
        return future

    def release(self) -> None:
        if self.player.playing or self._worker_closed:
            return
        if self._close_future is not None and not self._close_future.done():
            return
        self._submit_close()

    def shutdown(self) -> bool:
        if self.player.playing and self.player.handed:
            return False
        self._shutdown_pending = True
        if not self._closing:
            self.close()
        self.release()
        return True

    def quit(self) -> None:
        self._shutdown_pending = True
        self.close()
        keep_pins = self.player.playing is not None
        deadline = time.monotonic() + _SESSION_CLOSE_TIMEOUT
        attempts = 0
        try:
            while (remaining := deadline - time.monotonic()) > 0:
                future = self._close_future
                if future is None or future.done():
                    if self._worker_closed or attempts >= 2:
                        break
                    future = self._submit_close(keep_pins=keep_pins, timeout=remaining)
                    attempts += 1
                else:
                    attempts += 1
                try:
                    if future.result(timeout=remaining):
                        break
                except TimeoutError:
                    break
        except Exception:
            _LOG.exception("Не удалось завершить закрытие озвучивания.")
        finally:
            self._stop_worker()
            _shutdown_audio_stops()

    def begin(self, host: Any, card: Any, answer: bool, web: Any) -> Show:
        self.idle.stop()
        old = self.shows.get(host)
        if not old or old.card is not card or not answer:
            self.history.pop(host, None)
        elif not old.answer:
            self.history[host] = old
        self.clear(host)
        marked = getattr(card, "_atk_fields", {}).get(answer, ("", ""))[1]
        buttons = positions(marked, answer) if self.enabled() else []
        show = Show(card, answer, web, buttons, host=host)
        for button in show.buttons:
            button.show = show
        if old and old.card is card and old.answer == answer:
            show.repeated = (old.repeated or any(b.played for b in old.buttons)) and [
                b.request for b in old.buttons
            ] == [b.request for b in show.buttons]
        self.shows[host] = show
        return show

    def _invalidate_host(self, host: Any) -> None:
        old = self.shows.get(host)
        if old is not None:
            self._invalidate(old)

    def _layout_current(self, host: Any) -> Show | None:
        show = self.shows.get(host)
        if show and not self._show_current(show):
            self._invalidate(show)
            return None
        return show

    def _preview_current(self, host: Any, answer: bool) -> Show | None:
        card = host.card()
        if card is None:
            self._invalidate_host(host)
            return None
        if host not in self.shows:
            host.finished.connect(lambda _: self.leave(host))
        return self.begin(host, card, answer, host._web)

    def _reviewer_current(self, host: Any, answer: bool) -> Show | None:
        card = getattr(host, "card", None)
        if card is None:
            self._invalidate_host(host)
            return None
        self.reviewer = host
        return self.begin(host, card, answer, host.web)

    def current(self, host: Any, answer: bool) -> Show | None:
        if self._closing or self._shutdown_pending or lifetime.stopped.is_set():
            return None
        if host in self.layouts:
            return self._layout_current(host)
        if hasattr(host, "_web"):
            return self._preview_current(host, answer)
        if hasattr(host, "web"):
            return self._reviewer_current(host, answer)
        return None

    def ordered(self, show: Show, tags: list[Any], host: Any, answer: bool) -> None:
        # Anki передаёт сам список TemplateRenderOutput. Индексы ссылок должны сохраниться.
        output = show.card.render_output()
        if tags is output.question_av_tags:
            output.question_av_tags = tags.copy()
        if tags is output.answer_av_tags:
            output.answer_av_tags = tags.copy()
        if answer and getattr(host, "_show_both_sides", False):
            question = output.question_av_tags
            positions = [0]
            for tag in output.answer_av_tags:
                positions.append(positions[-1] + (tag not in question))
            ordered = question + show.tags(tags[len(question) :], positions)
            for button in reversed([b for b in show.buttons if b.front]):
                ordered.insert(button.before, button)
        else:
            ordered = show.tags(tags)
        tags[:] = ordered

    def autoplay(self, tags: list[Any], side: str, host: Any) -> None:
        if lifetime.stopped.is_set() or self._closing or self._shutdown_pending:
            return
        answer = side == "answer"
        show = self.current(host, answer)
        if not show or not show.buttons:
            return
        self._schedule_expire(show)
        if show.repeated or not show.card.autoplay():
            return
        self.ordered(show, tags, host, answer)

    def _schedule_expire(self, show: Show) -> None:
        if show.expire_scheduled:
            return
        show.expire_scheduled = True
        self.timer.singleShot(_VISIBILITY_WAIT_MS, lambda: self.expire(show))

    def expire(self, show: Show) -> None:
        if not self._show_current(show):
            self._invalidate(show)
            return
        pending = [button for button in show.buttons if button.active and not button.confirmed]
        if not pending:
            if self.player.waiting in show.buttons and not self.player.waiting.active:
                self.player.advance()
            return
        for button in pending:
            button.cancel()
        if self.player.waiting in pending or (
            self.player.waiting in show.buttons and not self.player.waiting.active
        ):
            self.player.advance()

    def preview(self, card: Any, answer: bool) -> None:
        for host in self.layouts:
            if getattr(host, "rendered_card", None) is card:
                self.begin(host, card, answer, host.preview_web)
                break

    def buttons(self, card: Any, context: str, marked: str, config: Config, path: Path) -> str:
        answer = context.endswith("Answer")
        host = next(
            (
                h
                for h, s in self.shows.items()
                if s.card is card and s.answer == answer and s.config is None
            ),
            None,
        )
        show = self.shows.get(host)
        if not show or not show.buttons:
            return _MARK.sub(lambda m: unescape(m[2]), marked)
        if not config.audio.enabled or not self._show_current(show):
            self._invalidate(show)
            return _MARK.sub(lambda m: unescape(m[2]), marked)
        show.config = replace(config, dictionaries=replace(config.dictionaries, data_dir=str(path)))
        buttons = iter(show.buttons)
        flag = import_module("anki.collection").Config.Bool.HIDE_AUDIO_PLAY_BUTTONS
        hidden = card.col.get_config_bool(flag)
        result = _MARK.sub(lambda _: next(buttons).html(hidden), marked)
        self._schedule_expire(show)
        self.timer.singleShot(0, lambda: self.inspect(show, _DISCOVERY_ATTEMPTS))
        return result

    def _show_active(self, show: Show) -> bool:
        if self.shows.get(show.host) is not show or not any(b.active for b in show.buttons):
            return False
        if not self._show_current(show):
            self._invalidate(show)
            return False
        return True

    @staticmethod
    def _key_sets(keys: Any) -> tuple[set[str], set[str]]:
        if isinstance(keys, dict) and isinstance(keys.get("present"), list):
            return set(keys["present"]), set(keys.get("visible") or [])
        if isinstance(keys, list):
            return set(keys), set(keys)
        return set(), set()

    def _discover(
        self,
        show: Show,
        button: Button,
        present: set[str],
        visible_keys: set[str],
    ) -> None:
        if not button.active:
            return
        if button.confirmed:
            if button.key in visible_keys:
                show.update(button, button.state, force=True)
            return
        if button.key in visible_keys:
            button.confirmed = True
            show.visible.append(button)
            self.start(show, button)
        elif button.key in present:
            button.cancel()
            if self.player.waiting is button:
                self.player.advance()

    def _visible(self, show: Show, attempts: int, keys: Any) -> None:
        if not self._show_active(show):
            return
        present, visible_keys = self._key_sets(keys)
        for button in show.buttons:
            self._discover(show, button, present, visible_keys)
        pending = [button for button in show.buttons if button.active and not button.confirmed]
        if pending and attempts:
            self.timer.singleShot(_BUTTON_POLL_MS, lambda: self.inspect(show, attempts - 1))
            return
        for button in pending:
            button.cancel()
        if self.player.waiting in pending or (
            self.player.waiting in show.buttons and not self.player.waiting.active
        ):
            self.player.advance()

    def inspect(self, show: Show, attempts: int) -> None:
        if not self._show_active(show):
            return

        selector = ", ".join(f'[data-atk-audio="{button.key}"]' for button in show.buttons)
        show.web.evalWithCallback(
            f"""(() => {{
              if (!document.querySelector('{selector}')) return null;
              const qa = document.getElementById('qa');
              const visibility = {{opacityProperty:true,visibilityProperty:true}};
              if (qa && !qa.checkVisibility(visibility)) return null;
              const present = [];
              const visible = [];
              for (const b of document.querySelectorAll('[data-atk-audio]')) {{
                if (!b.dataset.atkAudio) continue;
                present.push(b.dataset.atkAudio);
                if (!b.checkVisibility(visibility)) continue;
                visible.push(b.dataset.atkAudio);
              }}
              return {{present, visible}};
            }})()""",
            lambda keys: self._visible(show, attempts, keys),
        )

    def start(self, show: Show, button: Button) -> None:
        button.error = ""
        button.operation = None
        show.update(button, "waiting", force=True)
        assert show.config is not None
        button.task = self.session.worker.submit(self.session.submit, button, show.config)
        self.timer.singleShot(_BUTTON_POLL_MS, lambda: self.poll(show, button))

    def poll(self, show: Show, button: Button) -> None:
        if not button.active or lifetime.stopped.is_set():
            return
        if not self._show_current(show):
            self._invalidate(show)
            return
        try:
            if result := self.finished(button):
                self.confirm(show, button, result)
                return
            if button.operation and button.operation.state == "running":
                show.update(button, "generating")
        except Exception as exc:
            button.error = _error_code(exc)
            _LOG.warning("Ошибка озвучивания карточки (%s): %s", button.error, exc, exc_info=True)
            show.update(button, "error")
            if self.player.waiting is button:
                self.player.advance()
            return
        self.timer.singleShot(_BUTTON_POLL_MS, lambda: self.poll(show, button))

    def _confirm_active(self, show: Show, button: Button) -> bool:
        if not button.active or not button.confirmed or button.recording:
            return False
        if not self._show_current(show):
            self._invalidate(show)
            return False
        return True

    def _confirm_ready(
        self,
        show: Show,
        button: Button,
        result: Recording,
        visible: bool,
    ) -> None:
        if not self._confirm_active(show, button):
            return
        if visible:
            button.recording = result
            show.update(button, "ready", force=True)
        else:
            button.cancel()
        if self.player.waiting is button:
            self.player.advance()

    def _confirm_expired(self, show: Show, button: Button) -> None:
        if not self._confirm_active(show, button):
            return
        button.cancel()
        if self.player.waiting is button:
            self.player.advance()

    def confirm(self, show: Show, button: Button, result: Recording) -> None:
        if not button.dom:
            # Явный повтор вопроса на ответе без FrontSide.
            self._confirm_ready(show, button, result, True)
            return
        self.timer.singleShot(_VISIBILITY_WAIT_MS, lambda: self._confirm_expired(show, button))
        show.web.evalWithCallback(
            f"""document.querySelector('[data-atk-audio="{button.key}"]')
                ?.checkVisibility({{opacityProperty:true,visibilityProperty:true}})""",
            lambda visible: self._confirm_ready(show, button, result, visible),
        )

    def finished(self, button: Button) -> Recording | None:
        task = button.task
        if not task or not task.done():
            return None
        result = task.result()
        if result is not None:
            return result
        op = button.operation
        if op and op.state in ("success", "error", "cancelled"):
            button.task = self.session.worker.submit(op.result)
        return None

    def message(self, handled: tuple, message: str, host: Any) -> tuple:
        if not message.startswith(_PREFIX):
            return handled
        show = next((s for h, s in self.shows.items() if h is host), None)
        if not show or lifetime.stopped.is_set() or not self.enabled():
            return True, None
        if not self._show_current(show):
            self._invalidate(show)
            return True, None
        for button in show.visible:
            if not button.active or message != _PREFIX + button.key:
                continue
            if button.error:
                self.start(show, button)
            elif button.recording:
                if not self._show_current(show) or not self._can_play(button):
                    break
                self.player.av.play_tags([button])
            break
        return True, None

    def question_tags(self, host: Any, show: Show) -> list[Any]:
        front = [b for b in show.buttons if b.front and b.active]
        previous = self.history.get(host)
        if not front and previous and previous.visible:
            # Ответ может не содержать FrontSide. Повтор явно запрашивает показанный вопрос.
            show.config = show.config or previous.config
            for old in previous.visible:
                button = Button(
                    old.request,
                    True,
                    old.before,
                    confirmed=True,
                    dom=False,
                    show=show,
                )
                self.start(show, button)
                show.buttons.append(button)
                front.append(button)
        tags = show.card.question_av_tags().copy()
        for button in reversed(front):
            tags.insert(button.before, button)
        return tags

    def _replay_current(self, host: Any, show: Show) -> bool:
        if not self._show_current(show):
            self._invalidate(show)
            return False
        visible = host in self.history and bool(self.history[host].visible)
        return bool(show.buttons) or visible

    def replay(self, original: Callable, card: Any, question: bool) -> None:
        if not self.enabled():
            original(card, question)
            return
        for host, show in self.shows.copy().items():
            if show.card is not card or show.answer == question:
                continue
            if not self._replay_current(host, show):
                continue
            tags = show.tags(card.question_av_tags() if question else card.answer_av_tags())
            if not question and card.replay_question_audio_on_answer_side():
                tags = self.question_tags(host, show) + tags
            if not self._show_current(show):
                self._invalidate(show)
                continue
            self.player.av.play_tags(tags)
            return
        original(card, question)

    def will_play(self, tag: Any) -> None:
        button = self.player.playing
        if (
            button
            and button.recording
            and getattr(tag, "filename", None) == str(button.recording.path)
        ):
            self.player.handed = True

    def started(self, _player: Any, tag: Any) -> None:
        button = self.player.playing
        if (
            button
            and button.recording
            and getattr(tag, "filename", None) == str(button.recording.path)
        ):
            self.player.handed = True
            self.player.started = True
            for show in self.shows.values():
                if button in show.visible and self._show_current(show):
                    show.update(button, "playing")
        elif button and not self.player.started and not self.player.handed:
            # Начался другой нативный тег, а наш файл ещё не передан исполнителю.
            self._finish_playback(button, update_ui=False)

    def ended(self, player: Any) -> None:
        if player is self.player or not self.player.playing:
            return
        self._finish_playback(self.player.playing)


def register(gui: Any, packages: Path) -> CardAudio | None:
    if not hasattr(gui, "av_player_will_play_tags"):
        return None
    from functools import partial

    av = import_module("aqt.sound").av_player
    qt = import_module("aqt.qt")
    audio = CardAudio(packages, av, qt.QTimer)
    av.players.append(audio.player)
    gui.av_player_will_play_tags.append(audio.autoplay)
    gui.av_player_will_play.append(audio.will_play)
    gui.av_player_did_begin_playing.append(audio.started)
    gui.av_player_did_end_playing.append(audio.ended)
    gui.webview_did_receive_js_message.append(audio.message)
    gui.reviewer_will_end.append(lambda: audio.leave(audio.reviewer))
    gui.profile_did_open.append(audio.open)
    gui.profile_will_close.append(audio.close)
    qt.QApplication.instance().aboutToQuit.connect(audio.quit)
    for name in ("aqt.reviewer", "aqt.browser.previewer"):
        module: Any = import_module(name)
        module.replay_audio = partial(audio.replay, module.replay_audio)
    return audio
