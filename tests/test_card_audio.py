"""Позиции, видимость и штатная очередь звука Anki."""

import re
import subprocess
import sys
import textwrap
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from anki_toolkit.anki import card_audio as audio
from anki_toolkit.anki import card_pitch as pitch
from anki_toolkit.audio import speech
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.core.config import default_config
from anki_toolkit.core.speech import AUDIO_TEXT_LIMIT
from anki_toolkit.dictionaries import DictionaryService


def marked(value, origin="audio"):
    return pitch._mark_field(value, origin)


def test_audio_in_text_only():
    text = (
        '<b title="{無}_audio">まゆげ{眉毛}_audio</b> [もう少し待ってください。]_audio '
        "{眉毛}_audio {どうして}_audio もうすこし{もう少し}_audio "
        "[昨日は友達と一緒に映画を見に行きました。]_audio "
        '<script>"{無}_audio"</script><!--[無]_audio--><i>{眉毛}_audio</i>'
    )
    result = pitch._project("nonce" + text + "nonce", text, "nonce")
    assert pitch._safe_slots(text, 0, text, result)
    assert [b.request for b in audio.positions(result, False)] == [
        ("まゆげ{眉毛}", "word"),
        ("もう少し待ってください。", "sentence"),
        ("{眉毛}", "word"),
        ("{どうして}", "word"),
        ("もうすこし{もう少し}", "word"),
        ("昨日は友達と一緒に映画を見に行きました。", "sentence"),
        ("{眉毛}", "word"),
    ]
    assert pitch._requests({"Пример": text, "Текст": "другое"}) == {"Пример"}
    assert (
        pitch._project(
            "<script>nonce{眉毛}_audiononce</script>", "<script>{眉毛}_audio</script>", "nonce"
        )
        == "<script>{眉毛}_audio</script>"
    )


@pytest.mark.parametrize(
    "value",
    [
        "{}",
        "[sound:a.mp3]_audio",
        "[anki:play:q:1]_audio",
        "あめ,あま{雨}_audio",
        "*{雨}_audio",
        "bad{雨}_audio",
        "{雨}_audio2",
        "[ ]_audio",
        "[<b>雨</b>]_audio",
        "[&lt;img&gt;]_audio",
        "[[雨]]_audio",
        "<style>[雨]_audio</style>",
        "[" + "あ" * 301 + "]_audio",
        "{雨}_audio " * 17,
    ],
)
def test_unsupported_stays_literal(value):
    assert marked(value) == value


def test_front_side_and_native_indices():
    raw = "[anki:play:q:0]{雨}_audio[anki:play:a:0][文。]_audio"
    html = "first[anki:play:q:0]{雨}_audiofirst[anki:play:a:0]other[文。]_audioother"
    result = pitch._project(html, raw, "other", "first")
    front, back = audio.positions(result, True)
    assert front.front
    assert not back.front
    assert front.before == 1
    assert audio.Show(None, True, None, [front, back]).tags(["a", "b"]) == ["a", back, "b"]


def test_template_audio_slot_and_front_side():
    fields = {"Ударение": "まゆげ{眉毛}", "Аудио": "[文。]_audio"}
    template = {
        "qfmt": "<div>{{text:Ударение}}</div><div>{{audio:Ударение}}</div>",
        "afmt": "{{FrontSide}}<hr id=answer><div>{{audio:Аудио}}</div>",
    }
    card = SimpleNamespace(ord=0, template=lambda: template)
    backend = SimpleNamespace(extract_av_tags=lambda **kw: SimpleNamespace(text=kw["text"]))
    slot = re.compile(r"{{(?:text:|audio:)?([^{}]+)}}")

    def render(text):
        return slot.sub(lambda match: fields[match[1]], text)

    class Context:
        _template = None

        def note(self):
            return fields

        def card(self):
            return card

        def col(self):
            return SimpleNamespace(_backend=backend)

        def _partially_render(self):
            template = self._template
            assert template is not None
            return SimpleNamespace(
                qnodes=[render(template["qfmt"])],
                anodes=[
                    SimpleNamespace(field_name="FrontSide", filters=[]),
                    render(template["afmt"].removeprefix("{{FrontSide}}")),
                ],
            )

    question = "<div>まゆげ{眉毛}</div><div>まゆげ{眉毛}</div>"
    answer = question + "<hr id=answer><div>[文。]_audio</div>"
    output = SimpleNamespace(question_text=question, answer_text=answer)
    pitch._prepare(output, Context())
    raw_q, marked_q = card._atk_fields[False]
    raw_a, marked_a = card._atk_fields[True]
    assert raw_q == question
    assert raw_a == answer
    assert marked_q.count('data-atk-pitch-field="@audio"') == 1
    assert marked_q.count('data-atk-pitch-field="まゆげ{眉毛}"') == 1
    assert [button.request for button in audio.positions(marked_q, False)] == [
        ("まゆげ{眉毛}", "word")
    ]
    front, back = audio.positions(marked_a, True)
    assert front.front
    assert front.request == ("まゆげ{眉毛}", "word")
    assert not back.front
    assert back.request == ("文。", "sentence")


@pytest.mark.parametrize(
    "value",
    [
        "[文。",
        "[[文。]]",
        "текст {雨}",
        "{}",
        "[<b>雨</b>]",
        "[sound:a.mp3]_audio",
        "[anki:play:q:1]_audio",
        "[type:Back]_audio",
    ],
)
def test_template_audio_slot_stays_literal(value):
    token = "a" * 32
    html = token + value + token
    assert pitch._project(html, value, "r" * 32, audio_token=token) == value


@pytest.mark.parametrize("value", ["[文。", "[[文。]]", "[文。]хвост"])
def test_parse_rejects_incomplete_sentence(value):
    assert audio.parse(value) is None


class Reviewer:
    def __init__(self, card):
        self.card = card
        self.web = Mock()


class Timer:
    def __init__(self):
        self.timeout = Mock()
        self.pending = []
        self.active = False
        self.delays: list[float] = []

    def __call__(self):
        return self

    def setSingleShot(self, value):
        assert value

    def isActive(self):
        return self.active

    def stop(self):
        self.active = False

    def start(self, delay):
        self.active = True
        self.delays.append(delay)

    def singleShot(self, delay, callback):
        self.pending.append((delay, callback))

    def run(self, delay):
        event = next(e for e in self.pending if e[0] == delay)
        self.pending.remove(event)
        event[1]()

    def run_all(self, delay):
        for event in [e for e in self.pending if e[0] == delay]:
            self.pending.remove(event)
            event[1]()


@pytest.fixture
def host(monkeypatch, tmp_path):
    timer = Timer()
    av = Mock()
    player = audio.CardAudio(tmp_path, av, timer)
    card = Mock()
    card.col.get_config_bool.return_value = False
    card.autoplay.return_value = True
    card.replay_question_audio_on_answer_side.return_value = True
    card._atk_fields = {
        False: ("", marked("まゆげ{眉毛}_audio [anki:play:q:0] [文。]_audio")),
        True: ("", marked("まゆげ{眉毛}_audio", "front") + marked("{雨}_audio")),
    }
    output = SimpleNamespace(question_av_tags=["q"], answer_av_tags=["a"])
    card.render_output.return_value = output
    card.question_av_tags.side_effect = lambda: output.question_av_tags
    card.answer_av_tags.side_effect = lambda: output.answer_av_tags
    reviewer = Reviewer(card)
    monkeypatch.setattr(audio, "import_module", lambda _: Mock())
    yield player, reviewer, timer
    player.close()
    player.session.worker.shutdown()


def render(host, path, answer=False):
    player, reviewer, timer = host
    card = reviewer.card
    tags = (card.answer_av_tags() if answer else card.question_av_tags()) if card.autoplay() else []
    player.autoplay(tags, "answer" if answer else "question", reviewer)
    show = player.shows[reviewer]
    config = default_config()
    config = replace(config, pitch_accent=replace(config.pitch_accent, enabled=False))
    result = player.buttons(
        card,
        "reviewAnswer" if answer else "reviewQuestion",
        card._atk_fields[answer][1],
        config,
        path,
    )
    timer.run(0)
    return tags, show, result


def test_disabled_audio_keeps_native_tags(host, tmp_path):
    player, reviewer, _ = host
    player.enabled = lambda: False
    card = reviewer.card
    tags = card.question_av_tags()
    player.autoplay(tags, "question", reviewer)
    show = player.shows[reviewer]
    config = replace(default_config(), audio=replace(default_config().audio, enabled=False))
    result = player.buttons(card, "reviewQuestion", card._atk_fields[False][1], config, tmp_path)
    assert tags == reviewer.card.question_av_tags() == ["q"]
    assert not show.buttons
    assert "atk-audio" not in result
    assert "まゆげ{眉毛}_audio" in result


def test_native_playback_and_stale_results(host, tmp_path):
    player, reviewer, timer = host
    tags, show, result = render(host, tmp_path)
    first, hidden = show.buttons
    assert tags == [first, "q", hidden]
    assert reviewer.card.question_av_tags() == ["q"]
    assert result.count("<button ") == 2
    assert "_audio" not in result
    assert show.config.dictionaries.data_dir == str(tmp_path)
    done = Mock()
    player.player.play(first, done)
    done.assert_not_called()
    op = Mock(state="running")
    op.result.return_value = SimpleNamespace(
        path=tmp_path / "verified.wav", identity={"automatic": "accent"}
    )

    def submit(button, config):
        button.operation = op

    player.session.submit = Mock(side_effect=submit)
    callback = reviewer.web.evalWithCallback.call_args.args[1]
    callback(None)
    timer.run(50)
    reviewer.web.evalWithCallback.call_args.args[1](
        {"present": [first.key, hidden.key], "visible": [first.key]}
    )
    first.task.result(2)
    timer.run(50)
    assert first.state == "generating"
    assert not hidden.active
    op.state = "success"
    timer.run(50)
    first.task.result(2)
    timer.run(50)
    reviewer.web.evalWithCallback.call_args.args[1](True)
    assert first.state == "ready"
    assert "accent" in first.title()
    done.assert_called_once()
    av = player.player.av
    av.insert_file.assert_called_once_with(str(tmp_path / "verified.wav"))
    av.play_tags.assert_not_called()
    player.started(None, SimpleNamespace(filename=str(tmp_path / "verified.wav")))
    assert first.state == "playing"
    player.ended(player.player)
    player.ended(None)
    assert first.state == "ready"
    assert player.message((False, None), "other", reviewer) == (False, None)
    for message in ("atk-audio:/secret", "atk-audio:" + hidden.key):
        player.message((False, None), message, reviewer)
    av.play_tags.assert_not_called()
    player.message((False, None), "atk-audio:" + first.key, reviewer)
    av.play_tags.assert_called_once_with([first])
    repeated, _, _ = render(host, tmp_path)
    assert repeated == ["q"]
    assert not first.active
    player.leave(reviewer)
    callback([first.key])
    player.message((False, None), "atk-audio:" + first.key, reviewer)
    assert av.play_tags.call_count == 1
    assert timer.isActive()


@pytest.mark.parametrize("reason", ["audioStyleMissing", "audioVoiceUnavailable"])
def test_card_reports_known_reason_and_clears_it_on_retry(host, tmp_path, monkeypatch, reason):
    player, reviewer, timer = host
    _, show, _ = render(host, tmp_path, True)
    first = show.buttons[0]
    player.session.submit = Mock(side_effect=AudioError("voice", "private/path", reason))
    reviewer.web.evalWithCallback.call_args.args[1](
        {"present": [first.key], "visible": [first.key]}
    )
    assert first.task.exception(2)
    timer.run(50)
    for locale in ("ru", "en", "zh-Hans"):
        monkeypatch.setattr(audio, "host_locale", lambda lang=locale: lang)
        assert audio.label(reason, locale) in first.title()
        assert "private/path" not in first.html()
    player.message((False, None), "atk-audio:" + first.key, reviewer)
    assert first.title() == audio.label("audio.waiting", "zh-Hans")


def test_manual_only_error_retry_and_replay(host, tmp_path):
    player, reviewer, timer = host
    card = reviewer.card
    card.autoplay.return_value = False
    tags, show, _ = render(host, tmp_path, True)
    assert not tags
    first, second = show.buttons
    player.session.submit = Mock(side_effect=AudioError("dictionary", "ошибка"))
    reviewer.web.evalWithCallback.call_args.args[1](
        {"present": [first.key, second.key], "visible": [first.key, second.key]}
    )
    for button in show.buttons:
        assert button.task.exception(2)
        timer.run(50)
        assert button.state == "error"
        assert "Dictionary" in button.title()
    av = player.player.av
    av.play_tags.assert_not_called()
    av.insert_file.assert_not_called()
    player.message((False, None), "atk-audio:" + first.key, reviewer)
    assert first.state == "waiting"
    assert not first.error
    player.replay(Mock(), card, False)
    av.play_tags.assert_called_once_with([first, "q", second, "a"])
    card.replay_question_audio_on_answer_side.return_value = False
    player.replay(Mock(), card, False)
    av.play_tags.assert_called_with([second, "a"])
    player.leave(reviewer)
    timer.run(50)
    original = Mock()
    player.replay(original, card, False)
    original.assert_called_once_with(card, False)


def test_close_or_unconfirmed_never_plays(host, tmp_path):
    player, reviewer, timer = host
    reviewer.card.col.get_config_bool.return_value = True
    tags, show, html = render(host, tmp_path)
    assert "<button" not in html
    done = Mock()
    player.player.play(tags[0], done)
    timer.run(2000)
    reviewer.web.evalWithCallback.call_args.args[1]([tags[0].key])
    assert not show.visible
    done.assert_called_once()
    player.player.av.insert_file.assert_not_called()
    assert player.player.rank_for_tag("a") is None
    assert player.player.rank_for_tag(tags[0]) == 0
    player.player.stop()
    done.assert_called_once()


def test_cancel_clears_waiting_dom_and_confirmed_button_resyncs(host, tmp_path):
    player, reviewer, _timer = host
    _tags, show, _html = render(host, tmp_path)
    first, hidden = show.buttons
    hidden.cancel()
    cancelled = reviewer.web.eval.call_args.args[0]
    assert hidden.key in cancelled
    assert "b.dataset.state = 'cancelled'" in cancelled
    assert hidden.active is False
    reviewer.web.eval.reset_mock()
    show.update(first, "waiting", force=True)
    assert first.key in reviewer.web.eval.call_args.args[0]
    assert "b.dataset.state = 'waiting'" in reviewer.web.eval.call_args.args[0]
    first.confirmed = True
    first.state = "ready"
    first.recording = SimpleNamespace(path=tmp_path / "ready.wav", identity={})
    show.visible = [first]
    reviewer.web.eval.reset_mock()
    player._visible(show, 1, {"present": [first.key], "visible": [first.key]})
    synced = reviewer.web.eval.call_args.args[0]
    assert first.key in synced
    assert "b.dataset.state = 'ready'" in synced
    assert first.task is None


def test_cancelled_playback_chain_does_not_overflow_stack():
    av = Mock()
    player = audio.Playback(av)
    buttons = [audio.Button(("雨", "word"), False, index, active=False) for index in range(400)]
    seen = []
    index = 0

    def next_button():
        nonlocal index
        if index == len(buttons):
            return
        button = buttons[index]
        index += 1
        seen.append(button.before)
        player.play(button, next_button)

    next_button()
    assert seen == list(range(400))
    assert player.waiting is None
    assert player.done is None
    av.insert_file.assert_not_called()


def test_layout_visibility_and_preview_close(host, tmp_path):
    player, reviewer, timer = host
    card = reviewer.card
    layout = Mock(rendered_card=card)
    player.layout(layout)
    player.preview(card, False)
    layout_show = player.shows[layout]
    tags = card.question_av_tags()
    player.autoplay(tags, "question", layout)
    assert tags[0] is layout_show.buttons[0]
    preview = Mock(_show_both_sides=True)
    preview.card.return_value = card
    tags = ["q", "a"]
    player.autoplay(tags, "answer", preview)
    front, back = player.shows[preview].buttons
    assert tags == [front, "q", back, "a"]
    preview.finished.connect.call_args.args[0](0)
    assert not front.active
    assert layout_show.buttons[0].active
    assert not timer.isActive()
    layout.finished.connect.call_args.args[0](0)
    assert timer.isActive()
    assert not layout_show.buttons[0].active
    assert (
        player.buttons(card, "reviewQuestion", marked("{雨}_audio"), default_config(), tmp_path)
        == "{雨}_audio"
    )


def test_idle_release_is_scheduled_by_card_adapter(host):
    player, reviewer, timer = host
    closed = Event()
    player.session.close = lambda *, keep_pins=False, timeout=None: closed.set()
    player.leave(reviewer)
    assert timer.delays == [audio._IDLE_MS] == [90_000]
    callback = timer.timeout.connect.call_args.args[0]
    assert callback.__self__ is player
    callback()
    assert closed.wait(2)


def test_preview_positions_skip_duplicate_answer_media(host):
    player, _, _ = host
    button = audio.Button(("雨", "word"), False, 1)
    output = SimpleNamespace(question_av_tags=["same"], answer_av_tags=["same", "other"])
    card = SimpleNamespace(render_output=lambda: output)
    show = audio.Show(card, True, Mock(), [button])
    tags = ["same", "other"]
    player.ordered(show, tags, SimpleNamespace(_show_both_sides=True), True)
    assert tags == ["same", button, "other"]


def test_slow_render_keeps_buttons_alive(host, tmp_path):
    player, reviewer, timer = host
    _, show, _ = render(host, tmp_path)
    script = reviewer.web.evalWithCallback.call_args.args[0]
    assert all(button.key in script for button in show.buttons)
    request = reviewer.web.evalWithCallback.call_args
    callback = request.args[1]
    player.session.submit = Mock()
    first, second = show.buttons
    callback({"present": [first.key], "visible": [first.key]})
    assert show.visible == [first]
    assert first.active
    assert second.active
    timer.run_all(50)
    callback = reviewer.web.evalWithCallback.call_args.args[1]
    callback({"present": [first.key, second.key], "visible": [first.key, second.key]})
    assert show.visible == show.buttons
    assert all(button.active for button in show.buttons)
    for button in show.buttons:
        button.task.result(2)
    assert player.session.submit.call_count == 2


def test_shutdown_stops_playback_and_closes_worker(tmp_path):
    av = Mock()
    player = audio.CardAudio(tmp_path, av, Timer())
    closed = Event()
    player.session.close = lambda *, keep_pins=False, timeout=None: closed.set()
    player.player.playing = audio.Button(("雨", "word"), False, 0)
    player.shutdown()
    av.stop_and_clear_queue.assert_called_once()
    assert player.player.playing is None
    assert closed.wait(2)
    player.close()
    with pytest.raises(RuntimeError):
        player.session.worker.submit(lambda: None)


def test_session_holds_lifetime_token_until_close(tmp_path, monkeypatch):
    from anki_toolkit.anki.lifetime import Lifetime

    life = Lifetime()
    monkeypatch.setattr(audio, "lifetime", life)
    queue = Mock(config=default_config())
    construct = Mock(return_value=queue)
    monkeypatch.setattr("anki_toolkit.audio.generation.GenerationQueue", construct)
    session = audio.Session(tmp_path)
    try:
        session.submit(audio.Button(("雨", "word"), False, 0), queue.config)
        assert not life.stop(timeout=0)
        session.close()
        assert queue.close.call_args.kwargs["cancel"] is True
        assert 0 < queue.close.call_args.kwargs["timeout"] <= 8
        assert life.stop(timeout=0)
    finally:
        session.close()
        session.worker.shutdown()


def test_session_close_keeps_retired_queue_claims(tmp_path):
    session = audio.Session(tmp_path)
    queue = Mock(config=default_config())
    session.queues = [queue]
    try:
        session.close(keep_pins=True)
        assert queue.close.call_args.kwargs["keep_pins"] is True
        assert session.retired == [queue]
    finally:
        session.worker.shutdown(wait=False)


def test_registration_and_shutdown(tmp_path, monkeypatch):
    gui = Mock()
    modules = {
        name: Mock() for name in ("aqt.qt", "aqt.sound", "aqt.reviewer", "aqt.browser.previewer")
    }
    monkeypatch.setattr(audio, "import_module", modules.__getitem__)
    controller = audio.register(gui, tmp_path / "user_files/audio")
    assert controller
    assert controller.session.packages == tmp_path / "user_files/audio"
    modules["aqt.sound"].av_player.players.append.assert_called_once_with(controller.player)
    modules["aqt.qt"].QApplication.instance().aboutToQuit.connect.assert_called_once_with(
        controller.quit
    )
    gui.av_player_will_play.append.assert_called_once_with(controller.will_play)
    gui.profile_did_open.append.assert_called_once_with(controller.open)
    gui.reviewer_will_end.append.call_args.args[0]()
    gui.profile_will_close.append.call_args.args[0]()
    controller.session.worker.shutdown()


def test_profile_reopen_restores_controller(host, tmp_path):
    player, reviewer, _timer = host
    player.player.av.players = [player.player]
    player.close()
    assert player.current(reviewer, False) is None
    player.player.av.players.clear()
    player.open()
    assert player.player.av.players == [player.player]
    tags, show, result = render(host, tmp_path)
    assert tags
    assert result.count("<button ") == 2
    assert player.shows[reviewer] is show


def test_session_ownership_and_cancellation(tmp_path, monkeypatch):
    from anki_toolkit.audio import generation, service

    queue = Mock(config=default_config())
    construct = Mock(return_value=queue)
    monkeypatch.setattr(generation, "GenerationQueue", construct)
    stopped: list[tuple] = []

    def stop(config, action, *, engines, timeout=None):
        stopped.append((config, action, set(engines)))

    monkeypatch.setattr(service, "execute", stop)
    session = audio.Session(tmp_path)
    button = audio.Button(("まゆげ{眉毛}", "word"), False, 0)
    second = audio.Button(("文", "sentence"), False, 0)
    first_op, other_op = Mock(), Mock()
    queue.submit.side_effect = [first_op, other_op]
    try:
        session.submit(button, queue.config)
        session.submit(second, queue.config)
        assert construct.call_count == 1
        assert queue.submit.call_args_list[0].args[0] == generation.Request("まゆげ{眉毛}")
        button.cancel()
        assert button.operation
        assert second.operation
        first_op.cancel.assert_called_once()
        other_op.cancel.assert_not_called()
        session.submit(button, queue.config)
        assert queue.submit.call_count == 2
        session.engines.add("token")
    finally:
        session.close()
        session.worker.shutdown()
    queue.close.assert_called_once()
    assert stopped == [(queue.config.audio, "stop", {"token"})]


def _single_card():
    card = Mock()
    card.col.get_config_bool.return_value = False
    card.autoplay.return_value = True
    card.replay_question_audio_on_answer_side.return_value = True
    card._atk_fields = {False: ("", marked("{雨}_audio")), True: ("", marked("{雨}_audio"))}
    output = SimpleNamespace(question_av_tags=["q"], answer_av_tags=["a"])
    card.render_output.return_value = output
    card.question_av_tags.side_effect = lambda: output.question_av_tags
    card.answer_av_tags.side_effect = lambda: output.answer_av_tags
    return card


def _recording(path, automatic: str | None = "") -> Any:
    return SimpleNamespace(path=path, identity={"automatic": automatic})


class PreviewHost:
    def __init__(self, card):
        self._card: Any = card
        self._web = Mock()
        self.finished = Mock()

    def card(self):
        return self._card


def test_preview_lost_card_cancels_waiting_result(host, tmp_path):
    player, _, timer = host
    card = _single_card()
    preview = PreviewHost(card)
    tags = card.question_av_tags()
    player.autoplay(tags, "question", preview)
    show = player.shows[preview]
    config = replace(
        default_config(),
        pitch_accent=replace(default_config().pitch_accent, enabled=False),
    )
    player.buttons(card, "previewQuestion", card._atk_fields[False][1], config, tmp_path)
    timer.run(0)
    button = show.buttons[0]
    op = Mock(state="running")
    op.result.return_value = _recording(tmp_path / "ready.wav")

    def submit(target, _config):
        target.operation = op

    player.session.submit = Mock(side_effect=submit)
    preview._web.evalWithCallback.call_args.args[1](
        {"present": [button.key], "visible": [button.key]}
    )
    assert button.task.result(2) is None
    preview._card = None
    timer.run(50)
    assert preview not in player.shows
    assert not button.active
    player.player.av.insert_file.assert_not_called()
    player.player.av.play_tags.assert_not_called()


def test_preview_loss_does_not_cancel_other_host(host, tmp_path):
    player, _, timer = host
    stale_card = _single_card()
    live_card = _single_card()
    stale = PreviewHost(stale_card)
    live = PreviewHost(live_card)
    for host_obj, card in ((stale, stale_card), (live, live_card)):
        tags = card.question_av_tags()
        player.autoplay(tags, "question", host_obj)
        show = player.shows[host_obj]
        config = replace(
            default_config(),
            pitch_accent=replace(default_config().pitch_accent, enabled=False),
        )
        player.buttons(card, "previewQuestion", card._atk_fields[False][1], config, tmp_path)
        timer.run(0)
        assert show.buttons[0].active
    live_button = player.shows[live].buttons[0]
    stale._card = None
    assert player.current(stale, False) is None
    assert stale not in player.shows
    assert live in player.shows
    assert live_button.active


def test_preview_ready_file_is_not_played_after_card_loss(host, tmp_path):
    player, _, _ = host
    card = _single_card()
    preview = PreviewHost(card)
    player.autoplay(card.question_av_tags(), "question", preview)
    show = player.shows[preview]
    button = show.buttons[0]
    button.confirmed = True
    button.recording = _recording(tmp_path / "ready.wav")
    done = Mock()
    player.player.waiting = button
    player.player.done = done
    preview._card = None
    player.player.advance()
    done.assert_called_once()
    assert not button.active
    assert preview not in player.shows
    player.player.av.insert_file.assert_not_called()


def test_lost_discovery_callback_releases_placeholder_once(host, tmp_path):
    player, reviewer, timer = host
    tags, show, _ = render(host, tmp_path)
    done = Mock()
    player.player.play(tags[0], done)
    player.session.submit = Mock()
    timer.run(2000)
    assert not any(button.active for button in show.buttons)
    done.assert_called_once()
    assert player.player.waiting is None
    player.player.av.insert_file.assert_not_called()
    stale = reviewer.web.evalWithCallback.call_args.args[1]
    stale(
        {
            "present": [button.key for button in show.buttons],
            "visible": [button.key for button in show.buttons],
        }
    )
    assert player.session.submit.call_count == 0
    done.assert_called_once()


def test_lost_confirmation_callback_releases_placeholder_once(host, tmp_path):
    player, reviewer, timer = host
    card = _single_card()
    card.question_av_tags.side_effect = lambda: ["q"]
    reviewer.card = card
    output = card.render_output.return_value
    tags = output.question_av_tags
    player.autoplay(tags, "question", reviewer)
    show = player.shows[reviewer]
    config = replace(
        default_config(),
        pitch_accent=replace(default_config().pitch_accent, enabled=False),
    )
    player.buttons(card, "reviewQuestion", card._atk_fields[False][1], config, tmp_path)
    timer.run(0)
    button = show.buttons[0]
    op = Mock(state="running")
    op.result.return_value = _recording(tmp_path / "ready.wav")

    def submit(target, _config):
        target.operation = op

    player.session.submit = Mock(side_effect=submit)
    reviewer.web.evalWithCallback.call_args.args[1](
        {"present": [button.key], "visible": [button.key]}
    )
    done = Mock()
    player.player.play(button, done)
    assert button.task.result(2) is None
    op.state = "success"
    timer.run(50)
    assert button.task.result(2)
    timer.run(50)
    assert button.active
    assert not button.recording
    visibility = reviewer.web.evalWithCallback.call_args.args[1]
    timer.run_all(2000)
    assert not button.active
    done.assert_called_once()
    player.player.av.insert_file.assert_not_called()
    visibility(True)
    done.assert_called_once()
    assert player.player.av.insert_file.call_count == 0


def test_native_playback_holds_protection_until_ended(host, tmp_path):
    player, _, _ = host
    _, show, _ = render(host, tmp_path)
    button = show.buttons[0]
    path = tmp_path / "ready.wav"
    button.confirmed = True
    show.visible.append(button)
    button.recording = _recording(path)
    done = Mock()
    player.player.play(button, done)
    done.assert_called_once()
    assert player.player.playing is button
    player.player.av.insert_file.assert_called_once_with(str(path))
    player.started(None, SimpleNamespace(filename=str(path)))
    assert button.state == "playing"
    closed = Event()
    player.session.close = lambda *, keep_pins=False, timeout=None: closed.set()
    player.close()
    player.player.av.stop_and_clear_queue.assert_called_once()
    assert player.player.playing is button
    assert not closed.wait(0.2)
    player.ended(Mock())
    assert player.player.playing is None
    assert closed.wait(2)


def test_queued_unstarted_file_releases_after_queue_clear(host, tmp_path):
    player, _, _ = host
    button = audio.Button(("雨", "word"), False, 0)
    button.recording = _recording(tmp_path / "queued.wav")
    player.player.playing = button
    player.player.started = False
    player.player.handed = False
    closed = Event()
    player.session.close = lambda *, keep_pins=False, timeout=None: closed.set()
    player.close()
    player.player.av.stop_and_clear_queue.assert_called_once()
    assert player.player.playing is None
    assert closed.wait(2)


def test_handed_unstarted_file_keeps_protection_until_native_end(host, tmp_path):
    player, _, _ = host
    button = audio.Button(("雨", "word"), False, 0)
    path = tmp_path / "handed.wav"
    button.recording = _recording(path)
    player.player.av.insert_file = Mock()
    player.player.play(button, Mock())
    assert player.player.playing is button
    assert not player.player.started
    assert not player.player.handed
    player.will_play(SimpleNamespace(filename=str(path)))
    assert player.player.handed
    closed = Event()
    player.session.close = lambda *, keep_pins=False, timeout=None: closed.set()
    player.close()
    player.player.av.stop_and_clear_queue.assert_called_once()
    assert player.player.playing is button
    assert not closed.wait(0.2)
    player.ended(Mock())
    assert player.player.playing is None
    assert not player.player.handed
    assert closed.wait(2)


def test_shutdown_refuses_handed_unstarted_playback(host, tmp_path):
    player, _, _ = host
    button = audio.Button(("雨", "word"), False, 0)
    button.recording = _recording(tmp_path / "handed.wav")
    player.player.playing = button
    player.player.handed = True
    closed = Event()
    player.session.close = lambda *, keep_pins=False, timeout=None: closed.set()
    assert player.shutdown() is False
    assert player.player.playing is button
    assert not player._closing
    assert not closed.is_set()
    player.close()
    player.ended(Mock())
    assert closed.wait(2)


def test_shutdown_waits_for_started_native_playback(host, tmp_path):
    player, reviewer, _ = host
    _, show, _ = render(host, tmp_path)
    button = show.buttons[0]
    path = tmp_path / "playing.wav"
    button.recording = _recording(path)
    player.player.play(button, Mock())
    player.started(None, SimpleNamespace(filename=str(path)))
    closed = Event()
    player.session.close = lambda *, keep_pins=False, timeout=None: closed.set()
    assert player.shutdown() is False
    assert player.player.playing is button
    assert not player._closing
    assert not player._shutdown_pending
    assert player.shows[reviewer] is show
    assert not closed.wait(0.2)
    player.ended(Mock())
    assert player.player.playing is None
    assert not closed.is_set()
    assert player.shutdown() is True
    assert closed.wait(2)


def test_quit_closes_session_during_started_native_playback(host, tmp_path):
    player, _, _ = host
    _, show, _ = render(host, tmp_path)
    button = show.buttons[0]
    path = tmp_path / "playing.wav"
    button.recording = _recording(path)
    player.player.play(button, Mock())
    player.started(None, SimpleNamespace(filename=str(path)))
    calls = []
    closed = Event()

    def close(*, keep_pins=False, timeout=None):
        calls.append((keep_pins, timeout))
        closed.set()

    player.session.close = close
    player.quit()
    player.player.av.stop_and_clear_queue.assert_called_once()
    assert len(calls) == 1
    assert calls[0][0] is True
    assert 0 < calls[0][1] <= audio._SESSION_CLOSE_TIMEOUT
    assert player.player.playing is button
    assert closed.wait(2)
    with pytest.raises(RuntimeError):
        player.session.worker.submit(lambda: None)
    player.ended(Mock())
    assert player.player.playing is None


def test_quit_stops_worker_when_close_fails(host, tmp_path):
    player, _, _ = host
    _, show, _ = render(host, tmp_path)
    button = show.buttons[0]
    path = tmp_path / "playing.wav"
    button.recording = _recording(path)
    player.player.play(button, Mock())
    player.started(None, SimpleNamespace(filename=str(path)))
    calls = []

    def close(*, keep_pins=False, timeout=None):
        calls.append((keep_pins, timeout))
        raise RuntimeError("сбой закрытия")

    player.session.close = close
    player.quit()
    assert len(calls) == 2
    assert all(
        keep_pins and 0 < timeout <= audio._SESSION_CLOSE_TIMEOUT for keep_pins, timeout in calls
    )
    assert player.player.playing is button
    with pytest.raises(RuntimeError):
        player.session.worker.submit(lambda: None)


def test_quit_without_started_playback_closes_normally(tmp_path):
    av = Mock()
    player = audio.CardAudio(tmp_path, av, Timer())
    button = audio.Button(("雨", "word"), False, 0)
    player.player.playing = button
    calls = []

    def close(*, keep_pins=False, timeout=None):
        calls.append((keep_pins, timeout))

    player.session.close = close
    player.quit()
    av.stop_and_clear_queue.assert_called_once()
    assert len(calls) == 1
    assert calls[0][0] is False
    assert 0 < calls[0][1] <= audio._SESSION_CLOSE_TIMEOUT
    assert player.player.playing is None


def test_quit_bounds_exit_with_delayed_worker(tmp_path):
    script = textwrap.dedent(
        """
        import threading
        import time
        from pathlib import Path
        from types import SimpleNamespace

        from anki_toolkit.anki import card_audio

        card_audio._SESSION_CLOSE_TIMEOUT = 0.2

        class Timer:
            def __init__(self):
                self.timeout = SimpleNamespace(connect=lambda _callback: None)

            def __call__(self):
                return self

            def setSingleShot(self, _value):
                pass

            def isActive(self):
                return False

            def stop(self):
                pass

            def start(self, _delay):
                pass

            def singleShot(self, _delay, _callback):
                pass

        player = card_audio.CardAudio(
            Path("."),
            SimpleNamespace(players=[], stop_and_clear_queue=lambda: None),
            Timer,
        )
        entered = threading.Event()
        calls = []

        def delayed_close(*, keep_pins=False, timeout=None):
            calls.append((keep_pins, timeout))
            entered.set()
            time.sleep(60)

        player.session.close = delayed_close
        button = card_audio.Button(("雨", "word"), False, 0)
        button.recording = SimpleNamespace(path=Path("queued.wav"))
        player.player.playing = button
        player.player.handed = True
        player.quit()
        assert entered.wait(2)
        assert calls[0][0] is True
        assert 0 < calls[0][1] <= 0.2
        print("quit-finished")
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "quit-finished" in result.stdout


def test_partial_buttons_expire_only_missing(host, tmp_path):
    player, reviewer, timer = host
    _, show, _ = render(host, tmp_path)
    first, second = show.buttons
    player.session.submit = Mock()
    reviewer.web.evalWithCallback.call_args.args[1](
        {"present": [first.key], "visible": [first.key]}
    )
    assert first.confirmed
    assert not second.confirmed
    timer.run(2000)
    assert first.active
    assert not second.active
    assert show.visible == [first]
    late = reviewer.web.evalWithCallback.call_args.args[1]
    late({"present": [first.key, second.key], "visible": [first.key, second.key]})
    assert not second.active
    first.task.result(2)
    assert player.session.submit.call_count == 1


def test_hidden_first_button_does_not_stop_discovery_for_second(host, tmp_path):
    player, reviewer, timer = host
    _, show, _ = render(host, tmp_path)
    first, second = show.buttons
    player.session.submit = Mock()
    reviewer.web.evalWithCallback.call_args.args[1]({"present": [first.key], "visible": []})
    assert not first.active
    assert second.active
    timer.run(50)
    late = reviewer.web.evalWithCallback.call_args.args[1]
    late({"present": [first.key, second.key], "visible": [first.key, second.key]})
    assert second.confirmed
    assert show.visible == [second]
    assert second.task is not None
    second.task.result(2)
    assert player.session.submit.call_count == 1


def test_hidden_first_button_advances_waiting_native_queue(host, tmp_path):
    player, reviewer, timer = host
    tags, show, _ = render(host, tmp_path)
    first, second = show.buttons
    done = Mock()
    player.session.submit = Mock()
    player.player.play(tags[0], done)
    reviewer.web.evalWithCallback.call_args.args[1]({"present": [first.key], "visible": []})
    assert not first.active
    assert second.active
    done.assert_called_once_with()
    assert player.player.waiting is None
    late = reviewer.web.evalWithCallback.call_args.args[1]
    timer.run(2000)
    late({"present": [first.key, second.key], "visible": [first.key, second.key]})
    done.assert_called_once()
    assert player.session.submit.call_count == 0


def test_all_hidden_buttons_release_waiting_placeholder_once(host, tmp_path):
    player, reviewer, timer = host
    tags, show, _ = render(host, tmp_path)
    done = Mock()
    player.session.submit = Mock()
    player.player.play(tags[0], done)
    timer.run(2000)
    assert not any(button.active for button in show.buttons)
    done.assert_called_once_with()
    assert player.player.waiting is None
    late = reviewer.web.evalWithCallback.call_args.args[1]
    late(
        {
            "present": [button.key for button in show.buttons],
            "visible": [button.key for button in show.buttons],
        }
    )
    done.assert_called_once()
    assert player.session.submit.call_count == 0


def test_hidden_button_before_native_sound_keeps_queue_available(host, tmp_path):
    player, reviewer, timer = host
    tags, show, _ = render(host, tmp_path)
    first = show.buttons[0]
    done = Mock()
    player.session.submit = Mock()
    player.player.play(first, done)
    assert "q" in tags
    reviewer.web.evalWithCallback.call_args.args[1]({"present": [first.key], "visible": []})
    done.assert_called_once_with()
    assert player.player.waiting is None
    assert tags[1] == "q"
    timer.run(50)
    done.assert_called_once()


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("ru", "Проверьте голос и профиль. Не удалось озвучить. Повторить"),
        ("en", "Check the voice and profile. Audio generation failed. Retry"),
        ("zh-Hans", "请检查声音和配置。音频生成失败，重试"),
    ],
)
def test_button_error_titles_are_localized(monkeypatch, locale, expected):
    monkeypatch.setattr(audio, "host_locale", lambda: locale)
    button = audio.Button(("雨", "word"), False, 0, state="error", error="voice")
    assert button.title() == expected
    html = button.html()
    assert expected in html
    assert 'aria-label="' + expected + '"' in html


def test_button_unknown_error_never_exposes_technical_code(monkeypatch):
    for locale in ("ru", "en", "zh-Hans"):
        monkeypatch.setattr(audio, "host_locale", lambda locale=locale: locale)
        button = audio.Button(("雨", "word"), False, 0, state="error", error="internal_xyz")
        title = button.title()
        assert "internal_xyz" not in title
        assert audio.label("audio.failure", locale) in title
        assert audio.label("audio.error", locale) in title


@pytest.mark.parametrize(
    ("error", "key"),
    [
        ("voice", "audio.voice"),
        ("psutil", "audio.psutil"),
        ("dictionary", "audio.dictionary"),
        ("accent", "audio.pronunciation"),
        ("reading", "audio.pronunciation"),
        ("contour", "audio.pronunciation"),
        ("engine", "audio.engine"),
        ("unavailable", "audio.engine"),
        ("tool", "audio.processing"),
        ("cache", "audio.cache"),
        ("full", "audio.queue"),
    ],
)
def test_button_error_reasons_are_localized(monkeypatch, error, key):
    for locale in ("ru", "en", "zh-Hans"):
        monkeypatch.setattr(audio, "host_locale", lambda locale=locale: locale)
        button = audio.Button(("雨", "word"), False, 0, state="error", error=error)
        title = button.title()
        assert title == audio.label("audio.errorTitle", locale).format(
            reason=audio.label(key, locale).rstrip(".。"), text=audio.label("audio.error", locale)
        )
        assert ".." not in title
        assert "。。" not in title


def test_button_automatic_unknown_and_known_origin(monkeypatch):
    monkeypatch.setattr(audio, "host_locale", lambda: "en")
    known = audio.Button(
        ("雨", "word"),
        False,
        0,
        state="ready",
        recording=_recording("", "accent"),
    )
    assert "Engine-selected pitch accent" in known.title()
    unknown = audio.Button(
        ("雨", "word"),
        False,
        0,
        state="ready",
        recording=_recording("", None),
    )
    assert "Unknown pitch accent source" in unknown.title()
    explicit = audio.Button(
        ("雨", "word"),
        False,
        0,
        state="ready",
        recording=_recording(""),
    )
    assert "pitch accent" not in explicit.title()


@pytest.mark.parametrize(
    ("locale", "accent", "unknown", "pronunciation"),
    [
        (
            "ru",
            "Тональный акцент определил движок",
            "Источник тонального акцента неизвестен",
            "Не удалось воспроизвести чтение или тональный акцент",
        ),
        (
            "zh-Hans",
            "引擎选择了音高重音",
            "音高重音来源未知",
            "无法还原读音或音高重音",
        ),
    ],
)
def test_button_titles_use_consistent_pitch_accent_terminology(
    monkeypatch, locale, accent, unknown, pronunciation
):
    monkeypatch.setattr(audio, "host_locale", lambda: locale)
    assert (
        accent
        in audio.Button(
            ("雨", "word"), False, 0, state="ready", recording=_recording("", "accent")
        ).title()
    )
    assert (
        unknown
        in audio.Button(
            ("雨", "word"), False, 0, state="ready", recording=_recording("", None)
        ).title()
    )
    assert audio.label("audio.pronunciation", locale) == pronunciation


def test_shared_audio_text_limit_boundaries():
    assert AUDIO_TEXT_LIMIT == 300
    accepted = "あ" * AUDIO_TEXT_LIMIT
    rejected = "あ" * (AUDIO_TEXT_LIMIT + 1)
    assert audio.parse(f"[{accepted}]_audio") == (accepted, "sentence")
    assert audio.parse(f"[{rejected}]_audio") is None
    assert audio.REQUEST.findall(f"[{accepted}]_audio")
    assert audio.REQUEST.findall(f"[{rejected}]_audio")
    assert not audio.REQUEST.findall(f"[{'あ' * 1801}]_audio")
    assert marked(f"[{accepted}]_audio").startswith("<span data-atk-pitch-field")
    assert marked(f"[{rejected}]_audio") == f"[{rejected}]_audio"
    assert speech.analyze(default_config(), accepted, "sentence").text == accepted
    with pytest.raises(AudioError) as captured:
        speech.analyze(default_config(), rejected, "sentence")
    assert captured.value.kind == "input"
    assert str(AUDIO_TEXT_LIMIT) in str(captured.value)


def test_inline_audio_field_limit_is_named_boundary():
    base = "{雨}_audio"
    allowed = base + " " * (32768 - len(base))
    too_long = base + " " * (32769 - len(base))
    assert audio.REQUEST.findall(allowed)
    assert audio.REQUEST.findall(too_long)
    assert pitch._is_audio_field("Поле", allowed, set())
    assert not pitch._is_audio_field("Поле", too_long, set())
    assert pitch._is_audio_field("Поле", too_long, {"Поле"})
    marked = pitch._mark_field(allowed, "audio")
    assert marked.startswith('<span data-atk-pitch-field="@audio">')
    assert marked.endswith(" ")
    assert len(audio.positions(marked, False)) == 1
    assert pitch._requests({"Поле": allowed}) == {"Поле"}
    assert pitch._requests({"Поле": too_long}) == set()


def test_composite_card_limits_are_independent():
    request = "{雨}_audio"
    requests = " ".join([request] * 16)
    assert pitch._mark_field(requests, "audio").count('data-atk-pitch-field="@audio"') == 16
    over = " ".join([request] * 17)
    assert pitch._mark_field(over, "audio") == over
    fields = {f"Поле{index}": " ".join([request] * 4) for index in range(5)}
    assert pitch._requests(fields) == set(fields)
    marked = "".join(pitch._mark_field(value, "audio") for value in fields.values())
    assert len(audio.positions(marked, False)) == 20
    assert pitch._requests({f"Поле{index}": request for index in range(17)}) == set()
    assert pitch._slot_outcome([34]) == "limit"
    assert pitch._slot_outcome([32]) == "detected"


def test_composite_field_marks_audio_and_pitch_independently():
    value = "{お父さん}_audio\n{お父さん}"
    assert pitch._mark_field(value, "audio") == (
        '<span data-atk-pitch-field="@audio">{お父さん}_audio</span>\n'
        '<span data-atk-pitch-field="{お父さん}">{お父さん}</span>'
    )
    reversed_value = "{お父さん}\n{お父さん}_audio"
    assert pitch._mark_field(reversed_value, "audio") == (
        '<span data-atk-pitch-field="{お父さん}">{お父さん}</span>\n'
        '<span data-atk-pitch-field="@audio">{お父さん}_audio</span>'
    )
    with_reading = "{お父さん}_audio\nおとうさん{お父さん}"
    assert pitch._mark_field(with_reading, "front") == (
        '<span data-atk-pitch-field="@front">{お父さん}_audio</span>\n'
        '<span data-atk-pitch-field="おとうさん{お父さん}">おとうさん{お父さん}</span>'
    )
    repeated = "{雨}_audio {雨}_audio {雨} {雨} [sound:sample.wav]"
    marked = pitch._mark_field(repeated, "audio")
    assert marked.count('data-atk-pitch-field="@audio"') == 2
    assert marked.count('data-atk-pitch-field="{雨}"') == 2
    assert "[sound:sample.wav]" in marked
    assert [button.request for button in audio.positions(marked, False)] == [
        ("{雨}", "word"),
        ("{雨}", "word"),
    ]


def test_composite_field_ignores_hidden_pitch_and_enforces_limit():
    value = '<span title="{雨}">{雨}_audio</span><script>{雨}</script>{雨}'
    marked = pitch._mark_field(value, "audio")
    assert 'title="{雨}"' in marked
    assert "<script>{雨}</script>" in marked
    assert marked.count('data-atk-pitch-field="{雨}"') == 1
    assert marked.startswith(
        '<span title="{雨}"><span data-atk-pitch-field="@audio">{雨}_audio</span>'
    )
    over = "{雨}_audio " + " ".join(["{雨}"] * 17)
    limited = pitch._mark_field(over, "audio")
    assert limited.count('data-atk-pitch-field="@audio"') == 1
    assert 'data-atk-pitch-field="{雨}"' not in limited
    assert limited.count("{雨}") == 18
    over_audio = " ".join(["{雨}_audio"] * 17) + " {雨}"
    limited_audio = pitch._mark_field(over_audio, "audio")
    assert 'data-atk-pitch-field="@audio"' not in limited_audio
    assert limited_audio.count('data-atk-pitch-field="{雨}"') == 1
    invalid_audio = "{雨} {雨!}_audio"
    recovered = pitch._mark_field(invalid_audio, "audio")
    assert recovered.count('data-atk-pitch-field="{雨}"') == 1
    assert "{雨!}_audio" in recovered
    assert pitch._mark_field("текст {雨}", "audio") == "текст {雨}"


def test_card_uses_effective_personal_dictionary_when_visual_accent_disabled(host, tmp_path):
    player, reviewer, _ = host
    card = _single_card()
    card._atk_fields = {False: ("", marked("あく{空く}_audio")), True: ("", "")}
    reviewer.card = card
    DictionaryService(tmp_path).save_user_entry("空く", "あく", (1,))
    config = replace(
        default_config(),
        pitch_accent=replace(default_config().pitch_accent, enabled=False),
        dictionaries=replace(default_config().dictionaries, data_dir=None),
    )
    tags = card.render_output.return_value.question_av_tags
    player.autoplay(tags, "question", reviewer)
    player.buttons(card, "reviewQuestion", card._atk_fields[False][1], config, tmp_path)
    show = player.shows[reviewer]
    assert show.config is not None
    assert show.config.dictionaries.data_dir == str(tmp_path)
    assert speech.analyze(show.config, "あく{空く}").notation == "ア'ク"
