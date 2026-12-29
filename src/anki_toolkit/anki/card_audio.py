"""Озвучивание подтверждённых подстановок через очередь Toolkit и AV Anki."""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from html import escape, unescape
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from anki_toolkit.core.config import Config
from anki_toolkit.modules.pitch_accent.reading import parse_request

from .lifetime import lifetime
from .localization import host_locale, label

if TYPE_CHECKING:
    from anki_toolkit.audio.generation import GenerationQueue, Operation, Recording

_LOG = logging.getLogger(__name__)
REQUEST = re.compile(
    r"(?<![\w*{,\[])"
    r"(?:[ぁ-ゖァ-ヺーゝゞヽヾｦ-ﾟ]{0,300}\{[^{}<>\[\]]{1,300}\}"
    r"|\[(?!sound:|anki:|type:)[^<>{}\[\]]{1,1800}\])_audio(?!\w)"
)
_MARK = re.compile(r'<span data-atk-pitch-field="@(audio|front)">([^<]*)</span>')
_MEDIA = re.compile(r"\[anki:play:([qa]):(\d+)\]")
_PREFIX = "atk-audio:"
_LABEL = "audio."
_IDLE_MS = 90_000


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
        return (text, "sentence") if text.strip() and len(text) <= 300 else None
    try:
        if len(value) <= 300 and parse_request(value).mode in ("single", "auto"):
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

    def cancel(self) -> None:
        self.active = False
        if self.operation:
            self.operation.cancel()

    def title(self) -> str:
        locale = host_locale()
        text = label(_LABEL + self.state, locale)
        if self.error:
            reason = {
                "voice": "voice",
                "psutil": "psutil",
                "dictionary": "dictionary",
                "accent": "pronunciation",
                "reading": "pronunciation",
                "contour": "pronunciation",
            }.get(self.error)
            if reason:
                return label(_LABEL + reason, locale) + ". " + text
            return f"{text} ({self.error})"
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
        return (
            f'<button type="button" class="atk-audio" data-atk-audio="{self.key}" '
            f'data-state="{self.state}" title="{title}" aria-label="{title}" '
            'aria-disabled="true"></button>'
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


class Session:
    """Создание и закрытие очередей выполняются последовательно вне Qt."""

    def __init__(self, packages: Path) -> None:
        self.packages = packages
        self.worker = ThreadPoolExecutor(1)
        self.queues: list[GenerationQueue] = []
        self.engines: set[str] = set()
        self.stack = ExitStack()

    def submit(self, button: Button, config: Config) -> None:
        if not button.active or lifetime.stopped.is_set():
            return
        if not self.queues and not self.stack.enter_context(lifetime.use()):
            return
        if not self.queues:
            vendor = Path(__file__).resolve().parents[2]
            sys.path[:0] = [str(self.packages), str(vendor)]
            try:
                import_module("psutil")
            finally:
                sys.path.remove(str(self.packages))
                sys.path.remove(str(vendor))
        from anki_toolkit.audio.generation import GenerationQueue, Request

        queue = next((q for q in self.queues if q.config == config), None)
        if queue is None:
            queue = GenerationQueue(config, engines=self.engines)
            self.queues.append(queue)
        button.operation = queue.submit(Request(*button.request))
        if not button.active:
            button.operation.cancel()

    def close(self) -> None:
        queues, self.queues = self.queues, []
        try:
            for queue in queues:
                queue.close(cancel=True)
            if self.engines:
                from anki_toolkit.audio.service import execute

                config = next(q.config.audio for q in queues if not q.config.audio.endpoint)
                execute(config, "stop", engines=self.engines)
        except Exception:
            _LOG.exception("Не удалось освободить ресурсы озвучивания.")
        finally:
            self.engines.clear()
            self.stack.close()


@dataclass
class Show:
    card: Any
    answer: bool
    web: Any
    buttons: list[Button]
    config: Config | None = None
    visible: list[Button] = field(default_factory=list)
    repeated: bool = False
    rendered: bool = False
    hidden: bool = False

    def tags(self, native: list[Any], positions: list[int] | None = None) -> list[Any]:
        result = native.copy()
        for button in reversed(self.buttons):
            if not button.front:
                index = button.before
                if positions is not None:
                    index = positions[min(index, len(positions) - 1)]
                result.insert(index, button)
        return result

    def update(self, button: Button, state: str) -> None:
        if not button.active or button.state == state:
            return
        button.state = state
        title = json.dumps(button.title())
        self.web.eval(
            f"""(() => {{
              const b = document.querySelector('[data-atk-audio="{button.key}"]');
              if (!b) return;
              b.dataset.state = '{state}';
              b.title = {title};
              b.setAttribute('aria-label', b.title);
              b.setAttribute('aria-disabled', String(!['ready','error'].includes(b.dataset.state)));
            }})()"""
        )


class Playback:
    """Место в штатной очереди до получения файла. Звук воспроизводит сам Anki."""

    def __init__(self, av: Any) -> None:
        self.av = av
        self.waiting: Button | None = None
        self.done: Callable | None = None
        self.playing: Button | None = None

    def rank_for_tag(self, tag: Any) -> int | None:
        return 0 if isinstance(tag, Button) else None

    def play(self, tag: Button, on_done: Callable) -> None:
        self.waiting = tag
        self.done = on_done
        self.advance()

    def advance(self) -> None:
        button = self.waiting
        if not button:
            return
        if button.active:
            if button.recording:
                button.played = True
                self.playing = button
                self.av.insert_file(str(button.recording.path))
            elif not button.error:
                return
        self.stop()

    def stop(self) -> None:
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
        self.player = Playback(av)
        self.timer = timer
        self.idle = timer()
        self.idle.setSingleShot(True)
        self.idle.timeout.connect(self.release)
        self.shows: dict[Any, Show] = {}
        self.layouts: set[Any] = set()
        self.reviewer: Any = None
        self.history: dict[Any, Show] = {}
        self._shutdown = False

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
            self.player.advance()

    def close(self) -> None:
        self.idle.stop()
        while self.shows:
            host = next(iter(self.shows))
            self.clear(host)
        self.layouts.clear()
        self.history.clear()
        if self.player.playing:
            self.player.av.stop_and_clear_queue()
            self.player.playing = None
        self.release()

    def release(self) -> None:
        if not self.player.playing and not self._shutdown:
            self.session.worker.submit(self.session.close)

    def shutdown(self) -> None:
        if self._shutdown:
            return
        self.close()
        self._shutdown = True
        self.session.worker.shutdown(wait=False)

    def begin(self, host: Any, card: Any, answer: bool, web: Any) -> Show:
        self.idle.stop()
        old = self.shows.get(host)
        if not old or old.card is not card or not answer:
            self.history.pop(host, None)
        elif not old.answer:
            self.history[host] = old
        self.clear(host)
        marked = getattr(card, "_atk_fields", {}).get(answer, ("", ""))[1]
        show = Show(card, answer, web, positions(marked, answer))
        if old and old.card is card and old.answer == answer:
            show.repeated = (old.repeated or any(b.played for b in old.buttons)) and [
                b.request for b in old.buttons
            ] == [b.request for b in show.buttons]
        self.shows[host] = show
        return show

    def current(self, host: Any, answer: bool) -> Show | None:
        if host in self.layouts:
            return self.shows.get(host)
        if hasattr(host, "_web"):
            if host not in self.shows:
                host.finished.connect(lambda _: self.leave(host))
            return self.begin(host, host.card(), answer, host._web)
        if hasattr(host, "web"):
            self.reviewer = host
            return self.begin(host, host.card, answer, host.web)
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
        if lifetime.stopped.is_set():
            return
        answer = side == "answer"
        show = self.current(host, answer)
        if not show or not show.buttons:
            return
        self.timer.singleShot(2000, lambda: self.expire(show))
        if show.repeated or not show.card.autoplay():
            return
        self.ordered(show, tags, host, answer)

    def expire(self, show: Show) -> None:
        if not show.visible and (show.hidden or not show.rendered):
            for button in show.buttons:
                button.cancel()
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
        show.config = replace(config, dictionaries=replace(config.dictionaries, data_dir=str(path)))
        buttons = iter(show.buttons)
        flag = import_module("anki.collection").Config.Bool.HIDE_AUDIO_PLAY_BUTTONS
        hidden = card.col.get_config_bool(flag)
        show.rendered = True
        show.hidden = hidden
        result = _MARK.sub(lambda _: next(buttons).html(hidden), marked)
        self.timer.singleShot(0, lambda: self.inspect(host, show, 40))
        return result

    def inspect(self, host: Any, show: Show, attempts: int) -> None:
        if self.shows.get(host) is not show or not show.buttons[0].active:
            return

        def visible(keys: Any) -> None:
            if self.shows.get(host) is not show or not show.buttons[0].active:
                return
            if not isinstance(keys, list) and attempts:
                self.timer.singleShot(50, lambda: self.inspect(host, show, attempts - 1))
                return
            for button in show.buttons:
                if isinstance(keys, list) and button.key in keys:
                    show.visible.append(button)
                    self.start(show, button)
                else:
                    button.cancel()
            self.player.advance()

        selector = ", ".join(f'[data-atk-audio="{button.key}"]' for button in show.buttons)
        show.web.evalWithCallback(
            f"""(() => {{
              if (!document.querySelector('{selector}')) return null;
              const visible = [];
              for (const b of document.querySelectorAll('[data-atk-audio]')) {{
                if (!b.checkVisibility({{opacityProperty:true,visibilityProperty:true}})) continue;
                if (b.matches('button.atk-audio')) {{
                  b.onclick = () => pycmd('{_PREFIX}' + b.dataset.atkAudio);
                }}
                visible.push(b.dataset.atkAudio);
              }}
              return visible;
            }})()""",
            visible,
        )

    def start(self, show: Show, button: Button) -> None:
        button.error = ""
        button.operation = None
        show.update(button, "waiting")
        assert show.config is not None
        button.task = self.session.worker.submit(self.session.submit, button, show.config)
        self.timer.singleShot(25, lambda: self.poll(show, button))

    def poll(self, show: Show, button: Button) -> None:
        if not button.active or lifetime.stopped.is_set():
            return
        try:
            if result := self.finished(button):
                self.confirm(show, button, result)
                return
            if button.operation and button.operation.state == "running":
                show.update(button, "generating")
        except Exception as exc:
            button.error = (
                "psutil" if isinstance(exc, ImportError) else getattr(exc, "kind", "generation")
            )
            _LOG.warning("Ошибка озвучивания карточки (%s): %s", button.error, exc, exc_info=True)
            show.update(button, "error")
            self.player.advance()
            return
        self.timer.singleShot(50, lambda: self.poll(show, button))

    def confirm(self, show: Show, button: Button, result: Recording) -> None:
        def ready(visible: bool) -> None:
            if not button.active:
                return
            if visible:
                button.recording = result
                show.update(button, "ready")
            else:
                button.cancel()
            self.player.advance()

        if button not in show.visible:
            # Явный повтор вопроса на ответе без FrontSide.
            ready(True)
        else:
            show.web.evalWithCallback(
                f"""document.querySelector('[data-atk-audio="{button.key}"]')
                    ?.checkVisibility({{opacityProperty:true,visibilityProperty:true}})""",
                ready,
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
        if not show or lifetime.stopped.is_set():
            return True, None
        for button in show.visible:
            if not button.active or message != _PREFIX + button.key:
                continue
            if button.error:
                self.start(show, button)
            elif button.recording:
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
                button = Button(old.request, True, old.before)
                self.start(show, button)
                show.buttons.append(button)
                front.append(button)
        tags = show.card.question_av_tags().copy()
        for button in reversed(front):
            tags.insert(button.before, button)
        return tags

    def replay(self, original: Callable, card: Any, question: bool) -> None:
        for host, show in self.shows.items():
            if show.card is not card or show.answer == question:
                continue
            if not show.buttons and not (host in self.history and self.history[host].visible):
                break
            tags = show.tags(card.question_av_tags() if question else card.answer_av_tags())
            if not question and card.replay_question_audio_on_answer_side():
                tags = self.question_tags(host, show) + tags
            self.player.av.play_tags(tags)
            return
        original(card, question)

    def started(self, _player: Any, tag: Any) -> None:
        button = self.player.playing
        if (
            button
            and button.recording
            and getattr(tag, "filename", None) == str(button.recording.path)
        ):
            for show in self.shows.values():
                if button in show.visible:
                    show.update(button, "playing")

    def ended(self, player: Any) -> None:
        if player is self.player or not self.player.playing:
            return
        button, self.player.playing = self.player.playing, None
        for show in self.shows.values():
            if button in show.visible:
                show.update(button, "ready")
        if not self.shows and not self.idle.isActive():
            self.release()


def register(gui: Any, packages: Path) -> CardAudio | None:
    if not hasattr(gui, "av_player_will_play_tags"):
        return None
    from functools import partial

    av = import_module("aqt.sound").av_player
    qt = import_module("aqt.qt")
    audio = CardAudio(packages, av, qt.QTimer)
    av.players.append(audio.player)
    gui.av_player_will_play_tags.append(audio.autoplay)
    gui.av_player_did_begin_playing.append(audio.started)
    gui.av_player_did_end_playing.append(audio.ended)
    gui.webview_did_receive_js_message.append(audio.message)
    gui.reviewer_will_end.append(lambda: audio.leave(audio.reviewer))
    gui.profile_will_close.append(audio.close)
    qt.QApplication.instance().aboutToQuit.connect(audio.shutdown)
    for name in ("aqt.reviewer", "aqt.browser.previewer"):
        module: Any = import_module(name)
        module.replay_audio = partial(audio.replay, module.replay_audio)
    return audio
