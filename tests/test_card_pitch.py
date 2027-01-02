"""Контракт преобразования поля и актуальность словарного кэша карточек."""

import json
import re
import shutil
import sqlite3
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from html import unescape
from itertools import product
from pathlib import Path
from string import ascii_uppercase
from threading import Event
from types import SimpleNamespace

import pytest

from anki_toolkit.anki import card_audio, card_pitch
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.diagnostics import Trace
from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.service import PitchSnapshot
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, INDEX_NAME
from tests.dictionary_fixtures import READING_ARTICLES, archive, index, jmdict_file, pitch

QUERY = "もんく{文句}"


def _show(renderer: card_pitch.CardPitch, field: str, data: Path, config: Config | None = None):
    template = f"<section>{card_pitch.pending_field(field, field)}</section>"
    return renderer.show(template, config or default_config(), data)


def _payloads(html: str) -> list[dict]:
    return [json.loads(unescape(value)) for value in re.findall(r'data-atk-pitch="([^"]*)"', html)]


def test_cached_template_refreshes_after_writes_without_mixing_scripts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "dict"
    service = DictionaryService(data)
    original = service.save_user_entry("文句", "もんく", (1,))
    renderer = card_pitch.CardPitch()
    template = card_pitch.pending_field(QUERY, QUERY)
    calls = []
    analyze = card_pitch.analyze_request

    def observe(field, snapshot):
        calls.append(field)
        return analyze(field, snapshot)

    monkeypatch.setattr(card_pitch, "analyze_request", observe)
    first = renderer.show(template + "<hr>" + template, default_config(), data)
    assert [row["tones"] for row in _payloads(first)] == [["H", "L", "L"]] * 2
    assert calls == [QUERY]
    changed = default_config().to_mapping()
    changed["display"]["high_tone_color"] = "#000000"
    second = renderer.show(template, Config.from_mapping(changed), data)
    assert _payloads(second)[0]["style"]["highColor"] == "#000000"
    assert calls == [QUERY]
    katakana = _payloads(_show(renderer, "モンク{文句}", data))[0]
    assert katakana["morae"] == ["モ", "ン", "ク"]

    other = DictionaryService(data)
    other.save_user_entry("文句", "もんく", (0,), previous=original)
    edited = renderer.show(template, default_config(), data)
    assert _payloads(edited)[0]["tones"] == ["L", "H", "H"]
    assert calls == [QUERY, "モンク{文句}", QUERY]

    missing = tmp_path / "missing"
    assert not _payloads(_show(renderer, QUERY, missing))
    DictionaryService(missing).save_user_entry("文句", "もんく", ("LHH",))
    assert _payloads(_show(renderer, QUERY, missing))[0]["following"] is None


def test_modes_order_and_fallbacks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data = tmp_path / "dict"
    renderer = card_pitch.CardPitch()
    service = DictionaryService(data)
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", READING_ARTICLES))
    service.save_user_entry("事故", "じこ", (1,))
    service.save_user_entry("工場", "こうじょう", (0,))
    for query in ("{事故}", "じこ{事故}", "*{事故}"):
        assert _payloads(_show(renderer, query, data))[0]["morae"] == ["じ", "こ"]
    partial = _show(renderer, "こうば,こうじょう{工場}", data)
    assert partial.startswith("<section>こうば ")
    assert _payloads(partial)[0]["morae"] == ["こ", "う", "じょ", "う"]
    assert _show(renderer, "{未知語}", data) == "<section>未知語</section>"
    assert _show(renderer, " ", data) == "<section> </section>"
    assert _show(renderer, '誤り <img id="attack">', data) == (
        '<section>誤り <img id="attack"></section>'
    )
    disabled = default_config().to_mapping()
    disabled["pitch_accent"]["enabled"] = False

    def unexpected(_service):
        raise AssertionError("Отключённый модуль открыл словарь.")

    monkeypatch.setattr(DictionaryService, "pitch_snapshot", unexpected)
    assert (
        _show(renderer, QUERY, data, Config.from_mapping(disabled)) == f"<section>{QUERY}</section>"
    )


def test_composite_audio_pitch_field_renders_contour_and_respects_disabled(tmp_path: Path) -> None:
    data = tmp_path / "dict"
    DictionaryService(data).save_user_entry("文句", "もんく", (1,))
    renderer = card_pitch.CardPitch()
    value = "もんく{文句}_audio\n{文句}"
    marked = card_pitch._mark_field(value, "audio")
    html = renderer.show(marked, default_config(), data)
    assert len(_payloads(html)) == 1
    assert "もんく{文句}_audio" in html
    assert "<span data-atk-pitch-field" not in html
    disabled = default_config().to_mapping()
    disabled["pitch_accent"]["enabled"] = False
    assert renderer.show(marked, Config.from_mapping(disabled), data) == value


def test_lookalikes_inside_template_code_and_comments_are_untouched(tmp_path: Path) -> None:
    data = tmp_path / "dict"
    DictionaryService(data).save_user_entry("文句", "もんく", (1,))
    scripted = f"<!-- {QUERY} -->\n<script>window.example = '{QUERY}';</script>"
    scripted += f'<textarea>{QUERY}</textarea><span title="{QUERY}">{QUERY}</span>'
    token = "nonce" + QUERY + "nonce"
    probe = scripted.replace(QUERY, token, 4) + token
    marked = card_pitch._project(probe, scripted + QUERY, "nonce")
    result = card_pitch.CardPitch().show(marked, default_config(), data)
    assert result.startswith(scripted)
    assert len(_payloads(result)) == 1


def test_same_revision_replacement_priority_index_loss_and_recovery(tmp_path: Path) -> None:
    data = tmp_path / "dict"
    service = DictionaryService(data)
    first = archive(tmp_path / "first.zip", index("same"), [pitch(1)])
    second = archive(tmp_path / "second.zip", index("same"), [pitch(0)])
    service.import_archive(first, source_id="first")
    service.import_archive(second, source_id="second")
    renderer = card_pitch.CardPitch()
    assert _payloads(_show(renderer, QUERY, data))[0]["following"] == "L"
    service.priority(("second", "first"))
    assert _payloads(_show(renderer, QUERY, data))[0]["following"] == "H"
    service.import_archive(first, source_id="second", replace_existing=True)
    assert _payloads(_show(renderer, QUERY, data))[0]["following"] == "L"
    (data / INDEX_NAME).rename(data / "saved-index")
    assert _show(renderer, QUERY, data) == "<section>もんく</section>"
    service.rebuild("second")
    assert _payloads(_show(renderer, QUERY, data))[0]["following"] == "L"
    service.remove("second")
    service.remove("first")
    assert _show(renderer, QUERY, data) == "<section>もんく</section>"


def test_many_queries_evict_oldest_without_retaining_a_connection(tmp_path: Path) -> None:
    data = tmp_path / "dict"
    service = DictionaryService(data)
    service.save_user_entry("文句", "もんく", (1,))
    renderer = card_pitch.CardPitch()
    with service.pitch_snapshot() as snapshot:
        first = renderer.analyze(QUERY, data, snapshot)
        assert renderer.analyze(QUERY, data, snapshot) is first
        for a, b in product(ascii_uppercase, repeat=2):
            renderer.analyze(f"もんく{{文句{a}{b}}}", data, snapshot)
        assert len(renderer._cache) == 256
        assert renderer.analyze(QUERY, data, snapshot) is not first
        assert renderer.analyze(QUERY, data, snapshot) == first
    service.rebuild("user")
    assert _payloads(_show(renderer, QUERY, data))[0]["following"] == "L"


def test_snapshot_never_pairs_new_generation_with_old_tones(tmp_path: Path) -> None:
    data = tmp_path / "dict"
    service = DictionaryService(data)
    original = service.save_user_entry("文句", "もんく", (1,))
    started = Event()

    def replace() -> None:
        started.set()
        DictionaryService(data).save_user_entry("文句", "もんく", (0,), previous=original)

    renderer = card_pitch.CardPitch()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with service.pitch_snapshot() as snapshot:
            mutation = pool.submit(replace)
            assert started.wait(timeout=5)
            assert renderer.analyze(QUERY, data, snapshot).readings[0].tones == ("H", "L", "L")
        mutation.result(timeout=5)
    assert _payloads(_show(renderer, QUERY, data))[0]["tones"] == ["L", "H", "H"]


def test_card_retries_one_conflicted_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "dict"
    DictionaryService(data).save_user_entry("文句", "もんく", (1,))
    snapshot = DictionaryService.pitch_snapshot
    attempts = 0

    @contextmanager
    def conflict_once(
        service: DictionaryService, *, timeout: float = 2.0
    ) -> Iterator[PitchSnapshot]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise DictionaryError(ErrorKind.CONFLICT, "Словарь менялся.")
        with snapshot(service, timeout=timeout) as value:
            yield value

    monkeypatch.setattr(DictionaryService, "pitch_snapshot", conflict_once)
    assert _payloads(_show(card_pitch.CardPitch(), QUERY, data))[0]["tones"] == ["H", "L", "L"]
    assert attempts == 2


def test_card_keeps_fallback_after_repeated_snapshot_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = 0

    def conflict(service: DictionaryService, *, timeout: float = 2.0) -> None:
        nonlocal attempts
        attempts += 1
        if attempts > 2:
            pytest.fail("После двух конфликтов ожидался возврат чтения без контура.")
        raise DictionaryError(ErrorKind.CONFLICT, "Словарь менялся.")

    data = tmp_path / "dict"
    DictionaryService(data).save_user_entry("文句", "もんく", (1,))
    renderer = card_pitch.CardPitch()
    assert _payloads(_show(renderer, QUERY, data))
    with monkeypatch.context() as scoped:
        scoped.setattr(DictionaryService, "pitch_snapshot", conflict)
        assert _show(renderer, QUERY, data) == "<section>もんく</section>"
        assert attempts == 2
    assert len(_payloads(_show(renderer, QUERY, data))) == 1


def test_card_runtime() -> None:
    node = shutil.which("node")
    assert node
    subprocess.run([node, str(Path(__file__).with_name("card_runtime.mjs"))], check=True)


def test_native_hooks_project_only_real_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks = SimpleNamespace(
        card_did_render=[],
        card_will_show=[],
        webview_will_set_content=[],
        profile_will_close=[],
        Reviewer=type("Reviewer", (), {}),
        Previewer=type("Previewer", (), {}),
        CardLayout=type("CardLayout", (), {}),
    )
    monkeypatch.setattr(card_pitch, "import_module", lambda _: hooks)
    data = tmp_path / "data"
    DictionaryService(data).save_user_entry("文句", "もんく", (1,))
    config = default_config().to_mapping()
    card_pitch.register(lambda: Config.from_mapping(config), lambda _: data, "/local", tmp_path)
    (prepare,) = hooks.card_did_render
    (show,) = hooks.card_will_show
    (load,) = hooks.webview_will_set_content
    content = SimpleNamespace(css=[], js=[])
    load(content, hooks.Reviewer())
    assert not content.css
    assert not content.js
    for name in card_pitch.ASSET_NAMES:
        (tmp_path / name).touch()
    load(content, object())
    assert not content.js
    assert not content.css
    for host in (hooks.Reviewer, hooks.Previewer, hooks.CardLayout):
        content = SimpleNamespace(css=[], js=[])
        load(content, host())
        assert content.js == ["/local/card-pitch.js"]
        assert content.css == ["/local/card-pitch.css"]
    raw = QUERY
    fields = {
        "Произвольное": raw,
        "Слово": QUERY,
        "Без тона": "{未知語}",
        "Код": "<img>{事故}",
        "Формат": "<b>{勘弁}</b>",
        "Ошибка": "a{b}",
    }
    assert set(card_pitch._requests(fields)) == {"Произвольное", "Слово", "Без тона"}
    template = {
        "qfmt": "<i>{{Произвольное}}</i>" + QUERY,
        "afmt": "{{FrontSide}}<hr>{{text:Произвольное}} {{Слово}} {{Без тона}}",
    }
    card = SimpleNamespace(ord=0, template=lambda: template)
    backend = SimpleNamespace(extract_av_tags=lambda **kw: SimpleNamespace(text=kw["text"]))

    class Context:
        _template: dict[str, str] | None = None

        def note(self):
            return fields

        def card(self):
            return card

        def col(self):
            return SimpleNamespace(_backend=backend)

        def _partially_render(self):
            assert self._template is not None
            assert self._template is not template

            def render(text: str) -> str:
                return re.sub(r"{{(?:text:)?([^{}]+)}}", lambda m: fields[m[1]], text)

            return SimpleNamespace(
                qnodes=[render(self._template["qfmt"])],
                anodes=[
                    SimpleNamespace(field_name="FrontSide", filters=[]),
                    render(self._template["afmt"].removeprefix("{{FrontSide}}")),
                ],
            )

    q = f"<i>{raw}</i>{QUERY}"
    a = q + f"<hr>{QUERY} {QUERY} {{未知語}}"
    output = SimpleNamespace(question_text=q, answer_text=a)
    prepare(output, Context())
    assert output.question_text == q
    assert output.answer_text == a
    assert "{{Произвольное}}" in template["qfmt"]
    assert fields["Произвольное"] == raw
    front = show(q, card, "reviewQuestion")
    assert front.startswith('<i><span class="anki-toolkit-pitch"')
    assert front.endswith("</i>" + QUERY)
    assert show("чужая карточка", card, "reviewQuestion") == "чужая карточка"
    hooks.mw = SimpleNamespace(prepare_card_text_for_display=lambda html: html)
    assert show("Anki " + q, card, "reviewQuestion") == "Anki " + front
    assert show("чужая карточка", card, "reviewQuestion") == "чужая карточка"
    back = show("<style></style>" + a, card, "previewAnswer")
    assert len(_payloads(back)) == 3
    assert back.endswith(" 未知語")
    config["pitch_accent"]["enabled"] = False
    assert show(a, card, "clayoutAnswer") == a
    config["pitch_accent"]["enabled"] = True
    output.answer_text += "!"
    prepare(output, Context())
    assert show(q, card, "reviewQuestion") == front
    assert (
        show(output.answer_text, card, "reviewAnswer") == back.removeprefix("<style></style>") + "!"
    )
    output.answer_text = a.replace("<hr>", "<br>")
    prepare(output, Context())
    assert show(q, card, "reviewQuestion") == front
    assert show(output.answer_text, card, "reviewAnswer") == output.answer_text
    output.question_text = q.replace("<i>", "<b>")
    output.answer_text = a
    prepare(output, Context())
    assert show(output.question_text, card, "reviewQuestion") == output.question_text
    assert show(a, card, "reviewAnswer") == back.removeprefix("<style></style>")
    output.question_text = q
    prepare(output, Context())
    with monkeypatch.context() as patch:
        patch.setattr(card_pitch.CardPitch, "show", lambda *args: 1 / 0)
        assert show(q, card, "reviewQuestion") == q
    hooks.profile_will_close[0]()
    assert show(q, card, "reviewQuestion") == q
    prepare(output, Context())
    assert show(q, card, "reviewQuestion") == front
    assert show(q, SimpleNamespace(), "reviewQuestion") == q
    monkeypatch.delattr(Context, "_partially_render")
    prepare(output, Context())
    assert show(q, card, "reviewQuestion") == q
    fields.clear()
    prepare(output, Context())
    assert show(q, card, "reviewQuestion") == q
    hooks.profile_will_close[0]()


@pytest.mark.parametrize("early", [True, False])
def test_addon_html_around_native_fields(
    tmp_path: Path, early: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = SimpleNamespace(mw=SimpleNamespace(prepare_card_text_for_display=lambda html: html))
    monkeypatch.setattr(card_pitch, "import_module", lambda _: host)
    data = tmp_path / "data"
    DictionaryService(data).save_user_entry("文句", "もんく", (1,))
    template = {"qfmt": "{{Ударение}}", "afmt": "{{FrontSide}}<hr id=answer>{{Ударение}}"}
    card = SimpleNamespace(ord=0, template=lambda: template)
    backend = SimpleNamespace(extract_av_tags=lambda **kw: SimpleNamespace(text=kw["text"]))

    class Context:
        _template = template

        def card(self):
            return card

        def note(self):
            return {"Ударение": QUERY}

        def col(self):
            return SimpleNamespace(_backend=backend)

        def _partially_render(self):
            q = self._template["qfmt"].replace("{{Ударение}}", QUERY)
            a = self._template["afmt"].removeprefix("{{FrontSide}}").replace("{{Ударение}}", QUERY)
            return SimpleNamespace(
                qnodes=[q], anodes=[SimpleNamespace(field_name="FrontSide", filters=[]), a]
            )

    renderer = card_pitch.CardPitch()

    def show(html: str, side: str = "reviewQuestion") -> str:
        return card_pitch._render_side(html, card, side, renderer, default_config, lambda _: data)

    answer = QUERY + "<hr id=answer>" + QUERY
    status = '<br><span id="FSRS_status">D: 5<br>S: 2<br>R: 95%</span>'
    output = SimpleNamespace(question_text=QUERY, answer_text=answer)
    if early:
        output.answer_text += status
    card_pitch._prepare(output, Context())
    if not early:
        output.answer_text += status
    front = show(QUERY)
    assert len(_payloads(front)) == 1
    assert show(front) == front
    assert show(output.answer_text, "reviewAnswer") == front + "<hr id=answer>" + front + status
    prefix = '<aside title="пример">もんく{文言}</aside>'
    output.question_text = prefix + QUERY + "!"
    card_pitch._prepare(output, Context())
    assert show("<b>" + output.question_text + "</b>") == "<b>" + prefix + front + "!</b>"
    foreign = card_pitch.pending_field("{別}", "{別}")
    assert show(foreign + QUERY + foreign) == foreign + front + foreign
    for left, right in (
        ('<span data-atk-pitch-field="別">', "</span>"),
        ("<!--", "-->"),
        ('<i title="', '">'),
        ("<script>", "</script>"),
        ("<svg>", "</svg>"),
        ("<style>", "</style>"),
        ("<textarea>", "</textarea>"),
        ("", QUERY),
    ):
        unsafe = left + QUERY + right
        assert show(unsafe) == unsafe
        output.question_text = unsafe
        card_pitch._prepare(output, Context())
        assert show(QUERY) == QUERY
        output.question_text = QUERY
        card_pitch._prepare(output, Context())

    # На той же карточке следующий шаблон не должен получить старые позиции.
    assert show(QUERY) == front
    template["qfmt"] = "{{text:Другое}}"
    template["afmt"] = "{{FrontSide}}"
    card_pitch._prepare(output, Context())
    assert show(QUERY) == QUERY
    assert show(output.answer_text, "reviewAnswer") == output.answer_text


def test_unsafe_slots_emit_confirm_event(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    host = SimpleNamespace(mw=SimpleNamespace(prepare_card_text_for_display=lambda html: html))
    monkeypatch.setattr(card_pitch, "import_module", lambda _: host)
    raw = QUERY
    marked = card_pitch.pending_field(raw, raw)
    card = SimpleNamespace(_atk_fields={False: (raw, marked)})
    html = f'<span data-atk-pitch-field="別">{raw}</span>'
    trace = Trace()
    token = active_trace.set(trace)
    try:
        assert (
            card_pitch._render_side(
                html,
                card,
                "reviewQuestion",
                card_pitch.CardPitch(),
                default_config,
                lambda _: tmp_path,
            )
            == html
        )
    finally:
        active_trace.reset(token)
    events = [json.loads(line) for line in trace.data.splitlines()]
    assert [event["outcome"] for event in events if event["name"] == "confirm"] == ["unsafe"]


def test_overlapping_side_and_insufficient_anchors() -> None:
    assert card_pitch._unique("ababa", "aba") is None
    assert card_pitch._unique("abc", "") is None
    for raw in ("[[type:A]]", " [[type:A]] ", "[[type:A]][[type:B]]"):
        assert card_pitch._confirmed_type_answer_side("ошибка", raw, raw) is None


def test_native_media_and_typed_answer_with_external_html(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    DictionaryService(tmp_path).save_user_entry("文句", "もんく", (1,))
    tr = SimpleNamespace(
        studying_type_answer_unknown_field=lambda val: f"Нет поля {val}",
        studying_please_run_toolsempty_cards=lambda: "Пустая карточка",
    )
    audio = '<a class="replay-button"><svg></svg></a>'
    host = SimpleNamespace(
        mw=SimpleNamespace(
            prepare_card_text_for_display=lambda h: h.replace("[anki:play:q:0]", audio)
        ),
        tr=tr,
    )
    monkeypatch.setattr(card_pitch, "import_module", lambda _: host)
    renderer = card_pitch.CardPitch()
    marked = card_pitch.pending_field(QUERY, QUERY)
    pitch = renderer.show(marked, default_config(), tmp_path)

    def show(html: str, template: str) -> str:
        side = template.replace("@", QUERY), template.replace("@", marked)
        card = SimpleNamespace(_atk_fields={True: side})
        return card_pitch._render_side(
            html, card, "reviewAnswer", renderer, default_config, lambda _: tmp_path
        )

    original = "[anki:play:q:0]" + QUERY
    assert show(original + audio + QUERY, "[anki:play:q:0]@") == original + audio + pitch
    layout = "<center><input id='typeans' type=text value='example' readonly='readonly'></center>"
    assert (
        show("!\n" + layout + "\n" + QUERY + "?", "\n[[type:Ввод]]\n@")
        == "!\n" + layout + "\n" + pitch + "?"
    )
    for control in (
        "\n<center>\n<input type=text id=typeans>\n</center>\n",
        "",
        "Нет поля Ввод",
        "Пустая карточка",
        "<center><input type=text id=typeans></center>",
    ):
        template = "[anki:play:q:0]@[[type:Ввод]]<br>"
        html = "!" + audio + QUERY + control + "<br>?"
        assert show(html, template) == "!" + audio + pitch + control + "<br>?"
    template = "@[[type:Ввод]] \n<hr id=answer> @"
    comparison = (
        f'<hr id=answer>\n<div style="font-size: 15px"><code id=typeans>{QUERY}</code></div> \n '
    )
    html = "!" + QUERY + comparison + QUERY + "?"
    assert show(html, template) == "!" + pitch + comparison + pitch + "?"
    for changed in (
        html + template.replace("@", QUERY),
        html + " " + QUERY,
        html.replace("<code", "<span"),
        html.replace(QUERY + "</code>", marked + "</code>"),
        html.replace("<hr", "чужой текст<hr"),
        "<!--" + html + "-->",
    ):
        assert show(changed, template) == changed


def test_prepare_uses_cloze_card_ordinal() -> None:
    fields = {"Текст": "{{c1::一}} {{c2::二}}", "Ударение": QUERY}
    template = {
        "ord": 0,
        "qfmt": "{{cloze:Текст}} {{Ударение}}",
        "afmt": "{{cloze:Текст}} {{Ударение}}",
    }
    card = SimpleNamespace(ord=1, template=lambda: template)
    backend = SimpleNamespace(extract_av_tags=lambda **kw: SimpleNamespace(text=kw["text"]))

    class Context:
        _template: dict[str, str | int] | None = None

        def note(self):
            return fields

        def card(self):
            return card

        def col(self):
            return SimpleNamespace(_backend=backend)

        def _partially_render(self):
            assert self._template is not None
            cloze = "一" if self._template["ord"] == 0 else "二"
            qfmt = self._template["qfmt"]
            afmt = self._template["afmt"]
            assert isinstance(qfmt, str)
            assert isinstance(afmt, str)

            def render(text: str) -> str:
                return text.replace("{{cloze:Текст}}", cloze).replace(
                    "{{Ударение}}", fields["Ударение"]
                )

            return SimpleNamespace(
                qnodes=[render(qfmt)],
                anodes=[render(afmt)],
            )

    expected = f"二 {QUERY}"
    output = SimpleNamespace(question_text=expected, answer_text=expected)
    card_pitch._prepare(output, Context())

    assert card._atk_fields[False][0] == expected
    assert card._atk_fields[True][0] == expected


def test_prepare_supports_legacy_template_delimiters() -> None:
    fields = {"Ударение": QUERY}
    template = {
        "ord": 0,
        "qfmt": "{{=<% %>=}}<%Ударение%>",
        "afmt": "{{=<% %>=}}<%Ударение%>",
    }
    card = SimpleNamespace(ord=0, template=lambda: template)
    backend = SimpleNamespace(extract_av_tags=lambda **kw: SimpleNamespace(text=kw["text"]))

    class Context:
        _template: dict[str, str | int] | None = None

        def note(self):
            return fields

        def card(self):
            return card

        def col(self):
            return SimpleNamespace(_backend=backend)

        def _partially_render(self):
            assert self._template is not None
            qfmt = self._template["qfmt"]
            afmt = self._template["afmt"]
            assert isinstance(qfmt, str)
            assert isinstance(afmt, str)

            def render(text: str) -> str:
                return text.replace("{{=<% %>=}}", "").replace("<%Ударение%>", fields["Ударение"])

            return SimpleNamespace(
                qnodes=[render(qfmt)],
                anodes=[render(afmt)],
            )

    output = SimpleNamespace(question_text=QUERY, answer_text=QUERY)
    card_pitch._prepare(output, Context())

    marked = card_pitch.pending_field(QUERY, QUERY)
    assert card._atk_fields == {False: (QUERY, marked), True: (QUERY, marked)}


@pytest.mark.parametrize(
    ("fields", "template"),
    [
        (
            {"Ударение": QUERY, "Текст": f"<b>{QUERY}_audio</b> [文。]_audio [sound:a.mp3]"},
            {
                "qfmt": "{{Ударение}} {{audio:Ударение}} {{Текст}}",
                "afmt": "{{FrontSide}}<hr id=answer>{{Текст}}",
            },
        ),
        (
            {"Текст": f"{QUERY}_audio"},
            {"qfmt": "[sound:{{Текст}}]", "afmt": "{{Текст}}"},
        ),
        (
            {"Текст": f"{QUERY}_audio"},
            {"qfmt": "[sound:{{Текст}}]", "afmt": ""},
        ),
    ],
)
def test_batch_audio_sites_match_dynamic_projection(fields, template) -> None:
    def av(text: str, question: bool) -> str:
        side = "q" if question else "a"
        index = 0

        def replace(_match):
            nonlocal index
            marker = f"[anki:play:{side}:{index}]"
            index += 1
            return marker

        return re.sub(r"\[sound:[^\]]+\]", replace, text)

    def render(text: str) -> str:
        return re.sub(
            r"{{([^{}]+)}}",
            lambda match: fields.get(match[1].removeprefix("text:").removeprefix("audio:"), ""),
            text,
        )

    def side(answer: bool) -> str:
        if not answer:
            return av(render(template["qfmt"]), True)
        body = template["afmt"]
        front = ""
        if "{{FrontSide}}" in body:
            front = side(False)
            body = body.replace("{{FrontSide}}", "")
        return av(front + render(body), False)

    card = SimpleNamespace(ord=0)
    backend = SimpleNamespace(
        extract_av_tags=lambda **kw: SimpleNamespace(text=av(kw["text"], kw["question_side"]))
    )

    class Context:
        _template = template

        def note(self):
            return fields

        def card(self):
            return card

        def col(self):
            return SimpleNamespace(_backend=backend)

        def _partially_render(self):
            qfmt = render(self._template["qfmt"])
            body = self._template["afmt"]
            nodes = []
            if body.startswith("{{FrontSide}}"):
                nodes.append(SimpleNamespace(field_name="FrontSide", filters=[]))
                body = body.removeprefix("{{FrontSide}}")
            if body:
                nodes.append(render(body))
            return SimpleNamespace(qnodes=[qfmt], anodes=nodes)

    context = Context()
    output = SimpleNamespace(question_text=side(False), answer_text=side(True))
    card_pitch._prepare(output, context)
    dynamic = {
        card_audio.parse(unescape(match[2]))
        for marked in (
            card._atk_fields.get(False, ("", ""))[1],
            card._atk_fields.get(True, ("", ""))[1],
        )
        for match in card_pitch._FIELD.finditer(marked)
        if match[1] in ("@audio", "@front")
    }
    dynamic.discard(None)
    expected = {
        card_audio.parse(raw)
        for _name, _start, _end, raw, _filtered in card_pitch.audio_sites(context)
    }
    expected.discard(None)
    assert expected == dynamic


def test_unconfirmed_slots_leave_anki_output_untouched() -> None:
    foreign = SimpleNamespace(field_name="Слово", filters=["custom"])
    assert card_pitch._join_nodes(["<b>", foreign, "</b>"], "") is None
    assert card_pitch._project("nonce" + QUERY + "nonce", "изменено", "nonce") == "изменено"
    assert card_pitch._project("текст", "текст", "nonce") == "текст"
    assert (
        card_pitch._requests({"Имя": "текст", "Другое": "", "Слово": "もんく&#123;文句&#125;"})
        == set()
    )


@pytest.mark.parametrize(
    "replacement",
    ("<center><input type=text id=typeans></center>", "<code id=typeans>совпало</code>"),
)
def test_confirmed_side_matches_anki_type_answer_filter(
    monkeypatch: pytest.MonkeyPatch, replacement: str
) -> None:
    host = SimpleNamespace(mw=SimpleNamespace(prepare_card_text_for_display=lambda html: html))
    monkeypatch.setattr(card_pitch, "import_module", lambda _: host)
    raw = "<p>текст</p> [[type:Front]]<hr>"
    marked = '<p class="pitch">текст</p> [[type:Front]]<hr>'
    html = f"<style>card</style><p>текст</p> {replacement}<hr>"

    assert card_pitch._confirmed_side(html, raw, marked) == (
        f"<p>текст</p> {replacement}<hr>",
        f'<p class="pitch">текст</p> {replacement}<hr>',
    )


@pytest.mark.parametrize("gap", ["", "\n", " \n  "])
def test_confirmed_side_keeps_separator_before_type_answer_comparison(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, gap: str
) -> None:
    host = SimpleNamespace(mw=SimpleNamespace(prepare_card_text_for_display=lambda html: html))
    monkeypatch.setattr(card_pitch, "import_module", lambda _: host)
    separator = "<hr id=answer>"
    front = "<p>поле на лицевой стороне</p>"
    raw = f"{front}[[type:Back]]{gap}{separator}{QUERY}"
    marked = f"{front}[[type:Back]]{gap}{separator}{card_pitch.pending_field(QUERY, QUERY)}"
    comparison = "<code id=typeans>совпало</code>"
    html = f"{front}{separator}{comparison}{gap}{QUERY}"
    DictionaryService(tmp_path).save_user_entry("文句", "もんく", (1,))

    confirmed = card_pitch._confirmed_side(html, raw, marked)

    assert confirmed is not None
    assert confirmed == (
        html,
        f"{front}{separator}{comparison}{gap}{card_pitch.pending_field(QUERY, QUERY)}",
    )
    assert _payloads(card_pitch.CardPitch().show(confirmed[1], default_config(), tmp_path))

    assert card_pitch._confirmed_side(front + html, raw, marked) is None
    assert card_pitch._confirmed_side(html.replace(separator, separator * 2), raw, marked) is None


def test_confirmed_side_matches_type_answer_at_side_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    host = SimpleNamespace(mw=SimpleNamespace(prepare_card_text_for_display=lambda html: html))
    monkeypatch.setattr(card_pitch, "import_module", lambda _: host)
    replacement = "<center><input type=text id=typeans></center>"
    raw = f"[[type:Front]]{QUERY}"
    marked = f"[[type:Front]]{card_pitch.pending_field(QUERY, QUERY)}"
    html = f"{replacement}{QUERY}"
    DictionaryService(tmp_path).save_user_entry("文句", "もんく", (1,))

    confirmed = card_pitch._confirmed_side(html, raw, marked)

    assert confirmed is not None
    assert confirmed[0] == html
    rendered = card_pitch.CardPitch().show(confirmed[1], default_config(), tmp_path)
    assert rendered.startswith(replacement)
    assert len(_payloads(rendered)) == 1


def test_confirmed_side_rejects_ambiguous_type_answer_anchor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = SimpleNamespace(mw=SimpleNamespace(prepare_card_text_for_display=lambda html: html))
    host.tr = SimpleNamespace(
        studying_type_answer_unknown_field=lambda val: "нет",
        studying_please_run_toolsempty_cards=lambda: "пусто",
    )
    monkeypatch.setattr(card_pitch, "import_module", lambda _: host)

    assert (
        card_pitch._confirmed_side(
            "префикс замена префикс другое окончание",
            "префикс [[type:Front]] окончание",
            "пометка [[type:Front]] окончание",
        )
        is None
    )


@pytest.mark.parametrize("filename", [ARCHIVES_NAME, INDEX_NAME])
def test_busy_snapshot_never_serves_cached_tones(tmp_path: Path, filename: str) -> None:
    service = DictionaryService(tmp_path)
    entry = service.save_user_entry("文句", "もんく", (1,))
    renderer = card_pitch.CardPitch()
    for warm in (False, True):
        if warm:
            assert _payloads(_show(renderer, QUERY, tmp_path))
        lock = sqlite3.connect(tmp_path / filename)
        try:
            lock.execute("BEGIN EXCLUSIVE")
            assert _show(renderer, QUERY, tmp_path) == "<section>もんく</section>"
        finally:
            lock.close()
    service.save_user_entry("文句", "もんく", (0,), previous=entry)
    assert _payloads(_show(renderer, QUERY, tmp_path))[0]["tones"] == ["L", "H", "H"]


def test_card_work_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = DictionaryService(tmp_path)
    service.save_user_entry("文句", "もんく", (1,))
    renderer = card_pitch.CardPitch()
    limit = card_pitch._MAX_PART
    assert card_pitch.pending_field("あ" * limit + "{語}", "元") != "元"
    for field in (
        "あ" * (limit + 1) + "{語}",
        "あ{" + "語" * (limit + 1) + "}",
        "あ" * 100000 + "{語}",
        ",".join("あ" * n for n in range(1, 34)) + "{語}",
    ):
        assert card_pitch.pending_field(field, "元") == "元"
    marker = card_pitch.pending_field(QUERY, QUERY)
    for _ in range(2):
        assert renderer.show(marker * 17, default_config(), tmp_path) == QUERY * 17
    assert len(_payloads(renderer.show(marker * 16, default_config(), tmp_path))) == 16
    assert not card_pitch._requests({str(i): QUERY for i in range(17)})
    rows = tuple(SimpleNamespace(reading="あ" * i) for i in range(1, 34))
    monkeypatch.setattr(
        card_pitch.PitchSnapshot, "lookup_readings", lambda *_: SimpleNamespace(readings=rows)
    )
    assert _show(renderer, "*{文句}", tmp_path) == "<section>*{文句}</section>"
    assert _payloads(_show(renderer, QUERY, tmp_path))


def test_card_oracle_detects_hidden_differences() -> None:
    from tests.e2e.visual import _check_card

    same = ("partial", "こうば こうじょう", [])
    expected = (*same, "multiple", ["reading_mismatch", "found"])
    for changed in ((*same, "all", expected[-1]), (*same, "multiple", ["not_found", "found"])):
        with pytest.raises(ValueError, match="GUID test"):
            _check_card("test", changed, expected)
