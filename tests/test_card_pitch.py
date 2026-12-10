"""Контракт преобразования поля и актуальность словарного кэша карточек."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from itertools import product
from pathlib import Path
from string import ascii_uppercase
from threading import Event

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
    assert _show(renderer, " ", data) == "<section></section>"
    assert _show(renderer, '誤り <img id="attack">', data) == (
        "<section>誤り &lt;img id=&quot;attack&quot;&gt;</section>"
    )
    disabled = default_config().to_mapping()
    disabled["pitch_accent"]["enabled"] = False

    def unexpected(_service):
        raise AssertionError("Отключённый модуль открыл словарь.")

    monkeypatch.setattr(DictionaryService, "pitch_snapshot", unexpected)
    assert (
        _show(renderer, QUERY, data, Config.from_mapping(disabled)) == "<section>もんく</section>"
    )


def test_lookalikes_inside_template_code_and_comments_are_untouched(tmp_path: Path) -> None:
    data = tmp_path / "dict"
    DictionaryService(data).save_user_entry("文句", "もんく", (1,))
    field = card_pitch.pending_field(QUERY, QUERY)
    scripted = f"<!-- {field} -->\n<script>window.example = '{field}';</script>"
    scripted += f"<textarea>{field}</textarea>"
    result = card_pitch.CardPitch().show(scripted + field, default_config(), data)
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
