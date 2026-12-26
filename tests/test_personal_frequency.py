"""Контракты личной частотности, правил и сетевой установки."""

import bz2
import json
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import cast
from zipfile import ZipFile

import pytest

from anki_toolkit.anki.batch import evaluate
from anki_toolkit.anki.ui_model import UiModel
from anki_toolkit.cli.main import main
from anki_toolkit.core.config import Config
from anki_toolkit.core.errors import ConfigUnknownKeyError, ConfigValueError
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, Operation
from anki_toolkit.dictionaries.frequency import unpack
from anki_toolkit.dictionaries.user import UserArchive, UserEntry, archive_document, validated
from anki_toolkit.modules.frequency import Analyzer, Request

from .dictionary_fixtures import jmdict_file
from .test_frequency_analysis import install


def _wheel(files: dict[str, bytes]) -> bytes:
    raw = BytesIO()
    with ZipFile(raw, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return raw.getvalue()


def test_personal_priority(tmp_path, monkeypatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    word = validated("食べる", "たべる", (2,), 0)
    service.save_user_entries([word, validated("端", "はし", (), 90)])
    service.verify("user")
    service.rebuild("user")
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("食べた"))
        assert (result.status, result.score, result.evidence, result.automatic) == (
            "personal",
            0,
            (),
            False,
        )
        assert analyzer.analyze(Request("端")).status == "ambiguous"
        assert analyzer.analyze(Request("端", reading="ハシ")).score == 90
    changed = service.save_user_entry(word.term, word.reading, (1,), previous=word)
    assert changed.frequency == 0
    with pytest.raises(DictionaryError):
        service.remove_user_entry(word)
    service.save_user_entries([UserEntry("食べる", "たべる", (1,))], previous=changed)
    with service.frequency_snapshot() as view:
        assert Analyzer(view).analyze(Request("食べた")).score == 80
        from anki_toolkit.anki import batch, resolution

        answer = batch.evaluate(Analyzer(view), "端") | {"request": "端"}
        choices = resolution.options(Analyzer(view), answer, 1, "test")
        chosen = next(
            item for item in choices if item["identity"] and item["identity"]["reading"] == "はし"
        )
        assert (chosen["score"], chosen["preliminary"]) == (90, None)
        assert chosen["identity"]["origin"] == "user"


@pytest.mark.parametrize(
    ("term", "reading", "stored", "canonical", "query", "wrong"),
    (
        ("奇麗", "きれい", "(な) прилагательное", "形状詞", "na-adjective", "形容詞"),
        ("奇麗", "きれい", "на-прилагательное", "形状詞", "(な)形容词", "形容詞"),
        ("奇麗", "きれい", "形容动词", "形状詞", "形状词", "形容詞"),
        ("高い", "たかい", "i-adjective", "形容詞", "(い) прилагательное", "形状詞"),
        ("猫", "ねこ", "noun", "名詞", "существительное", "動詞"),
        ("一", "いち", "numeral", "名詞-数詞", "数词", "名詞-普通名詞-一般"),
        ("これ", "これ", "pronoun", "代名詞", "местоимение", "名詞"),
        ("食べる", "たべる", "verb", "動詞", "глагол", "名詞"),
        ("ゆっくり", "ゆっくり", "adverb", "副詞", "наречие", "名詞"),
        ("この", "この", "adnominal", "連体詞", "连体词", "副詞"),
        ("そして", "そして", "conjunction", "接続詞", "союз", "助詞"),
        ("もしもし", "もしもし", "interjection", "感動詞", "междометие", "副詞"),
        ("です", "です", "auxiliary verb", "助動詞", "вспомогательный глагол", "動詞"),
        ("は", "は", "particle", "助詞", "частица", "接続詞"),
        ("お", "お", "prefix", "接頭辞", "приставка", "接尾辞"),
        ("的", "てき", "suffix", "接尾辞", "суффикс", "接頭辞"),
    ),
)
def test_localized_personal_pos_is_canonical_for_matching(
    tmp_path: Path,
    term: str,
    reading: str,
    stored: str,
    canonical: str,
    query: str,
    wrong: str,
) -> None:
    service = DictionaryService(tmp_path)
    service.save_user_entries([validated(term, reading, (), 87, pos=stored)])
    reopened = DictionaryService(tmp_path)
    assert reopened.user_entries()[0].pos == stored
    with reopened.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for pos in (canonical, query):
            result = analyzer.analyze(Request(term, reading=reading, pos=pos))
            assert (result.status, result.score, result.reference, result.automatic) == (
                "personal",
                87,
                "user",
                False,
            )
            assert result.identity is not None
            assert result.identity.pos == canonical
        rejected = analyzer.analyze(Request(term, reading=reading, pos=wrong))
        assert rejected.status != "personal"
        assert rejected.score != 87


@pytest.mark.parametrize("conflict_score", (87, 42))
def test_personal_pos_alias_and_canonical_share_storage_key(
    tmp_path: Path, conflict_score: int
) -> None:
    service = DictionaryService(tmp_path)
    alias = validated("奇麗", "きれい", (), 87, pos="na-adjective")
    canonical = validated("奇麗", "きれい", (), conflict_score, pos="形状詞")
    assert alias.key == canonical.key
    saved = service.save_user_entries([alias])
    reopened = DictionaryService(tmp_path)
    assert reopened.user_entries() == saved
    with pytest.raises(DictionaryError) as error:
        reopened.save_user_entries([canonical])
    assert error.value.kind == ErrorKind.CONFLICT
    assert reopened.user_entries() == saved
    with reopened.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("奇麗", reading="きれい", pos="形状詞"))
        assert (result.status, result.score) == ("personal", 87)


@pytest.mark.parametrize(
    ("second_score", "status", "score"),
    ((87, "personal", 87), (42, "ambiguous", None)),
)
def test_existing_personal_pos_alias_collisions_survive_and_analyze(
    tmp_path: Path, second_score: int, status: str, score: int | None
) -> None:
    service = DictionaryService(tmp_path)
    alias = validated("奇麗", "きれい", (), 87, pos="na-adjective")
    canonical = validated("奇麗", "きれい", (), second_score, pos="形状詞")
    service._save_user_entries(None, (alias, canonical))
    reopened = DictionaryService(tmp_path)
    assert set(reopened.user_entries()) == {alias, canonical}
    with reopened.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("奇麗", reading="きれい", pos="na-adjective"))
    assert (result.status, result.score, result.automatic) == (status, score, False)
    assert len(result.candidates) == (0 if score is not None else 1)
    assert len(result.candidates) == len(set(result.candidates))
    if score is not None:
        assert result.identity is not None
        assert result.identity.pos == "形状詞"

    reopened.save_user_entries([validated("猫", "ねこ", (), 55)])
    stored = DictionaryService(tmp_path).user_entries()
    assert alias in stored
    assert canonical in stored
    assert len(stored) == 3
    with service.frequency_snapshot() as view:
        again = Analyzer(view).analyze(Request("奇麗", reading="きれい", pos="形状詞"))
    assert (again.status, again.score) == (status, score)
    assert len(again.candidates) == (0 if score is not None else 1)
    assert len(again.candidates) == len(set(again.candidates))


def test_coarse_personal_pos_retains_override_for_refined_request(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path)
    service.save_user_entries([validated("猫", "ねこ", (), 64, pos="noun")])
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for pos in (None, "名詞", "名詞-普通名詞-一般"):
            result = analyzer.analyze(Request("猫", reading="ねこ", pos=pos))
            assert (result.status, result.score, result.reference, result.automatic) == (
                "personal",
                64,
                "user",
                False,
            )
            assert result.identity is not None
            assert result.identity.pos == "名詞"
        rejected = analyzer.analyze(Request("猫", reading="ねこ", pos="動詞-一般"))
        assert rejected.status != "personal"
        assert rejected.score != 64


def test_cli_selects_legacy_personal_pos_entries_by_stored_spelling(tmp_path, capsys):
    service = DictionaryService(tmp_path)
    japanese = validated("走る", "はしる", (), 87, pos="動詞")
    english = validated("走る", "はしる", (), 42, pos="verb")
    service._save_user_entries(None, (japanese, english))

    def run(*args):
        assert main([*args, "--data-dir", str(tmp_path), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    edited = run(
        "dictionary",
        "user",
        "edit",
        "走る",
        "はしる",
        "--pos",
        "動詞",
        "--frequency",
        "33",
    )
    assert edited["entry"]["pos"] == "動詞"
    stored = DictionaryService(tmp_path).user_entries()
    assert set(stored) == {
        validated("走る", "はしる", (), 33, pos="動詞"),
        english,
    }
    removed = run("dictionary", "user", "remove", "走る", "はしる", "--pos", "verb")
    assert removed["entry"]["pos"] == "verb"
    assert DictionaryService(tmp_path).user_entries() == (
        validated("走る", "はしる", (), 33, pos="動詞"),
    )


@pytest.mark.parametrize(
    ("term", "reading", "stored", "canonical", "queries", "wrong"),
    (
        (
            "奇麗",
            "きれい",
            "(な) прилагательное-一般",
            "形状詞-一般",
            ("形状詞", "形状詞-一般", "na-adjective", "na-adjective-一般", "(な)形容词-一般"),
            "形容詞-一般",
        ),
        (
            "高い",
            "たかい",
            "i-adjective-一般",
            "形容詞-一般",
            ("形容詞", "形容詞-一般", "(い) прилагательное", "(い) прилагательное-一般"),
            "形状詞-一般",
        ),
        (
            "猫",
            "ねこ",
            "noun-普通名詞-一般",
            "名詞-普通名詞-一般",
            ("名詞", "名詞-普通名詞-一般", "существительное-普通名詞-一般"),
            "動詞-一般",
        ),
    ),
)
def test_localized_personal_pos_preserves_subtype(
    tmp_path: Path,
    term: str,
    reading: str,
    stored: str,
    canonical: str,
    queries: tuple[str, ...],
    wrong: str,
) -> None:
    service = DictionaryService(tmp_path)
    service.save_user_entries([validated(term, reading, (), 63, pos=stored)])
    reopened = DictionaryService(tmp_path)
    assert reopened.user_entries()[0].pos == stored
    with reopened.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for pos in queries:
            result = analyzer.analyze(Request(term, reading=reading, pos=pos))
            assert (result.status, result.score) == ("personal", 63)
            assert result.identity is not None
            assert result.identity.pos == canonical
        rejected = analyzer.analyze(Request(term, reading=reading, pos=wrong))
        assert rejected.status != "personal"
        assert rejected.score != 63


def test_broad_personal_record_does_not_duplicate_ambiguous_options(tmp_path, monkeypatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    service.save_user_entries([validated("端", "", (), 99)])
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("端"))
        assert result.status == "ambiguous"
        assert analyzer.candidate(result, result.candidates[0]).status != "personal"
        from anki_toolkit.anki import resolution

        answer = evaluate(analyzer, "端") | {"request": "端"}
        choices = resolution.options(analyzer, answer, 7, "session")
        ids = [item["id"] for item in choices]
        assert len(ids) == len(set(ids))
        by_reading = {
            item["identity"]["reading"]: item
            for item in choices
            if item["identity"] and item["identity"]["origin"] != "user"
        }
        assert {"はし", "はた"} <= set(by_reading)
        assert all(item["score"] != 99 for item in choices)


def test_personal_sublemma_priority_without_corpora(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path)
    service.save_user_entries(
        [
            validated("食べる", "たべる", (), 0, sublemma="A"),
            validated("端", "はし", (), 11, sublemma="A"),
        ]
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for request in (
            Request("食べる", unit="word", sublemma="A"),
            Request("食べる", reading="たべる", sublemma="A"),
            Request("食べる", sublemma="A", exact_sublemma=True),
        ):
            result = analyzer.analyze(request)
            assert (result.status, result.score, result.reference, result.automatic) == (
                "personal",
                0,
                "user",
                False,
            )
            assert result.identity is not None
            assert (result.identity.lemma, result.identity.sublemma) == ("食べる", "A")
        for request in (
            Request("食べる"),
            Request("食べる", reading="たべる"),
            Request("食べる", exact_sublemma=True),
            Request("食べる", sublemma="B"),
            Request("食べる", reading="のむ", sublemma="A"),
            Request("食べる", sublemma="A", pos="名詞"),
        ):
            result = analyzer.analyze(request)
            assert result.status != "personal"
            assert result.score != 0
        ambiguous = analyzer.analyze(Request("端", sublemma="A"))
        assert (ambiguous.status, ambiguous.score, ambiguous.identity) == (
            "ambiguous",
            None,
            None,
        )
        assert len(ambiguous.candidates) > 1
        assert all(candidate.sublemma == "A" for candidate in ambiguous.candidates)


def test_personal_units_are_distinct(tmp_path, capsys):
    service = DictionaryService(tmp_path)
    for unit, value in (("word", 0), ("expression", 91)):
        service.save_user_entries([validated("雪が降る", "", (), value, unit)])
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        conflict = analyzer.analyze(Request("雪が降る"))
        assert conflict.status == "ambiguous"
        assert conflict.identity is conflict.preliminary is conflict.score is None
        assert {c.unit for c in conflict.candidates} == {"word", "expression"}
        for candidate in conflict.candidates:
            assert candidate.origin == "user"
            assert candidate.unit in ("word", "expression")
            result = analyzer.analyze(Request(candidate.lemma, unit=candidate.unit))
            assert analyzer.candidate(conflict, candidate).score == result.score
            assert result.identity == candidate
            assert result.score == (0 if candidate.unit == "word" else 91)
        assert analyzer.positions is None
    args = ["frequency", "雪が降る", "--data-dir", str(tmp_path)]
    assert main(args) == 0
    human = capsys.readouterr().out
    assert "слово, личная запись" in human
    assert "выражение, личная запись" in human
    assert main([*args, "--json"]) == 0
    assert {c["unit"] for c in json.loads(capsys.readouterr().out)["candidates"]} == {
        "word",
        "expression",
    }


def test_cancelled_expression_index_releases_dictionary_lock(tmp_path, monkeypatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    sentences = tmp_path / "sentences.tsv"
    sentences.write_text("1\tjpn\t雨が降る。\n2\tjpn\t雪が降る。\n", encoding="utf8")
    service.import_archive(sentences, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        checks = iter((False, True))
        analyzer = Analyzer(view, Operation(cancelled=lambda: next(checks)))
        with pytest.raises(DictionaryError, match="отменена") as caught:
            analyzer.analyze(Request("雨が降る"))
        assert analyzer.positions is None
    # Anki хранит исключение фоновой задачи, поэтому traceback удерживает генератор.
    saved = service.save_user_entries([validated("猫", "ねこ", (), 12)])
    assert [item.term for item in saved] == ["猫"]
    assert caught.value.kind == ErrorKind.CANCELLED


def test_expression_index_overflow_is_not_rebuilt(tmp_path, monkeypatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    sentences = tmp_path / "sentences.tsv"
    sentences.write_text("1\tjpn\t雨が降る。\n2\tjpn\t雪が降る。\n", encoding="utf8")
    service.import_archive(sentences, source_id="tatoeba-jpn")
    calls = 0

    def overflow(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        raise DictionaryError(ErrorKind.INVALID_INPUT, "Превышен лимит индекса выражений.")

    monkeypatch.setattr("anki_toolkit.modules.frequency.Positions", overflow)
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for text in ("雨が降る", "雪が降る"):
            result = evaluate(analyzer, text)
            assert result["status"] == "error"
            assert "лимит" in (result.get("reason") or "")
        assert calls == 1
        assert analyzer._positions_error == (
            ErrorKind.INVALID_INPUT,
            "Превышен лимит индекса выражений.",
            None,
        )


def test_frequency_generations_follow_custom_jmdict_id(tmp_path):
    service = DictionaryService(tmp_path)
    first = jmdict_file(tmp_path / "first.xml", date="2026-01-01")
    second = jmdict_file(tmp_path / "second.xml", date="2026-01-02")
    service.import_archive(first, source_id="local-lex")
    with service.frequency_snapshot() as view:
        assert "local-lex" in view.generations()
        assert service.frequency_generations() == view.generations()
    token = service.frequency_generations()["local-lex"]
    service.import_archive(second, source_id="local-lex", replace_existing=True)
    with service.frequency_snapshot() as view:
        assert service.frequency_generations() == view.generations()
        assert service.frequency_generations()["local-lex"] != token
    service.remove("local-lex")
    with service.frequency_snapshot() as view:
        assert service.frequency_generations() == view.generations() == {}


def test_offline_entry(tmp_path):
    model = UiModel(tmp_path)
    for term, unit in (("記憶", "word"), ("雪が降る", "expression")):
        entry = {"term": term, "unit": unit, "reading": "", "positions": [], "frequency": 0}
        saved = model.run("saveEntry", {"entry": entry}, Operation())
        assert not saved["contours"]
        assert model.entries(term, 0, refresh=False)["entries"][0]["entry"]["frequency"] == 0
        with model.service.frequency_snapshot() as view:
            assert Analyzer(view).analyze(Request(term)).score == 0
        model.service.verify("user")
        model.run("removeEntry", {"entry": entry}, Operation())
        with model.service.frequency_snapshot() as view:
            assert Analyzer(view).analyze(Request(term)).score is None


@pytest.mark.parametrize("value", [-1, 101, False, True, 0.5, "0", None])
def test_invalid_scores(value):
    with pytest.raises(ValueError):
        validated("雨", "", (), value)


def test_keys(tmp_path):
    service = DictionaryService(tmp_path)
    one = validated("橋", "はし", (0,), 0, pos="名詞-普通名詞-一般")
    two = validated("橋", "ハシ", (), 1, pos="名詞-固有名詞-人名-姓")
    service.save_user_entries([one, two])
    with pytest.raises(DictionaryError):
        service.save_user_entry("橋", "はし", (1,))
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        assert a.analyze(Request("橋", reading="はし")).status == "ambiguous"
        assert a.analyze(Request("橋", reading="はし", pos=one.pos)).score == 0
    with pytest.raises(ValueError):
        validated("雪が降る", "ゆき", (), 1, "expression")


def test_cli(tmp_path, capsys):
    def run(*args):
        assert main([*args, "--data-dir", str(tmp_path), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    user = ("dictionary", "user")
    run(*user, "add", "記憶", "きおく", "--position", "0")
    assert run(*user, "edit", "記憶", "きおく", "--frequency", "0")["entry"]["positions"] == [0]
    assert run("frequency", "記憶")["score"] == 0
    assert run(*user, "edit", "記憶", "きおく", "--clear-accent")["entry"]["frequency"] == 0
    run(*user, "remove", "記憶", "きおく")
    run(*user, "add", "雪が降る", "--unit", "expression", "--frequency", "50")
    assert run("frequency", "雪が降る")["score"] == 50


def test_cli_refinements_require_frequency(tmp_path, capsys):
    def run(*args):
        return main([*args, "--data-dir", str(tmp_path), "--json"])

    for action in ("add", "preview"):
        assert (
            run("dictionary", "user", action, "雨", "あめ", "--position", "1", "--pos", "名詞") == 5
        )
        payload = json.loads(capsys.readouterr().out)
        assert payload["error"]["kind"] == "invalid_input"
    assert run("dictionary", "user", "list") == 0
    assert json.loads(capsys.readouterr().out)["entries"] == []

    assert (
        run(
            "dictionary",
            "user",
            "add",
            "雨",
            "あめ",
            "--position",
            "1",
            "--frequency",
            "42",
            "--pos",
            "名詞",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["entry"]["pos"] == "名詞"
    assert (
        run(
            "dictionary",
            "user",
            "edit",
            "雨",
            "あめ",
            "--clear-frequency",
            "--pos",
            "名詞",
        )
        == 0
    )
    cleared = json.loads(capsys.readouterr().out)["entry"]
    assert (cleared["frequency"], cleared["positions"], cleared["pos"]) == (None, [1], None)


def test_cli_edit_refinements(tmp_path, capsys):
    def run(*args):
        assert main([*args, "--data-dir", str(tmp_path), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    user = ("dictionary", "user")
    run(*user, "add", "雨", "あめ", "--frequency", "42", "--pos", "名詞")
    changed = run(
        *user,
        "edit",
        "雨",
        "あめ",
        "--pos",
        "名詞",
        "--new-pos",
        "動詞",
        "--frequency",
        "45",
    )["entry"]
    assert (changed["pos"], changed["frequency"]) == ("動詞", 45)
    run(*user, "edit", "雨", "あめ", "--pos", "動詞", "--new-sublemma", "雨-1")
    changed = run(
        *user,
        "edit",
        "雨",
        "あめ",
        "--pos",
        "動詞",
        "--sublemma",
        "雨-1",
        "--new-pos",
        "名詞",
    )["entry"]
    assert (changed["pos"], changed["sublemma"], changed["frequency"]) == ("名詞", "雨-1", 45)
    cleared = run(
        *user,
        "edit",
        "雨",
        "あめ",
        "--pos",
        "名詞",
        "--sublemma",
        "雨-1",
        "--clear-pos",
        "--clear-sublemma",
    )["entry"]
    assert (cleared["pos"], cleared["sublemma"], cleared["frequency"]) == (None, None, 45)
    assert (
        main(
            [
                *user,
                "edit",
                "雨",
                "あめ",
                "--new-pos",
                "動詞",
                "--clear-frequency",
                "--data-dir",
                str(tmp_path),
                "--json",
            ]
        )
        == 5
    )
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "invalid_input"


RULE = {
    "collection": "a",
    "model": "123",
    "schema": "sig",
    "name": "型",
    "source": "表",
    "targets": ["裏"],
    "prefix": "頻度::点",
}


@pytest.mark.parametrize("change", [{}, {"targets": []}, {"prefix": None}])
def test_rule_roundtrip(change):
    mapping = {"frequency": {"overwrite": True, "rules": [RULE | change]}}
    config = Config.from_mapping(mapping)
    assert config.to_mapping()["frequency"] == mapping["frequency"]
    assert Config.from_mapping(config.to_mapping()) == config
    assert not Config.from_mapping({}).frequency.rules


@pytest.mark.parametrize(
    "change",
    [
        {"targets": ["表"]},
        {"targets": ["裏", "裏"]},
        {"targets": [], "prefix": None},
        {"prefix": "x y"},
        {"prefix": "x::::y"},
        {"source": ""},
        {"model": 123},
    ],
)
def test_invalid_rule(change):
    with pytest.raises(ConfigValueError):
        Config.from_mapping({"frequency": {"rules": [RULE | change]}})
    with pytest.raises(ConfigValueError):
        Config.from_mapping({"frequency": {"rules": [RULE, RULE]}})


def test_rule_unknown_key_is_typed():
    with pytest.raises(ConfigUnknownKeyError) as captured:
        Config.from_mapping({"frequency": {"rules": [RULE | {"typo": 1}]}})
    assert captured.value.kind == "unknown_key"
    assert captured.value.parameter == "frequency.rules.typo"


def test_download(tmp_path: Path):
    class Transport:
        data = bz2.compress("1\tjpn\t雪が降る。\n".encode())

        def fetch(self, url, target, limit, operation):
            assert url.startswith("https://downloads.tatoeba.org/")
            target.write(self.data)

    transport = Transport()
    service = DictionaryService(tmp_path, _transport=transport)
    first = service.install("tatoeba-jpn").installation
    assert first.origin_confirmed
    transport.data = b"!"
    with pytest.raises(DictionaryError):
        service.install("tatoeba-jpn", replace_existing=True)
    assert service.verify("tatoeba-jpn").archive == first.archive
    model = UiModel(tmp_path)
    assert not model.sources()["priority"]
    assert len([s for s in model.sources()["sources"] if s["id"] == "tatoeba-jpn"]) == 1
    model.service.save_user_entry("雨", "あめ", (1,))
    assert model.run("priority", {"order": ["user"]}, Operation()) == ("user",)
    assert service.priority() == ("tatoeba-jpn", "user")


def test_corpora_replacement_is_bound_to_confirmed_digest(tmp_path: Path):
    class Transport:
        data = bz2.compress("1\tjpn\t雪が降る。\n".encode())

        def fetch(self, url, target, limit, operation):
            operation.check()
            target.write(self.data)

    transport = Transport()
    service = DictionaryService(tmp_path, _transport=transport)
    first = service.install("tatoeba-jpn").installation
    transport.data = bz2.compress("2\tjpn\t雨が降る。\n".encode())
    other = DictionaryService(tmp_path, _transport=transport)
    second = other.install("tatoeba-jpn", replace_existing=True).installation
    with pytest.raises(DictionaryError) as stale:
        service.install("tatoeba-jpn", replace_existing=True, expected_sha256=first.archive.sha256)
    assert stale.value.kind == "conflict"
    assert service.verify("tatoeba-jpn").archive == second.archive
    transport.data = bz2.compress("3\tjpn\t風が吹く。\n".encode())
    third = service.install(
        "tatoeba-jpn", replace_existing=True, expected_sha256=second.archive.sha256
    ).installation
    assert service.verify("tatoeba-jpn").archive == third.archive


def test_personal_archive_keeps_legacy_format_when_possible(tmp_path: Path):
    store = tmp_path / "data"
    service = DictionaryService(store)
    legacy = validated("雨", "あめ", (1,))
    service.save_user_entries([legacy])
    with sqlite3.connect(store / "archives.sqlite3") as db:
        raw = db.execute("SELECT data FROM archives").fetchone()[0]
    assert json.loads(raw) == [{"term": "雨", "reading": "あめ", "positions": [1]}]

    modern = validated("学校", "がっこう", (0,), 28)
    service.save_user_entries([modern])
    with sqlite3.connect(store / "archives.sqlite3") as db:
        raw = db.execute("SELECT data FROM archives").fetchone()[0]
    document = json.loads(raw)
    assert document["version"] == 2
    assert [item["term"] for item in document["entries"]] == ["雨", "学校"]
    assert service.user_entries() == (legacy, modern)
    assert isinstance(archive_document((legacy,)), list)
    versioned = archive_document((modern,))
    assert isinstance(versioned, dict)
    assert versioned["version"] == 2


def _user_source_capabilities(store: Path) -> list[str]:
    with sqlite3.connect(store / "archives.sqlite3") as db:
        raw = db.execute("SELECT manifest FROM sources WHERE id = 'user'").fetchone()[0]
    return json.loads(raw)["source"]["capabilities"]


def test_legacy_personal_archive_publishes_legacy_manifest(tmp_path: Path):
    store = tmp_path / "data"
    service = DictionaryService(store)
    legacy = validated("雨", "あめ", (1,))
    service.save_user_entries([legacy])
    with sqlite3.connect(store / "archives.sqlite3") as db:
        raw = db.execute("SELECT manifest FROM sources WHERE id = 'user'").fetchone()[0]
        manifest = json.loads(raw)
    assert manifest["source"] == {
        "id": "user",
        "title": "Пользовательский словарь",
        "origin": None,
        "license": None,
        "channel": "local",
        "index_url": None,
        "asset": None,
        "format": "user",
        "attribution": None,
        "capabilities": ["pitch", "readings"],
    }
    assert manifest["user_contours"] == "current"
    assert service.verify("user") == service.list()[0]

    service.remove_user_entry(legacy)
    assert _user_source_capabilities(store) == ["pitch", "readings"]
    assert service.user_entries() == ()


def test_personal_manifest_transitions_with_archive_format(tmp_path: Path):
    store = tmp_path / "data"
    service = DictionaryService(store)
    legacy = validated("雨", "あめ", (1,))
    service.save_user_entries([legacy])
    assert _user_source_capabilities(store) == ["pitch", "readings"]

    modern = validated("学校", "がっこう", (0,), 28)
    service.save_user_entries([modern])
    assert _user_source_capabilities(store) == ["pitch", "readings", "frequency"]
    with sqlite3.connect(store / "archives.sqlite3") as db:
        document = json.loads(db.execute("SELECT data FROM archives").fetchone()[0])
    assert document["version"] == 2
    assert service.user_entries() == (legacy, modern)
    assert service.verify("user").state == "installed"

    converted = service.save_user_entries(
        [UserEntry(modern.term, modern.reading, (0,))], previous=modern
    )[0]
    assert converted.frequency is None
    assert _user_source_capabilities(store) == ["pitch", "readings"]
    with sqlite3.connect(store / "archives.sqlite3") as db:
        document = json.loads(db.execute("SELECT data FROM archives").fetchone()[0])
    assert document == [
        {"term": "雨", "reading": "あめ", "positions": [1]},
        {"term": "学校", "reading": "がっこう", "positions": [0]},
    ]
    assert service.user_entries() == (legacy, converted)
    reopened = DictionaryService(store)
    assert reopened.verify("user").state == "installed"
    assert reopened.user_entries() == (legacy, converted)


@pytest.mark.parametrize(
    "capabilities",
    (["pitch", "readings"], ["pitch", "readings", "frequency"]),
)
def test_new_reader_accepts_both_user_manifests(tmp_path: Path, capabilities: list[str]):
    store = tmp_path / "data"
    service = DictionaryService(store)
    legacy = validated("雨", "あめ", (1,))
    service.save_user_entries([legacy])
    with sqlite3.connect(store / "archives.sqlite3") as db:
        raw = db.execute("SELECT manifest FROM sources WHERE id = 'user'").fetchone()[0]
        manifest = json.loads(raw)
        manifest["source"]["capabilities"] = capabilities
        db.execute(
            "UPDATE sources SET manifest = ? WHERE id = 'user'",
            (json.dumps(manifest, ensure_ascii=False),),
        )
    reopened = DictionaryService(store)
    (installed,) = reopened.list()
    assert installed.source.id == "user"
    assert installed.source.capabilities == ("pitch", "readings", "frequency")
    assert reopened.verify("user").state == "installed"
    snapshot = reopened.user_entries_snapshot()
    assert snapshot[1] == (legacy,)
    assert reopened.user_entries_snapshot(snapshot) == snapshot
    assert reopened.lookup("雨", "あめ").matches[0].source_id == "user"


def test_zip_member():
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("dir/2_cejc_frequencylist_suw_token.tsv", b"tsv")
    out = BytesIO()
    unpack("cejc-suw", data, out, Operation())
    assert out.read() == b"tsv"
    with pytest.raises(DictionaryError):
        unpack("bccwj-suw", data, out, Operation())


def test_explicit_property_removal_keeps_the_other():
    combined = validated("記憶", "きおく", (0,), 0, pos="名詞-普通名詞-一般")
    frequency_only = validated(
        combined.term, combined.reading, (), combined.frequency, pos=combined.pos
    )
    accent_only = validated(combined.term, combined.reading, combined.positions)
    assert combined.key == frequency_only.key
    assert accent_only.key == combined.pair
    assert frequency_only.frequency == 0
    assert not frequency_only.positions
    assert accent_only.frequency is None
    assert accent_only.positions == (0,)
    with pytest.raises(ValueError):
        validated("記憶", "きおく", (), None)
    with pytest.raises(ValueError):
        validated("記憶", "きおく", (0,), 0, pos="  ")
    with pytest.raises(ValueError):
        validated("記憶", "きおく", (0,), 0, unit="expression")


def test_personal_identity_requires_a_single_applicable_record(tmp_path, monkeypatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    broad = validated("端", "はし", (), 10)
    with service.frequency_snapshot() as view:
        positions = [pos for reading, pos in Analyzer(view).lexicon("端") if reading == "はし"]
    assert len(positions) == 1
    refined = validated("端", "はし", (), 20, pos=positions[0])
    service.save_user_entries([broad, refined])
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        assert analyzer.analyze(Request("端", reading="はし")).status == "ambiguous"
        assert analyzer.analyze(Request("端", reading="はし")).score is None
        assert analyzer.analyze(Request("端", reading="ハタ")).preliminary is not None
        from anki_toolkit.anki import batch, resolution

        answer = batch.evaluate(analyzer, "端") | {"request": "端"}
        choices = resolution.options(analyzer, answer, 1, "test")
        chosen = next(
            item for item in choices if item["identity"] and item["identity"]["reading"] == "はし"
        )
        assert (chosen["score"], chosen["preliminary"]) == (None, None)
    service.remove_user_entry(broad)
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("端", reading="はし"))
        assert (result.status, result.score, result.evidence, result.automatic) == (
            "personal",
            20,
            (),
            False,
        )
        assert analyzer.analyze(Request("端")).status == "ambiguous"
    service.remove_user_entry(refined)
    with service.frequency_snapshot() as view:
        assert Analyzer(view).analyze(Request("端", reading="はし")).automatic


def test_personal_records_cover_phrases_punctuation_and_lemmas(tmp_path: Path):
    service = DictionaryService(tmp_path)
    service.save_user_entries(
        [
            validated("電源を切る", "でんげんをきる", (0,), 42),
            validated("雪が降る。", "", (), 35, unit="expression"),
            validated("食べた", "たべた", (), 10, pos="名詞"),
            validated("食べる", "たべる", (), 20),
        ]
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for request in (
            Request("電源を切る"),
            Request("電源を切る", unit="word"),
        ):
            result = analyzer.analyze(request)
            assert (result.status, result.score) == ("personal", 42)
        assert analyzer.analyze(Request("雪が降る。")).score == 35
        assert analyzer.analyze(Request("食べた")).score == 20


def test_personal_frequency_survives_restart_and_legacy_archive_loads(tmp_path):
    service = DictionaryService(tmp_path)
    saved = service.save_user_entries(
        [
            validated("学校", "", (), 0, unit="expression"),
            validated("記憶", "きおく", (0,), 42),
        ]
    )
    reopened = DictionaryService(tmp_path)
    assert reopened.user_entries() == saved
    assert reopened.user_entries()[0].frequency == 0
    assert reopened.user_entries()[0].reading == ""
    reopened.verify("user")
    reopened.rebuild("user")
    assert reopened.user_entries() == saved
    legacy = BytesIO(
        json.dumps([{"term": "雨", "reading": "あめ", "positions": [1]}]).encode("utf8")
    )
    archive = UserArchive(legacy, Operation(), "current")
    assert archive.entries == (validated("雨", "あめ", (1,)),)
    assert archive.entries[0].frequency is None


def test_user_archive_rejects_unknown_entry_fields():
    base = {"term": "雨", "reading": "あめ", "positions": [1]}
    for payload in (
        [base | {"note": "лишнее"}],
        {"version": 2, "entries": [base | {"note": "лишнее"}]},
        {
            "version": 2,
            "entries": [
                base
                | {
                    "frequency": 40,
                    "unit": "word",
                    "pos": None,
                    "sublemma": None,
                    "note": "лишнее",
                }
            ],
        },
    ):
        raw = BytesIO(json.dumps(payload).encode("utf8"))
        operation = Operation()
        with pytest.raises(DictionaryError) as error:
            UserArchive(raw, operation, "current")
        assert error.value.kind == ErrorKind.INVALID_ARCHIVE


def test_user_reference_loads_frequency_fixtures(tmp_path: Path):
    from tests.e2e.user_reference import main as load_words

    path = tmp_path / "entries.json"
    path.write_text(
        json.dumps(
            [
                {"term": "学校", "frequency": 28, "source": "Частотная фикстура"},
                {
                    "term": "記憶",
                    "reading": "きおく",
                    "positions": [0],
                    "frequency": 42,
                    "source": "Комбинированная фикстура",
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = tmp_path / "data"
    load_words(path, store)
    service = DictionaryService(store)
    assert service.user_entries() == (
        validated("学校", "", (), 28),
        validated("記憶", "きおく", (0,), 42),
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        assert analyzer.analyze(Request("学校")).score == 28
        assert analyzer.analyze(Request("記憶", reading="きおく")).score == 42


def test_user_transfer_replaces_refined_and_expression_entries(tmp_path, capsys):
    directory = tmp_path / "store"
    service = DictionaryService(directory)
    service.save_user_entries(
        [
            validated("橋", "はし", (), 10, pos="名詞-普通名詞-一般"),
            validated("雪が降る", "", (), 50, unit="expression"),
        ]
    )
    exported = tmp_path / "entries.json"
    assert (
        main(
            [
                "dictionary",
                "user",
                "export",
                "--output",
                str(exported),
                "--data-dir",
                str(directory),
                "--json",
            ]
        )
        == 0
    )
    capsys.readouterr()
    document = json.loads(exported.read_text("utf8"))
    assert document["version"] == 2
    document["entries"][0]["frequency"] = 75
    document["entries"][1]["frequency"] = 60
    incoming = tmp_path / "incoming.json"
    incoming.write_text(json.dumps(document), encoding="utf8")
    code = main(
        [
            "dictionary",
            "user",
            "import",
            "--input",
            str(incoming),
            "--replace",
            "橋",
            "はし",
            "--replace",
            "雪が降る",
            "",
            "--apply",
            "--data-dir",
            str(directory),
            "--json",
        ]
    )
    assert code == 0
    assert json.loads(capsys.readouterr().out)["applied"] is True
    entries = {item.unit: item for item in service.user_entries()}
    assert entries["word"].frequency == 75
    assert entries["word"].pos == "名詞-普通名詞-一般"
    assert entries["expression"].frequency == 60


def test_morphology_errors_are_typed(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology
    from anki_toolkit.dictionaries import ErrorKind

    with monkeypatch.context() as patch:
        patch.setattr(morphology.sys, "platform", "plan9")
        with pytest.raises(DictionaryError) as unsupported:
            morphology._platform()
        assert unsupported.value.kind == ErrorKind.STORAGE_UNAVAILABLE
        assert unsupported.value.location == "sudachi"
    monkeypatch.setitem(
        morphology.sys.modules,
        "sudachipy",
        SimpleNamespace(__file__=str(tmp_path / "other" / "sudachipy" / "__init__.py")),
    )
    with pytest.raises(DictionaryError) as conflict:
        morphology._load(tmp_path / "target")
    assert conflict.value.kind == ErrorKind.CONFLICT
    assert conflict.value.location == "sudachi"


def test_morphology_analyze_waits_for_install_lock(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology

    monkeypatch.setattr(morphology, "_root", lambda: tmp_path / "missing")
    errors = []

    def run():
        try:
            morphology.analyze(
                cast(DictionaryService, SimpleNamespace()), {"text": "記憶"}, Operation()
            )
        except Exception as error:
            errors.append(error)

    assert morphology._LOCK.acquire(timeout=1)
    thread = Thread(target=run)
    thread.start()
    try:
        thread.join(0.1)
        assert thread.is_alive()
    finally:
        morphology._LOCK.release()
    thread.join(2)
    assert errors
    assert errors[0].kind == ErrorKind.STORAGE_UNAVAILABLE


def test_morphology_platform_and_root(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology

    for system, machine, expected in (
        ("win32", "AMD64", "win32"),
        ("darwin", "arm64", "darwin"),
        ("linux", "aarch64", "aarch64"),
        ("linux", "x86_64", "x86_64"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(morphology.sys, "platform", system)
            patch.setattr(morphology.platform, "machine", lambda machine=machine: machine)
            assert morphology._platform() == expected
    monkeypatch.setattr(morphology, "_platform", lambda: "win32")
    assert morphology._root().name == (
        f"sudachi-{morphology.SUDACHIPY_VERSION}-{morphology.SUDACHIDICT_VERSION}-win32"
    )

    root = tmp_path / "sudachi"
    monkeypatch.setattr(morphology, "_root", lambda: root)
    assert not morphology.installed()
    (root / "sudachidict_core" / "resources").mkdir(parents=True)
    (root / "sudachidict_core" / "resources" / "system.dic").write_bytes(b"dic")
    assert morphology.installed()


def test_morphology_install_and_integrity(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology
    from anki_toolkit.dictionaries import ErrorKind

    raw = _wheel(
        {
            "sudachidict_core/resources/system.dic": b"dic",
            "sudachidict_core/extra.py": b"extra",
        }
    )
    wheels = {
        "test": ("https://example.invalid/wheel.whl", sha256(raw).hexdigest(), len(raw)),
        "core": ("https://example.invalid/wheel.whl", sha256(raw).hexdigest(), len(raw)),
    }

    class Transport:
        def fetch(self, url, output, size, operation):
            assert url == "https://example.invalid/wheel.whl"
            assert size == len(raw)
            operation.check()
            output.write(raw)

    target = tmp_path / "target"
    monkeypatch.setattr(morphology, "_WHEELS", wheels)
    monkeypatch.setattr(morphology, "_platform", lambda: "test")
    monkeypatch.setattr(morphology, "_root", lambda: target)
    monkeypatch.setattr(morphology, "PublicTransport", Transport)
    morphology.install(Operation())
    assert (target / "sudachidict_core" / "resources" / "system.dic").read_bytes() == b"dic"
    morphology.install(Operation())
    assert target.is_dir()

    broken = dict(wheels)
    broken["test"] = (wheels["test"][0], "0" * 64, len(raw))
    monkeypatch.setattr(morphology, "_WHEELS", broken)
    with pytest.raises(DictionaryError) as error:
        morphology.install(Operation())
    assert error.value.kind == ErrorKind.INTEGRITY
    monkeypatch.setattr(morphology, "_WHEELS", wheels)
    original_rename = Path.rename

    class Denied(PermissionError):
        winerror = 5

    def denied_directory(path, destination):
        if path.name == "packages":
            raise Denied()
        return original_rename(path, destination)

    monkeypatch.setattr(Path, "rename", denied_directory)
    morphology.install(Operation())
    assert morphology.installed()
    assert (target / "sudachidict_core/resources/system.dic").read_bytes() == b"dic"

    def denied_other(path, destination):
        if path.name == "packages":
            raise PermissionError(13, "Отказано")
        return original_rename(path, destination)

    monkeypatch.setattr(Path, "rename", denied_other)
    with pytest.raises(DictionaryError) as other:
        morphology.install(Operation())
    assert other.value.kind == ErrorKind.STORAGE_UNAVAILABLE
    assert (target / "sudachidict_core/resources/system.dic").read_bytes() == b"dic"

    def denied_file(path, destination):
        if path.name == "packages":
            raise Denied()
        if path.name == "extra.py":
            raise PermissionError(13, "Отказано")
        return original_rename(path, destination)

    monkeypatch.setattr(Path, "rename", denied_file)
    with pytest.raises(DictionaryError) as partial:
        morphology.install(Operation())
    assert partial.value.kind == ErrorKind.STORAGE_UNAVAILABLE
    assert (target / "sudachidict_core/resources/system.dic").read_bytes() == b"dic"

    def fail_rename(*args):
        raise PermissionError

    monkeypatch.setattr(Path, "rename", fail_rename)
    with pytest.raises(DictionaryError) as locked:
        morphology.install(Operation())
    monkeypatch.setattr(Path, "rename", original_rename)
    assert locked.value.kind == ErrorKind.STORAGE_UNAVAILABLE
    assert locked.value.location == "sudachi"


def test_morphology_publish_errors_restore_backup(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology
    from anki_toolkit.dictionaries import ErrorKind

    raw = _wheel(
        {
            "sudachidict_core/resources/system.dic": b"new",
            "sudachidict_core/extra.py": b"new-extra",
            "sudachipy/__init__.py": b"new-sudachi",
        }
    )
    wheels = {
        key: ("https://example.invalid/wheel.whl", sha256(raw).hexdigest(), len(raw))
        for key in ("test", "core")
    }

    class Transport:
        def fetch(self, url, output, size, operation):
            assert url == "https://example.invalid/wheel.whl"
            assert size == len(raw)
            operation.check()
            output.write(raw)

    target = tmp_path / "target"
    (target / "sudachidict_core/resources").mkdir(parents=True)
    marker = target / "sudachidict_core/resources/system.dic"
    marker.write_bytes(b"old")
    monkeypatch.setattr(morphology, "_WHEELS", wheels)
    monkeypatch.setattr(morphology, "_platform", lambda: "test")
    monkeypatch.setattr(morphology, "_root", lambda: target)
    monkeypatch.setattr(morphology, "PublicTransport", Transport)
    original_rename = Path.rename
    original_walk = morphology.os.walk

    class Denied(PermissionError):
        winerror = 5

    def denied_packages(path, destination):
        if path.name == "packages":
            raise Denied()
        return original_rename(path, destination)

    def broken_walk(path, topdown=True, onerror=None, followlinks=False):
        if Path(path).name == "packages":
            assert onerror is not None
            onerror(PermissionError(13, "Отказано"))
            return
        yield from original_walk(path, topdown=topdown, onerror=onerror, followlinks=followlinks)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", denied_packages)
        patch.setattr(morphology.os, "walk", broken_walk)
        with pytest.raises(DictionaryError) as error:
            morphology.install(Operation())
        assert error.value.kind == ErrorKind.STORAGE_UNAVAILABLE
        assert marker.read_bytes() == b"old"

    rm = morphology.shutil.rmtree
    calls = 0

    def denied_extra(path, destination):
        if path.name == "packages":
            raise Denied()
        if path.name == "extra.py" or destination.name == "failed":
            raise PermissionError(13, "Занято")
        return original_rename(path, destination)

    def fail_cleanup(path, *args, **kwargs):
        nonlocal calls
        if Path(path) == target:
            calls += 1
            raise PermissionError(13, "Занято")
        return rm(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", denied_extra)
        patch.setattr(morphology.shutil, "rmtree", fail_cleanup)
        with pytest.raises(DictionaryError) as error:
            morphology.install(Operation())
        assert error.value.kind == ErrorKind.STORAGE_UNAVAILABLE
        backup = next(tmp_path.glob(".target-backup-*"))
        assert (backup / "old/sudachidict_core/resources/system.dic").read_bytes() == b"old"

    assert morphology._restore(tmp_path / "missing", tmp_path / "none", tmp_path) is False
    holder = tmp_path / "restore"
    backup = holder / "old"
    backup.mkdir(parents=True)
    (backup / "marker").write_bytes(b"old")

    def fail_backup(path, destination):
        if path == backup:
            raise PermissionError(13, "Занято")
        return original_rename(path, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail_backup)
        assert morphology._restore(tmp_path / "restored", backup, holder) is True
        assert (backup / "marker").read_bytes() == b"old"


def test_morphology_publish_stat_error_restores_backup(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology
    from anki_toolkit.dictionaries import ErrorKind

    raw = _wheel(
        {
            "sudachidict_core/resources/system.dic": b"new",
            "sudachidict_core/extra.py": b"new-extra",
            "sudachipy/__init__.py": b"new-sudachi",
        }
    )
    wheels = {
        key: ("https://example.invalid/wheel.whl", sha256(raw).hexdigest(), len(raw))
        for key in ("test", "core")
    }

    class Transport:
        def fetch(self, url, output, size, operation):
            operation.check()
            output.write(raw)

    target = tmp_path / "target"
    (target / "sudachidict_core/resources").mkdir(parents=True)
    marker = target / "sudachidict_core/resources/system.dic"
    marker.write_bytes(b"old")
    monkeypatch.setattr(morphology, "_WHEELS", wheels)
    monkeypatch.setattr(morphology, "_platform", lambda: "test")
    monkeypatch.setattr(morphology, "_root", lambda: target)
    monkeypatch.setattr(morphology, "PublicTransport", Transport)
    original_rename = Path.rename
    original_stat = Path.stat

    class Denied(PermissionError):
        winerror = 5

    def denied_packages(path, destination):
        if path.name == "packages":
            raise Denied()
        return original_rename(path, destination)

    def denied_stat(path, *args, **kwargs):
        if path.name == "extra.py":
            raise PermissionError(13, "Отказано")
        return original_stat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", denied_packages)
        patch.setattr(Path, "stat", denied_stat)
        with pytest.raises(DictionaryError) as error:
            morphology.install(Operation())
    assert error.value.kind == ErrorKind.STORAGE_UNAVAILABLE
    assert marker.read_bytes() == b"old"
    assert not (target / "sudachidict_core/extra.py").exists()


def test_morphology_load_and_analyze(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology
    from anki_toolkit.dictionaries import ErrorKind
    from anki_toolkit.modules import frequency

    monkeypatch.delitem(morphology.sys.modules, "sudachipy", raising=False)
    monkeypatch.delitem(morphology.sys.modules, "sudachidict_core", raising=False)
    imported = []
    monkeypatch.setattr(morphology, "import_module", imported.append)
    root = tmp_path / "load"
    root.mkdir()
    path = list(morphology.sys.path)
    morphology._load(root)
    assert imported == ["sudachipy", "sudachidict_core"]
    assert morphology.sys.path == path

    with pytest.raises(ValueError):
        morphology.analyze(cast(DictionaryService, None), {}, Operation())
    monkeypatch.setattr(morphology, "_root", lambda: tmp_path / "missing")
    with pytest.raises(DictionaryError) as missing:
        morphology.analyze(
            cast(DictionaryService, SimpleNamespace()), {"text": "記憶"}, Operation()
        )
    assert missing.value.kind == ErrorKind.STORAGE_UNAVAILABLE

    root = tmp_path / "installed"
    (root / "sudachidict_core/resources").mkdir(parents=True)
    (root / "sudachidict_core/resources/system.dic").write_bytes(b"dic")
    monkeypatch.setattr(morphology, "_root", lambda: root)

    def fail(_root):
        raise ImportError

    monkeypatch.setattr(morphology, "_load", fail)
    with pytest.raises(DictionaryError) as broken:
        morphology.analyze(
            cast(DictionaryService, SimpleNamespace()), {"text": "記憶"}, Operation()
        )
    assert broken.value.kind == ErrorKind.STORAGE_UNAVAILABLE

    @dataclass
    class Result:
        status: str

    class FakeAnalyzer:
        def __init__(self, view, operation, versions):
            assert versions == (morphology.SUDACHIPY_VERSION, morphology.SUDACHIDICT_VERSION)

        def analyze(self, request):
            assert request.text == "記憶"
            return Result("complete")

    monkeypatch.setattr(morphology, "_load", lambda _root: None)
    monkeypatch.setattr(frequency, "Analyzer", FakeAnalyzer)
    service = SimpleNamespace(frequency_snapshot=lambda: nullcontext(object()))
    assert morphology.analyze(cast(DictionaryService, service), {"text": "記憶"}, Operation()) == {
        "status": "complete"
    }


def test_morphology_versions_match_messages():
    from anki_toolkit.anki import morphology
    from anki_toolkit.anki.localization import MESSAGES

    for text in MESSAGES["morphInfo"].values():
        assert f"SudachiPy {morphology.SUDACHIPY_VERSION}" in text
        assert f"SudachiDict-core {morphology.SUDACHIDICT_VERSION}" in text


def test_personal_word_record_requires_matching_hints_for_automatic_expression(
    tmp_path: Path,
):
    service = DictionaryService(tmp_path)
    service.save_user_entries(
        [
            validated("電源を切る", "でんげんをきる", (), 42, pos="名詞"),
            validated("雪が降る", "", (), 35, unit="expression"),
        ]
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for reading, pos in (("ちがう", "名詞"), ("でんげんをきる", "動詞")):
            mismatched = analyzer.analyze(Request("電源を切る", reading=reading, pos=pos))
            assert mismatched.status != "personal"
            assert mismatched.score is None
        matched = analyzer.analyze(Request("電源を切る", reading="でんげんをきる", pos="名詞"))
        assert (matched.status, matched.score) == ("personal", 42)
        expression = analyzer.analyze(Request("雪が降る", reading="ゆき", pos="名詞"))
        assert (expression.status, expression.score) == ("personal", 35)
