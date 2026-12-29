"""Позиции, видимость и штатная очередь звука Anki."""

import re
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anki_toolkit.anki import card_audio as audio
from anki_toolkit.anki import card_pitch as pitch
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.core.config import default_config


def marked(value, origin="audio"):
    return pitch._audio_fields(value, origin)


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
        "{雨}",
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

    def singleShot(self, delay, callback):
        self.pending.append((delay, callback))

    def run(self, delay):
        event = next(e for e in self.pending if e[0] == delay)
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
    reviewer.web.evalWithCallback.call_args.args[1]([first.key])
    first.task.result(2)
    timer.run(25)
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


def test_manual_only_error_retry_and_replay(host, tmp_path):
    player, reviewer, timer = host
    card = reviewer.card
    card.autoplay.return_value = False
    tags, show, _ = render(host, tmp_path, True)
    assert not tags
    first, second = show.buttons
    player.session.submit = Mock(side_effect=AudioError("dictionary", "ошибка"))
    reviewer.web.evalWithCallback.call_args.args[1]([first.key, second.key])
    for button in show.buttons:
        assert button.task.exception(2)
        timer.run(25)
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
    timer.run(25)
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
    timer.run(2000)
    assert all(button.active for button in show.buttons)
    callback = reviewer.web.evalWithCallback.call_args.args[1]
    player.session.submit = Mock()
    callback([button.key for button in show.buttons])
    assert show.visible == show.buttons
    for button in show.buttons:
        button.task.result(2)
    assert player.session.submit.call_count == 2


def test_shutdown_stops_playback_and_closes_worker(tmp_path):
    av = Mock()
    player = audio.CardAudio(tmp_path, av, Timer())
    closed = Event()
    player.session.close = closed.set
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
        assert queue.close.call_args.kwargs == {"cancel": True}
        assert life.stop(timeout=0)
    finally:
        session.close()
        session.worker.shutdown()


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
    gui.reviewer_will_end.append.call_args.args[0]()
    gui.profile_will_close.append.call_args.args[0]()
    controller.session.worker.shutdown()


def test_session_ownership_and_cancellation(tmp_path, monkeypatch):
    from anki_toolkit.audio import generation, service

    queue = Mock(config=default_config())
    construct = Mock(return_value=queue)
    monkeypatch.setattr(generation, "GenerationQueue", construct)
    stop = Mock()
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
    stop.assert_called_once_with(queue.config.audio, "stop", engines=session.engines)
