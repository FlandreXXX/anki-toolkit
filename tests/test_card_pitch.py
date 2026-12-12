"""Контракт преобразования поля и актуальность словарного кэша карточек."""

import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from itertools import product
from pathlib import Path
from string import ascii_uppercase
from threading import Event
from types import SimpleNamespace

import pytest

from anki_toolkit.anki import card_pitch
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.dictionaries.storage import INDEX_NAME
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
        for a, b in product(ascii_uppercase, repeat=2):
            renderer.analyze(f"もんく{{文句{a}{b}}}", data, snapshot)
        assert len(renderer._cache) == 256
        assert QUERY not in renderer._cache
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
        Reviewer=object,
        Previewer=object,
        CardLayout=object,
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
    load(content, object())
    assert not content.css
    assert not content.js
    for name in card_pitch.ASSET_NAMES:
        (tmp_path / name).touch()
    load(content, object())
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
    card = SimpleNamespace(template=lambda: template)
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
    back = show("<style></style>" + a, card, "previewAnswer")
    assert len(_payloads(back)) == 3
    assert back.endswith(" 未知語")
    config["pitch_accent"]["enabled"] = False
    assert show(a, card, "clayoutAnswer") == a
    fields.clear()
    prepare(output, Context())
    assert show(q, card, "reviewQuestion") == q
    hooks.profile_will_close[0]()


def test_unconfirmed_slots_leave_anki_output_untouched() -> None:
    foreign = SimpleNamespace(field_name="Слово", filters=["custom"])
    assert card_pitch._join_nodes(["<b>", foreign, "</b>"], "") is None
    assert card_pitch._project("nonce" + QUERY + "nonce", "изменено", "nonce") == "изменено"
    assert card_pitch._project("текст", "текст", "nonce") == "текст"
    assert (
        card_pitch._requests({"Имя": "текст", "Другое": "", "Слово": "もんく&#123;文句&#125;"})
        == set()
    )
