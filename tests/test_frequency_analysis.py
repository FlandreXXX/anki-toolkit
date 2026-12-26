"""Независимые эталоны шкалы и проверка через настоящие локальные индексы."""

import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal

import pytest

import anki_toolkit.modules.frequency as frequency_module
from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import (
    DictionaryError,
    DictionaryService,
    ErrorKind,
    Operation,
    frequency,
    storage,
)
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, INDEX_NAME
from anki_toolkit.modules.frequency import Analyzer, Identity, Request
from anki_toolkit.modules.frequency.model import Profile, Sample, calculate, points

from .dictionary_fixtures import archive, index, jmdict_file, pitch


def test_scale():
    assert [points(x) for x in (0, 0.01, 0.01001, 0.1, 1, 10, 100, 999, 1000, 1e6)] == [
        0,
        0,
        1,
        20,
        40,
        60,
        80,
        99,
        100,
        100,
    ]
    assert points(10**0.025) == 41
    assert points(1.059) == 40
    assert calculate((Sample(0, 100, 1),)).points == 0
    one = calculate((Sample(1, 1_000_000, 1),))
    assert one.points == 40
    assert one.concentration is None
    values = [
        calculate((Sample(i, 100000, 0.5), Sample(i, 100000, 0.5))).points for i in range(500)
    ]
    assert values == sorted(values)
    concentrated = calculate((Sample(0, 1_000_000, 0.5), Sample(20, 1_000_000, 0.5)))
    assert concentrated.effective_count == pytest.approx(20)
    assert concentrated.concentration == 1
    assert concentrated.smoothing == pytest.approx(0.5)
    assert concentrated.effective_pmw == pytest.approx(7.49894209)
    assert concentrated.points == 58
    extreme = calculate((Sample(0, 10**15, 0.5), Sample(2 * 10**10, 10**15, 0.5)))
    assert extreme.points == 55
    assert calculate((Sample(1, 2**63 - 1, 1),)).points == 0


def test_invalid_parameters():
    for value in (float("nan"), float("inf"), -1):
        with pytest.raises(ValueError):
            points(value)
        with pytest.raises(ValueError):
            Profile(beta=value)
        with pytest.raises(ValueError):
            Sample(0, 1, value)
    for count, total in ((-1, 1), (1, 0), (2, 1), (True, 1)):
        with pytest.raises(ValueError):
            Sample(count, total, 1)
    for samples in ((), (Sample(1, 1, 0.75),)):
        with pytest.raises(ValueError):
            calculate(samples)
    with pytest.raises(ValueError):
        Profile(k=0)
    with pytest.raises(ValueError):
        Profile(upper=0.01)


def install(
    tmp_path: Path,
    patch: pytest.MonkeyPatch,
    source: str,
    count: int,
    rows: str | None = None,
):
    path = tmp_path / f"{source}.tsv"
    default_rows = (
        f"1\tタベル\t食べる\t動詞-一般\t\t和\t{count}\t\t1\t{count}\t\n"
        "2\tキレイ\t奇麗\t形状詞-一般\t\t漢\t100\t\t2\t100\t\n"
        "3\tハシ\t端\t名詞\t\t和\t80\t\t3\t0\t\n"
        "4\tハタ\t端\t名詞\t\t和\t1\t\t4\t1\t\n"
        "5\tユキ\t雪\t名詞\t\t和\t\t\t5\t\t\n"
        "6\tアメ\t雨\t名詞\t\t和\t20\t\t6\t20\t\n"
        "7\tリンゴ\tりんご\t名詞\t\t和\t\t\t7\t\t\n"
        f"8\t\t\t\t\t\t{999799 - count}\t\t8\t0\t\n"
    )
    path.write_text(
        "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw\n"
        + (default_rows if rows is None else rows),
        encoding="utf8",
    )
    patch.setitem(
        frequency._LISTS, sha256(path.read_bytes()).hexdigest(), (frequency.CORPORA[source], "test")
    )
    service = DictionaryService(tmp_path / "data")
    service.import_archive(path)
    return service


def install_hashi(tmp_path: Path, patch: pytest.MonkeyPatch) -> DictionaryService:
    written = (
        "1\tハシ\tはし\t名詞-普通名詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tハシ\t橋\t名詞-普通名詞-一般\t\t和\t80\t\t2\t80\t\n"
        "3\tハシ\t端\t名詞-普通名詞-一般\t\t和\t50\t\t3\t50\t\n"
        "4\tハシ\t箸\t名詞-普通名詞-一般\t\t和\t20\t\t4\t20\t\n"
        "5\t\t\t\t\t\t750\t\t5\t0\t\n"
    )
    spoken = (
        "1\tハシ\tはし\t名詞-普通名詞-一般\t\t和\t102\t\t1\t102\t\n"
        "2\tハシ\t橋\t名詞-普通名詞-一般\t\t和\t82\t\t2\t82\t\n"
        "3\tハシ\t端\t名詞-普通名詞-一般\t\t和\t52\t\t3\t52\t\n"
        "4\tハシ\t箸\t名詞-普通名詞-一般\t\t和\t22\t\t4\t22\t\n"
        "5\t\t\t\t\t\t742\t\t5\t0\t\n"
    )
    service = install(tmp_path, patch, "bccwj-suw", 100, written)
    install(tmp_path, patch, "cejc-suw", 101, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>1</ent_seq><k_ele><keb>橋</keb></k_ele>"
            "<r_ele><reb>はし</reb></r_ele><sense><gloss>мост</gloss></sense></entry>"
            "<entry><ent_seq>2</ent_seq><k_ele><keb>端</keb></k_ele>"
            "<r_ele><reb>はし</reb></r_ele><sense><gloss>край</gloss></sense></entry>"
            "<entry><ent_seq>3</ent_seq><k_ele><keb>箸</keb></k_ele>"
            "<r_ele><reb>はし</reb></r_ele><sense><gloss>палочки</gloss></sense></entry>",
        )
    )
    return service


def test_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    with service.frequency_snapshot() as view:
        partial = Analyzer(view).analyze(Request("食べる"))
        assert partial.status == "preliminary"
        assert partial.score is None
        assert partial.evidence[0].weight == 1
        assert partial.reference == "bccwj-suw"
        assert partial.preliminary == 80
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<k_ele><keb>奇麗</keb></k_ele><r_ele><reb>きれい</reb></r_ele>"
            "<sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        for text in ("食べた", "食べる", "食べない", "　食べます "):
            x = a.analyze(Request(text))
            assert x.request.text == text
            assert x.score == 80
            assert x.automatic
            assert x.calculation
            assert x.calculation.pmw == pytest.approx(100.3)
            assert [e.count for e in x.evidence] == [100, 101]
        assert a.analyze(Request("端")).status == "ambiguous"
        assert a.analyze(Request("端", reading="はし")).automatic
        rare = a.analyze(Request("端", reading="ハタ"))
        assert rare.preliminary == 40
        assert not rare.automatic
        assert rare.score is None
        assert a.analyze(Request("端", reading="ねこ")).status == "unresolved"
        assert a.analyze(Request("雪")).status == "ambiguous"
        assert a.analyze(Request("りんご")).status == "incomplete"
        assert a.analyze(Request("猫")).status == "not_listed"
        assert a.analyze(Request("雪が降る", "word")).status == "unresolved"
        for text in ("綺麗", "きれい"):
            assert a.analyze(Request(text)).score == 80


def test_conjugated_compound_verb_uses_dictionary_lemma(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = (
        "1\tノリカエル\t乗り換える\t動詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\t\t\t\t\t\t999900\t\t2\t0\t\n"
    )
    spoken = (
        "1\tノリカエル\t乗り換える\t動詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\t\t\t\t\t\t999899\t\t2\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        base = a.analyze(Request("乗り換える"))
        assert base.automatic
        for text in ("乗り換えた", "乗り換えます"):
            result = a.analyze(Request(text))
            assert result.unit == "word"
            assert result.status == "complete"
            assert result.automatic
            assert result.score == base.score
            assert result.identity
            assert result.identity.lemma == "乗り換える"
            assert [e.count for e in result.evidence] == [100, 101]


def test_reading_matches_confirmed_spelling_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>80</ent_seq><k_ele><keb>空く</keb></k_ele>"
            "<k_ele><keb>明く</keb></k_ele><r_ele><reb>あく</reb></r_ele>"
            "<r_ele><reb>すく</reb></r_ele><sense><gloss>освобождаться</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        assert a.reading_matches("空く", "空く")
        assert a.reading_matches("空く", "明く")
        assert not a.reading_matches("空く", "開く")
        assert not a.reading_matches("空く", "ねこ")


@pytest.mark.parametrize(
    ("text", "lemma", "reading"),
    (("静かだった", "静か", "しずか"), ("きれいだった", "きれい", "きれい")),
)
@pytest.mark.parametrize("unit", ("auto", "word"))
def test_na_adjective_with_auxiliaries_is_a_word(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    lemma: str,
    reading: str,
    unit: Literal["auto", "word"],
) -> None:
    written = (
        "1\tシズカ\t静か\t形状詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tキレイ\tきれい\t形状詞-一般\t\t和\t100\t\t2\t100\t\n"
        "3\t\t\t\t\t\t999800\t\t3\t0\t\n"
    )
    spoken = (
        "1\tシズカ\t静か\t形状詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tキレイ\tきれい\t形状詞-一般\t\t和\t101\t\t2\t101\t\n"
        "3\t\t\t\t\t\t999798\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request(text, unit=unit))
        assert result.unit == "word"
        assert result.status == "complete"
        assert result.score == 80
        assert result.identity is not None
        assert result.identity.lemma == lemma
        assert result.identity.reading == reading


def test_expression_classification_is_unchanged(tmp_path: Path) -> None:
    with DictionaryService(tmp_path).frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for text in ("雪が降る", "楽しそう"):
            result = analyzer.analyze(Request(text))
            assert result.unit == "expression"
            assert result.identity is None


def test_missing_frequency_rows_do_not_confirm_lexical_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    rows = (
        "1\tハシ\t端\t名詞\t\t和\t100\t\t1\t100\t\n"
        "2\tナマ\t生\t名詞\t\t和\t100\t\t2\t100\t\n"
        "3\t\t\t\t\t\t999800\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    with service.frequency_snapshot() as view:
        without_jmdict = Analyzer(view).analyze(Request("端"))
        assert without_jmdict.status == "ambiguous"
        assert {"はし", "はた"} <= {c.reading for c in without_jmdict.candidates}
    install(
        tmp_path,
        monkeypatch,
        "cejc-suw",
        100,
        rows.replace("\t100\t\t1\t100", "\t101\t\t1\t101")
        .replace("\t100\t\t2\t100", "\t101\t\t2\t101")
        .replace("999800", "999798"),
    )
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>1</ent_seq><k_ele><keb>端</keb></k_ele>"
            "<r_ele><reb>はし</reb></r_ele><r_ele><reb>はた</reb></r_ele>"
            "<sense><gloss>край</gloss></sense></entry>"
            "<entry><ent_seq>2</ent_seq><k_ele><keb>生</keb></k_ele>"
            "<r_ele><reb>なま</reb></r_ele><sense><gloss>сырой</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        both = a.analyze(Request("端"))
        assert both.status == "ambiguous"
        assert not both.automatic
        assert both.score is None
        assert {c.reading for c in both.candidates} == {"はし", "はた"}
        assert all(c.pos == "名詞-普通名詞-一般" for c in both.candidates)
        assert a.analyze(Request("端", pos="名詞")).status == "ambiguous"
        assert a.analyze(Request("端", reading="はし")).score == 80
        missing_reading = a.analyze(Request("端", reading="はた"))
        assert missing_reading.status == "not_listed"
        assert missing_reading.identity
        assert missing_reading.identity.reading == "はた"
        assert missing_reading.score is None
        assert missing_reading.preliminary is None
        assert a.analyze(Request("端", reading="ねこ")).status == "unresolved"
        assert a.analyze(Request("生", pos="名詞")).score == 80
        missing_pos = a.analyze(Request("生", pos="接頭辞"))
        assert missing_pos.status == "not_listed"
        assert missing_pos.identity
        assert missing_pos.identity.pos == "接頭辞"


def test_pos_alternatives_and_subtypes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    written = (
        "1\tナマ\t生\t名詞\t\t和\t100\t\t1\t100\t\n"
        "2\tタン\t端\t名詞-普通名詞-一般\t\t和\t100\t\t2\t100\t\n"
        "3\t\t\t\t\t\t800\t\t3\t0\t\n"
    )
    spoken = (
        "1\tナマ\t生\t名詞\t\t和\t101\t\t1\t101\t\n"
        "2\tタン\t端\t名詞-普通名詞-一般\t\t和\t101\t\t2\t101\t\n"
        "3\t\t\t\t\t\t799\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>1</ent_seq><k_ele><keb>生</keb></k_ele>"
            "<r_ele><reb>なま</reb></r_ele><sense><gloss>сырой</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        raw = a.analyze(Request("生"))
        assert raw.status == "ambiguous"
        assert not raw.automatic
        assert raw.score is None
        assert {c.pos for c in raw.candidates} >= {"名詞-普通名詞-形状詞可能", "接頭辞"}
        exact = {c.pos: a.candidate(raw, c) for c in raw.candidates}
        assert exact["名詞-普通名詞-形状詞可能"].score == 100
        assert exact["接頭辞"].score is None
        assert exact["接頭辞"].identity == next(i for i in raw.candidates if i.pos == "接頭辞")
        assert a.analyze(Request("生", pos="名詞")).score == 100
        assert a.analyze(Request("生", pos="名詞-普通名詞-形状詞可能")).score == 100
        prefix = a.analyze(Request("生", pos="接頭辞"))
        assert prefix.status == "not_listed"
        assert prefix.score is None
        assert prefix.preliminary is None
        assert prefix.identity
        assert prefix.identity.pos == "接頭辞"

        tan = a.analyze(Request("端", reading="たん"))
        assert tan.status == "ambiguous"
        assert {
            "名詞-普通名詞-一般",
            "名詞-普通名詞-助数詞可能",
            "接尾辞-名詞的-一般",
        } <= {c.pos for c in tan.candidates}
        assert a.analyze(Request("端", reading="たん", pos="名詞")).status == "ambiguous"
        assert a.analyze(Request("端", reading="たん", pos="名詞-普通名詞-一般")).score == 100
        counter = a.analyze(Request("端", reading="たん", pos="名詞-普通名詞-助数詞可能"))
        assert counter.status == "not_listed"
        assert counter.score is None
        assert counter.preliminary is None


def test_sublemma_refinement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    written = (
        "1\tハシ\t端\t名詞\tA\t和\t100\t\t1\t100\t\n"
        "2\tハシ\t端\t名詞\tB\t和\t100\t\t2\t100\t\n"
        "3\t\t\t\t\t\t800\t\t3\t0\t\n"
    )
    spoken = (
        "1\tハシ\t端\t名詞\tA\t和\t101\t\t1\t101\t\n"
        "2\tハシ\t端\t名詞\tB\t和\t101\t\t2\t101\t\n"
        "3\t\t\t\t\t\t799\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    data = tmp_path / "data"
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        raw = a.analyze(Request("端", reading="はし"))
        assert raw.status == "ambiguous"
        assert raw.score is None
        assert raw.preliminary is None
        assert {c.sublemma for c in raw.candidates} == {"A", "B"}
        assert a.analyze(Request("端", reading="はし", sublemma="A")).score == 100
        assert a.analyze(Request("端", reading="はし", pos="名詞", sublemma="B")).score == 100
        assert a.analyze(Request("端", reading="はし", sublemma="C")).status == "unresolved"
    args = ["frequency", "端", "--reading", "はし", "--data-dir", str(data)]
    assert main([*args, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "ambiguous"
    assert report["score"] is None
    assert {c["sublemma"] for c in report["candidates"]} == {"A", "B"}
    assert main(args) == 0
    text = capsys.readouterr().out
    assert "Нет числовой оценки (ambiguous)." in text
    assert "A" in text
    assert "B" in text
    assert main([*args, "--sublemma", "A", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "complete"
    assert report["score"] == 100
    assert report["identity"]["sublemma"] == "A"


def test_exact_sublemma_identity_and_personal_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import Any

    from anki_toolkit.dictionaries.user import validated

    written = (
        "1\tハシ\t端\t名詞\t\t和\t100\t\t1\t100\t\n"
        "2\tハシ\t端\t名詞\tA\t和\t100\t\t2\t100\t\n"
        "3\t\t\t\t\t\t800\t\t3\t0\t\n"
    )
    spoken = (
        "1\tハシ\t端\t名詞\t\t和\t101\t\t1\t101\t\n"
        "2\tハシ\t端\t名詞\tA\t和\t101\t\t2\t101\t\n"
        "3\t\t\t\t\t\t799\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        absent = analyzer.analyze(Request("端", reading="はし", sublemma=None, exact_sublemma=True))
        assert absent.status == "complete"
        assert absent.score == 100
        assert absent.identity
        assert absent.identity.sublemma is None
        named = analyzer.analyze(Request("端", reading="はし", sublemma="A", exact_sublemma=True))
        assert named.status == "complete"
        assert named.score == 100
        assert named.identity
        assert named.identity.sublemma == "A"
        legacy = analyzer.analyze(Request("端", reading="はし", sublemma=None))
        assert legacy.status == "ambiguous"
        assert legacy.score is None
        assert {candidate.sublemma for candidate in legacy.candidates} == {None, "A"}
        with pytest.raises(DictionaryError) as error:
            analyzer.analyze(Request("端", unit="expression", exact_sublemma=True))
        assert error.value.kind == "invalid_input"
    service.save_user_entries(
        [
            validated("端", "はし", (), 42),
            validated("端", "はし", (), 24, sublemma="A"),
        ]
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        absent = analyzer.analyze(Request("端", reading="はし", sublemma=None, exact_sublemma=True))
        assert (absent.status, absent.score) == ("personal", 42)
        assert absent.identity
        assert absent.identity.sublemma is None
        named = analyzer.analyze(Request("端", reading="はし", sublemma="A", exact_sublemma=True))
        assert (named.status, named.score) == ("personal", 24)
        assert named.identity
        assert named.identity.sublemma == "A"
        legacy = analyzer.analyze(Request("端", reading="はし", sublemma=None))
        assert legacy.status == "ambiguous"
        assert legacy.score is None
    for exact in (0, 1, "true", None):
        value: Any = exact
        with pytest.raises(DictionaryError) as error:
            Request("端", exact_sublemma=value)
        assert error.value.kind == "invalid_input"


def test_lemma_refinement_selects_homonym(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = install_hashi(tmp_path, monkeypatch)
    counts = {"はし": (100, 102), "橋": (80, 82), "端": (50, 52), "箸": (20, 22)}
    base = {
        "unit": "word",
        "reading": "はし",
        "pos": "名詞-普通名詞-一般",
        "exact_sublemma": True,
    }
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        raw = analyzer.analyze(Request("はし", **base))
        assert raw.status == "ambiguous"
        assert {c.lemma for c in raw.candidates} == set(counts)
        assert all(
            (c.unit, c.reading, c.pos, c.sublemma) == ("word", "はし", "名詞-普通名詞-一般", None)
            for c in raw.candidates
        )
        for lemma, expected in counts.items():
            result = analyzer.analyze(Request("はし", **base, lemma=lemma))
            assert (result.status, result.automatic) == ("complete", True)
            assert result.identity is not None
            assert result.identity.lemma == lemma
            assert [e.count for e in result.evidence] == list(expected)
        kanji = analyzer.analyze(Request("橋", **base, lemma="橋"))
        assert (kanji.status, kanji.automatic) == ("complete", True)
        assert kanji.identity is not None
        assert kanji.identity.lemma == "橋"
        missing = analyzer.analyze(Request("はし", **base, lemma="猫"))
        assert (missing.status, missing.identity, missing.candidates) == ("unresolved", None, ())
        mismatch = analyzer.analyze(Request("橋", **base, lemma="箸"))
        assert (mismatch.status, mismatch.identity, mismatch.candidates) == (
            "unresolved",
            None,
            (),
        )
        for request in (
            Request("雪が降る", lemma="雪"),
            Request("端", unit="expression", lemma="端"),
        ):
            with pytest.raises(DictionaryError) as error:
                analyzer.analyze(request)
            assert error.value.kind == "invalid_input"
    assert Request("端", "word", "はし", "名詞", "A", True) == Request(
        "端", unit="word", reading="はし", pos="名詞", sublemma="A", exact_sublemma=True
    )
    for raw in ("", " ", "\0", "橋" * 513, 123, True):
        value: Any = raw
        with pytest.raises(DictionaryError) as error:
            Request("はし", lemma=value)
        assert error.value.kind == "invalid_input"
    assert Request("橋", lemma="橋" * 512).lemma == "橋" * 512


def test_personal_override_with_explicit_lemma(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anki_toolkit.dictionaries.user import validated

    service = install_hashi(tmp_path, monkeypatch)
    service.save_user_entries(
        [
            validated("橋", "はし", (), 71, pos="名詞-普通名詞-一般"),
            validated("箸", "はし", (), 72, pos="名詞-普通名詞-一般"),
        ]
    )
    base = {
        "unit": "word",
        "reading": "はし",
        "pos": "名詞-普通名詞-一般",
        "exact_sublemma": True,
    }
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for text in ("橋", "はし"):
            bridge = analyzer.analyze(Request(text, **base, lemma="橋"))
            assert (bridge.status, bridge.score, bridge.reference) == ("personal", 71, "user")
            assert bridge.identity is not None
            assert bridge.identity.lemma == "橋"
            chopsticks = analyzer.analyze(Request(text, **base, lemma="箸"))
            assert (chopsticks.status, chopsticks.score) == ("personal", 72)
            assert chopsticks.identity is not None
            assert chopsticks.identity.lemma == "箸"
        end = analyzer.analyze(Request("はし", **base, lemma="端"))
        assert (end.status, end.automatic) == ("complete", True)
        assert end.identity is not None
        assert end.identity.lemma == "端"


def test_equivalent_variants_aggregate_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    written = (
        "1\tキレイ\t奇麗\t形状詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tキレイ\t綺麗\t形状詞-一般\t\t和\t50\t\t2\t50\t\n"
        "3\t\t\t\t\t\t850\t\t3\t0\t\n"
    )
    spoken = (
        "1\tキレイ\t奇麗\t形状詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tキレイ\t綺麗\t形状詞-一般\t\t和\t51\t\t2\t51\t\n"
        "3\t\t\t\t\t\t849\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<k_ele><keb>奇麗</keb></k_ele><r_ele><reb>きれい</reb></r_ele>"
            "<sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    expected = calculate((Sample(150, 1000, 0.7), Sample(152, 1001, 0.3))).points
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        for text in ("綺麗", "奇麗"):
            result = a.analyze(Request(text))
            assert result.status == "complete"
            assert result.automatic
            assert result.score == expected
            assert result.identity
            assert result.identity.lemma == text
            assert [e.count for e in result.evidence] == [150, 152]
            assert [e.tokens for e in result.evidence] == [1000, 1001]
            assert len(result.candidates) == 1


def test_zero_count_is_not_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    written = "1\tハタ\t端\t名詞\t\t和\t0\t\t1\t0\t\n2\t\t\t\t\t\t1000\t\t2\t0\t\n"
    spoken = "1\tハタ\t端\t名詞\t\t和\t0\t\t1\t0\t\n2\t\t\t\t\t\t1001\t\t2\t0\t\n"
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    with service.frequency_snapshot() as view:
        one = Analyzer(view).analyze(Request("端", reading="はた", pos="名詞"))
        assert one.preliminary == 0
        assert one.reference == "bccwj-suw"
        assert one.evidence[1].count is None
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("端", reading="はた", pos="名詞"))
        assert result.status == "preliminary"
        assert result.preliminary == 0
        assert result.preliminary is not None
        assert result.score is None
        assert not result.automatic
        assert [e.count for e in result.evidence] == [0, 0]
        absent = Analyzer(view).analyze(Request("端", reading="ねこ"))
        assert absent.status == "unresolved"
        assert absent.preliminary is None


def test_equivalent_rows_with_unknown_count_stay_separate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = (
        "1\tキレイ\t奇麗\t形状詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tキレイ\t綺麗\t形状詞-一般\t\t和\t\t\t2\t\t\n"
        "3\t\t\t\t\t\t900\t\t3\t0\t\n"
    )
    spoken = (
        "1\tキレイ\t奇麗\t形状詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tキレイ\t綺麗\t形状詞-一般\t\t和\t51\t\t2\t51\t\n"
        "3\t\t\t\t\t\t849\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<k_ele><keb>奇麗</keb></k_ele><r_ele><reb>きれい</reb></r_ele>"
            "<sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("綺麗"))
        assert result.status == "ambiguous"
        assert result.score is None
        assert result.preliminary is None
        assert not result.automatic
        assert {c.lemma for c in result.candidates} == {"綺麗", "奇麗"}


def test_partial_coverage_statuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    service = DictionaryService(tmp_path / "data")
    with service.frequency_snapshot() as view:
        absent = Analyzer(view).analyze(Request("雨"))
        assert absent.status == "unavailable"
        assert absent.score is None
        assert absent.preliminary is None
        assert not absent.automatic
    install(
        tmp_path,
        monkeypatch,
        "bccwj-suw",
        100,
        "1\tネコ\t猫\t名詞\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t999800\t\t2\t0\t\n",
    )
    with service.frequency_snapshot() as view:
        mixed = Analyzer(view).analyze(Request("犬"))
        assert mixed.status == "incomplete"
        assert mixed.score is None
        assert mixed.preliminary is None
        assert not mixed.automatic
        assert [e.status for e in mixed.evidence] == ["not_listed", "unavailable"]
        observed = Analyzer(view).analyze(Request("猫"))
        assert observed.status == "preliminary"
        assert observed.score is None
        assert observed.preliminary is not None
        assert not observed.automatic
        assert [e.status for e in observed.evidence] == ["match", "unavailable"]
    install(
        tmp_path,
        monkeypatch,
        "cejc-suw",
        100,
        "1\tアメ\t雨\t名詞\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t999900\t\t2\t0\t\n",
    )
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        only_written = a.analyze(Request("猫"))
        assert only_written.status == "preliminary"
        assert not only_written.automatic
        assert only_written.score is None
        listed = a.analyze(Request("犬"))
        assert listed.status == "ambiguous"
        assert {c.reading for c in listed.candidates} == {"いぬ", "けん"}
        assert listed.score is None
        assert listed.preliminary is None
        assert not listed.automatic
        assert [e.status for e in listed.evidence] == ["not_listed", "not_listed"]
        listed_word = a.analyze(Request("犬", pos="名詞"))
        assert listed_word.status == "not_listed"
        assert listed_word.identity
        assert listed_word.identity.reading == "いぬ"
        assert listed_word.score is None
        assert listed_word.preliminary is None
        assert not listed_word.automatic
        assert [e.status for e in listed_word.evidence] == ["not_listed", "not_listed"]


def test_phrases(tmp_path: Path):
    path = tmp_path / "j.tsv"
    data = tmp_path / "data"
    service = DictionaryService(data)
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        assert a.analyze(Request("雨")).status == "unavailable"
        assert a.analyze(Request("雪が降る")).status == "unavailable"
    path.write_text(
        "1\tjpn\t雪が降る。雪が降った。\n2\tjpn\t雪が降っている。\n"
        "3\tjpn\t雪が降らない。\n4\tjpn\t雨が降る。\n5\tjpn\t大雪が降る。\n"
        "6\tjpn\t食べた。\n7\tjpn\t食べる。\n8\tjpn\t雪が。\n9\tjpn\t降る。\n"
        "10\tjpn\t部屋に入った人がいる。\n11\tjpn\t気に入った人がいる。\n",
        encoding="utf8",
    )
    service.import_archive(path, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        snow = a.analyze(Request("雪が降る"))
        assert snow.occurrences
        assert snow.occurrences.count == 4
        assert snow.occurrences.distinct_contexts == 3
        assert snow.preliminary == 100
        assert snow.score is None
        assert not snow.automatic
        index = a.positions
        verb = a.analyze(Request("食べる"))
        assert verb.preliminary == 100
        assert verb.reference == "tatoeba-sudachi-a"
        assert verb.occurrences
        assert verb.occurrences.count == 2
        assert a.analyze(Request("食べる", reading="ちがう")).preliminary is None
        assert a.analyze(Request("食べる", pos="noun")).preliminary is None
        assert a.analyze(Request("乗り換える")).unit == "word"
        explicit = a.analyze(Request("乗り換える", "expression"))
        assert len(explicit.sequence) == 2
        assert explicit.status == "insufficient"
        rain = a.analyze(Request("雨が降る"))
        assert rain.occurrences
        assert rain.occurrences.count == 1
        assert rain.removal_floor == 0
        assert a.positions is index
        assert a.analyze(Request("雨", "expression")).status == "unresolved"
        assert a.analyze(Request("雪！")).status == "unresolved"
        assert a.analyze(Request("山に登る")).status == "insufficient"
        form = a.analyze(Request("食べた", "expression"))
        assert form.occurrences
        assert form.occurrences.count == 1
        entered = a.analyze(Request("入った人"))
        assert entered.occurrences
        assert entered.occurrences.count == 1
        assert a.analyze(Request("雨が降る", pos="名詞")).preliminary == rain.preliminary
        with pytest.raises(DictionaryError):
            a.analyze(Request("雨が降る", "expression", pos="名詞"))
        with pytest.raises(DictionaryError) as error:
            a.analyze(Request("雨が降る", sublemma="A"))
        assert error.value.kind == "invalid_input"
        checks = iter((False, True))
        interrupted = Analyzer(view, Operation(cancelled=lambda: next(checks)))
        with pytest.raises(DictionaryError, match="отменена"):
            interrupted.analyze(Request("雨が降る"))
        assert interrupted.positions is None
    with pytest.raises(DictionaryError, match="закрыт"):
        a.analyze(Request("雪が降る"))
    path.write_text("1\tjpn\t雨が降る。\n", encoding="utf8")
    service.import_archive(path, source_id="tatoeba-jpn", replace_existing=True)
    with service.frequency_snapshot() as view:
        new = Analyzer(view).analyze(Request("雪が降る"))
        assert new.revisions != snow.revisions
        assert new.preliminary is None


def test_candidate_uses_tatoeba_fallback_for_matching_variant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    sentences = tmp_path / "sentences.tsv"
    sentences.write_text(
        "1\tjpn\t犬と猫がいる。\n2\tjpn\t犬が好き。\n",
        encoding="utf8",
    )
    service.import_archive(sentences, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("犬"))
        assert result.status == "ambiguous"
        target = next(
            candidate
            for candidate in result.candidates
            if candidate.reading == "いぬ" and candidate.pos == "名詞-普通名詞-一般"
        )
        selected = analyzer.candidate(result, target)
        assert selected.status == "preliminary"
        assert selected.reference == "tatoeba-sudachi-a"
        assert selected.preliminary is not None
        other = next(candidate for candidate in result.candidates if candidate.reading == "けん")
        assert analyzer.candidate(result, other).preliminary is None


@pytest.mark.parametrize("kind", (ErrorKind.STORAGE_UNAVAILABLE, ErrorKind.INVALID_INPUT))
def test_word_tatoeba_index_failure_preserves_original_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: ErrorKind
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    sentences = tmp_path / "sentences.tsv"
    sentences.write_text("1\tjpn\t犬と猫がいる。\n", encoding="utf8")
    service.import_archive(sentences, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        calls = 0

        def fail(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            raise DictionaryError(kind, "Сбой индекса Tatoeba.")

        monkeypatch.setattr(frequency_module, "Positions", fail)
        result = analyzer.analyze(Request("猫"))
        assert result.status == "not_listed"
        assert result.score is None
        assert result.preliminary is None
        from anki_toolkit.anki import batch

        assert batch.evaluate(analyzer, "猫")["status"] == "not_listed"
        assert calls == 1


def test_word_tatoeba_index_failure_does_not_swallow_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    sentences = tmp_path / "sentences.tsv"
    sentences.write_text("1\tjpn\t犬と猫がいる。\n", encoding="utf8")
    service.import_archive(sentences, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)

        def cancel(*_args, **_kwargs):
            raise DictionaryError(ErrorKind.CANCELLED, "Отменено.")

        monkeypatch.setattr(frequency_module, "Positions", cancel)
        with pytest.raises(DictionaryError) as caught:
            analyzer.analyze(Request("猫"))
        assert caught.value.kind == ErrorKind.CANCELLED


def test_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch):
    args = ["--data-dir", str(tmp_path / "data")]
    assert main(["frequency", " ", "--json", *args]) == 5
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "invalid_input"
    install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    assert main(["frequency", "食べた", "--json", *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["score"] == 80
    assert result["identity"]["lemma"] == "食べる"
    assert main(["frequency", "食べた", *args]) == 0
    assert "Оценка — 80" in capsys.readouterr().out
    assert main(["frequency", "端", "--reading", "ハタ", *args]) == 0
    output = capsys.readouterr().out
    assert "Предварительно — 40" in output
    assert "Оценка —" not in output
    for text, option, expected in (
        ("端", None, "ambiguous"),
        ("端", ["--reading", "ねこ"], "unresolved"),
        ("猫", None, "not_listed"),
        ("りんご", None, "incomplete"),
        ("雪が降る", None, "unavailable"),
    ):
        command = ["frequency", text, *(option or []), *args]
        assert main(command) == 0
        output = capsys.readouterr().out
        assert "Предварительно" not in output
        assert "Оценка —" not in output
        assert f"Нет числовой оценки ({expected})." in output
    assert main(["frequency", "端", "--json", *args]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "ambiguous"
    assert result["score"] is None
    assert result["preliminary"] is None


def test_broad_corpus_pos_reaches_full_pos_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = "1\tタン\t端\t名詞\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t900\t\t2\t0\t\n"
    spoken = "1\tタン\t端\t名詞\t\t和\t101\t\t1\t101\t\n2\t\t\t\t\t\t899\t\t2\t0\t\n"
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        assert a.analyze(Request("端", reading="たん")).status == "ambiguous"
        for pos in ("名詞-普通名詞-一般", "名詞-普通名詞-助数詞可能"):
            result = a.analyze(Request("端", reading="たん", pos=pos))
            assert result.status == "incomplete"
            assert result.score is None
            assert result.preliminary is None
            assert not result.automatic
            assert result.identity
            assert result.identity.pos == pos
            assert {e.status for e in result.evidence} == {"unknown"}
            assert all(e.count is None and e.tokens for e in result.evidence)
        missing = a.analyze(Request("端", reading="たん", pos="接尾辞-名詞的-一般"))
        assert missing.status == "not_listed"


@pytest.mark.parametrize(
    ("canonical", "aliases"),
    (
        ("名詞", ("名詞", "noun", "существительное", "имя существительное", "名词")),
        (
            "名詞-数詞",
            ("数詞", "numeral", "числительное", "имя числительное", "数词"),
        ),
        ("代名詞", ("代名詞", "pronoun", "местоимение", "代词", "代名词")),
        (
            "形状詞",
            (
                "形状詞",
                "形容動詞",
                "形容动词",
                "形状词",
                "(な) прилагательное",
                "な-прилагательное",
                "на-прилагательное",
                "полуприлагательное",
                "adjectival",
                "adjectival noun",
                "na-adjective",
                "(na) adjective",
                "な形容詞",
                "ナ形容詞",
                "な形容词",
                "(な)形容词",
            ),
        ),
        (
            "形容詞",
            (
                "形容詞",
                "adjective",
                "прилагательное",
                "имя прилагательное",
                "(い) прилагательное",
                "い-прилагательное",
                "i-adjective",
                "(i) adjective",
                "(い) adjective",
                "い形容詞",
                "い形容词",
                "(い)形容词",
                "形容词",
            ),
        ),
        (
            "連体詞",
            (
                "連体詞",
                "連體詞",
                "连体词",
                "adnominal",
                "adnominal adjective",
                "адноминальное прилагательное",
            ),
        ),
        ("副詞", ("副詞", "adverb", "наречие", "副词")),
        (
            "接続詞",
            ("接続詞", "conjunction", "союз", "连词", "接续词"),
        ),
        (
            "感動詞",
            ("感動詞", "間投詞", "interjection", "междометие", "感叹词", "感动词"),
        ),
        ("動詞", ("動詞", "verb", "глагол", "动词")),
        (
            "助動詞",
            (
                "助動詞",
                "auxiliary verb",
                "auxiliary",
                "вспомогательный глагол",
                "助动词",
            ),
        ),
        ("助詞", ("助詞", "particle", "частица", "助词")),
        (
            "接頭辞",
            (
                "接頭辞",
                "接頭詞",
                "接頭語",
                "prefix",
                "приставка",
                "префикс",
                "接头词",
                "前缀",
            ),
        ),
        (
            "接尾辞",
            (
                "接尾辞",
                "接尾詞",
                "接尾語",
                "suffix",
                "суффикс",
                "接尾词",
                "后缀",
            ),
        ),
        (
            "補助記号",
            (
                "補助記号",
                "辅助符号",
                "supplementary symbol",
                "дополнительный знак",
                "знак препинания",
            ),
        ),
        (
            "記号",
            ("記号", "記號", "符号", "记号", "symbol", "sign", "символ", "знак"),
        ),
        ("空白", ("空白", "whitespace", "space", "blank", "пробел", "空格")),
        (
            "連語",
            ("連語", "phrase", "collocation", "словосочетание", "词组"),
        ),
    ),
)
def test_localized_pos_aliases(canonical: str, aliases: tuple[str, ...]) -> None:
    for alias in aliases:
        assert Request("語", pos=alias).pos == canonical
        assert Identity("語", None, alias, None).pos == canonical


def test_localized_pos_subtype_is_preserved() -> None:
    assert Request("語", pos="形容動詞-一般").pos == "形状詞-一般"
    assert Request("語", pos="(な) прилагательное-一般").pos == "形状詞-一般"
    assert Request("語", pos="i-adjective-一般").pos == "形容詞-一般"
    assert Request("語", pos="名詞-普通名詞-一般").pos == "名詞-普通名詞-一般"
    assert Identity("語", None, "形容動詞-一般", None).pos == "形状詞-一般"
    assert Identity("語", None, "(な) прилагательное-一般", None).pos == "形状詞-一般"
    assert Identity("語", None, "i-adjective-一般", None).pos == "形容詞-一般"
    assert Identity("語", None, "名詞-普通名詞-一般", None).pos == "名詞-普通名詞-一般"


def test_request_checks_raw_pos_length_before_normalization() -> None:
    assert Request("語", pos="a" * 512).pos == "a" * 512
    for pos in ("-" * 513, "e\u0301" * 257, " " * 513 + "名詞"):
        with pytest.raises(DictionaryError) as error:
            Request("語", pos=pos)
        assert error.value.kind == "invalid_input"
    with pytest.raises(DictionaryError) as error:
        Request("語", pos="㎒" * 200)
    assert error.value.kind == "invalid_input"


def test_localized_pos_reaches_analysis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    written = "1\tキレイ\t奇麗\t形状詞-一般\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t900\t\t2\t0\t\n"
    spoken = "1\tキレイ\t奇麗\t形状詞-一般\t\t和\t101\t\t1\t101\t\n2\t\t\t\t\t\t899\t\t2\t0\t\n"
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for pos in (
            "(な) прилагательное",
            "な-прилагательное",
            "形容動詞",
            "形状詞",
            "na-adjective",
            "(na) adjective",
            "(な)形容词",
            "形容动词",
        ):
            result = analyzer.analyze(Request("奇麗", reading="きれい", pos=pos))
            assert result.status == "complete"
            assert result.score == 100
            assert result.identity
            assert result.identity.pos == "形状詞-一般"


def test_exact_spelling_wins_without_transitive_sense_merging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    article = (
        "<entry><ent_seq>93</ent_seq>"
        "<k_ele><keb>硬い</keb></k_ele><k_ele><keb>堅い</keb></k_ele>"
        "<k_ele><keb>固い</keb></k_ele><r_ele><reb>かたい</reb></r_ele>"
        "<sense><stagk>硬い</stagk><stagk>堅い</stagk><gloss>твёрдый</gloss></sense>"
        "<sense><stagk>硬い</stagk><stagk>固い</stagk><gloss>крепкий</gloss></sense></entry>"
    )
    written = (
        "1\tカタイ\t硬い\t形容詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tカタイ\t堅い\t形容詞-一般\t\t和\t50\t\t2\t50\t\n"
        "3\tカタイ\t固い\t形容詞-一般\t\t和\t25\t\t3\t25\t\n"
        "4\t\t\t\t\t\t825\t\t4\t0\t\n"
    )
    spoken = (
        "1\tカタイ\t硬い\t形容詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tカタイ\t堅い\t形容詞-一般\t\t和\t51\t\t2\t51\t\n"
        "3\tカタイ\t固い\t形容詞-一般\t\t和\t26\t\t3\t26\t\n"
        "4\t\t\t\t\t\t822\t\t4\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    service.import_archive(jmdict_file(tmp_path / "dict.gz", article))
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("硬い"))
        assert result.status == "complete"
        assert result.automatic
        assert result.identity is not None
        assert result.identity.lemma == "硬い"
        assert [e.count for e in result.evidence] == [100, 101]
        kana = analyzer.analyze(Request("かたい"))
        assert kana.status == "ambiguous"
        assert kana.score is None
        assert {c.lemma for c in kana.candidates} == {"硬い", "堅い", "固い"}


def test_corpus_rows_under_reading_are_observed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    written = "1\tキレイ\tきれい\t形状詞-一般\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t900\t\t2\t0\t\n"
    spoken = "1\tキレイ\tきれい\t形状詞-一般\t\t和\t101\t\t1\t101\t\n2\t\t\t\t\t\t899\t\t2\t0\t\n"
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<k_ele><keb>奇麗</keb></k_ele><r_ele><reb>きれい</reb></r_ele>"
            "<sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        for text in ("綺麗", "奇麗", "きれい"):
            result = a.analyze(Request(text))
            assert result.status == "complete"
            assert result.score == 100
            assert [e.count for e in result.evidence] == [100, 101]


def test_linked_spelling_does_not_accept_unlinked_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    article = (
        "<entry><ent_seq>94</ent_seq><k_ele><keb>後ろ</keb></k_ele>"
        "<k_ele><keb>後</keb></k_ele><r_ele><reb>うしろ</reb></r_ele>"
        "<r_ele><reb>あと</reb><re_restr>後</re_restr></r_ele>"
        "<sense><gloss>зад</gloss></sense></entry>"
    )
    written = (
        "1\tウシロ\t後ろ\t名詞-普通名詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tアト\t後\t名詞-普通名詞-副詞可能\t\t和\t50\t\t2\t50\t\n"
        "3\t\t\t\t\t\t850\t\t3\t0\t\n"
    )
    spoken = (
        "1\tウシロ\t後ろ\t名詞-普通名詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tアト\t後\t名詞-普通名詞-副詞可能\t\t和\t51\t\t2\t51\t\n"
        "3\t\t\t\t\t\t848\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    service.import_archive(jmdict_file(tmp_path / "dict.gz", article))
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("後ろ"))
        assert result.status == "complete"
        assert result.identity
        assert result.identity.lemma == "後ろ"
        assert [e.count for e in result.evidence] == [100, 101]


def test_disjoint_senses_do_not_link_variants(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    article = (
        "<entry><ent_seq>95</ent_seq><k_ele><keb>硬い</keb></k_ele>"
        "<k_ele><keb>堅い</keb></k_ele><r_ele><reb>かたい</reb></r_ele>"
        "<sense><stagk>硬い</stagk><gloss>твёрдый</gloss></sense>"
        "<sense><stagk>堅い</stagk><gloss>надёжный</gloss></sense></entry>"
    )
    written = (
        "1\tカタイ\t硬い\t形容詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tカタイ\t堅い\t形容詞-一般\t\t和\t50\t\t2\t50\t\n"
        "3\t\t\t\t\t\t850\t\t3\t0\t\n"
    )
    spoken = (
        "1\tカタイ\t硬い\t形容詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tカタイ\t堅い\t形容詞-一般\t\t和\t51\t\t2\t51\t\n"
        "3\t\t\t\t\t\t848\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    service.import_archive(jmdict_file(tmp_path / "dict.gz", article))
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        hard = a.analyze(Request("硬い"))
        assert hard.status == "complete"
        assert [e.count for e in hard.evidence] == [100, 101]
        solid = a.analyze(Request("堅い"))
        assert solid.status == "complete"
        assert [e.count for e in solid.evidence] == [50, 51]


def test_word_without_rows_keeps_sudachi_ambiguity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rows = "1\tハシ\t端\t名詞\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t900\t\t2\t0\t\n"
    spoken = "1\tハシ\t端\t名詞\t\t和\t101\t\t1\t101\t\n2\t\t\t\t\t\t899\t\t2\t0\t\n"
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        result = a.analyze(Request("雨"))
        assert result.status == "ambiguous"
        assert {c.reading for c in result.candidates} == {"あま", "あめ", "う"}
        refined = a.analyze(Request("雨", reading="あめ", pos="名詞"))
        assert refined.status == "not_listed"
        assert refined.identity
        assert refined.identity.reading == "あめ"


def test_snapshot_close_releases_resources_and_checks_generators(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    with service.frequency_snapshot() as view:
        words = view.words("食べる")
        lexical = view.lexical("綺麗")
        sentences = view.sentences()
        view.close()
        for stream in (words, lexical, sentences):
            with pytest.raises(DictionaryError, match="закрыт"):
                next(stream)
        install(tmp_path, monkeypatch, "cejc-suw", 101)
    closed_words = view.words("食べる")
    with pytest.raises(DictionaryError, match="закрыт"):
        next(closed_words)


def test_snapshot_close_mid_iteration_raises_dictionary_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<r_ele><reb>きれい</reb></r_ele><sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    sentences = tmp_path / "j.tsv"
    sentences.write_text("1\tjpn\t雪が降る。\n2\tjpn\t雨が降る。\n", encoding="utf8")
    service.import_archive(sentences, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        words = view.words("端")
        lexical = view.lexical("綺麗")
        sentence_stream = view.sentences()
        assert next(words)
        assert next(lexical)
        assert next(sentence_stream)
        view.close()
        for stream in (words, lexical, sentence_stream):
            with pytest.raises(DictionaryError, match="закрыт"):
                next(stream)


@pytest.mark.parametrize("document", ["{broken", "{}"])
def test_corrupt_lexical_json_is_typed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    document: str,
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<r_ele><reb>きれい</reb></r_ele><sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    data = tmp_path / "data"
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        db.execute("UPDATE lexical_entries SET document = ?", (document,))
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        request = Request("綺麗")
        with pytest.raises(DictionaryError) as error:
            analyzer.analyze(request)
        assert error.value.kind == "metadata_mismatch"
    assert main(["frequency", "綺麗", "--data-dir", str(data), "--json"]) == 5
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "metadata_mismatch"


@pytest.mark.parametrize("case", ["misc", "dialect", "glosses", "qualifiers"])
def test_corrupt_nested_lexical_entry_is_typed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<r_ele><reb>きれい</reb></r_ele><sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    data = tmp_path / "data"
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        document = db.execute("SELECT document FROM lexical_entries").fetchone()[0]
        entry = json.loads(document)
        sense = entry["senses"][0]
        if case == "misc":
            del sense["misc"]
        elif case == "dialect":
            del sense["dialect"]
        elif case == "glosses":
            sense["glosses"] = [{"text": "x", "language": "deu", "type": None}]
        else:
            sense["qualifiers"] = {"fields": ["ling"]}
        db.execute(
            "UPDATE lexical_entries SET document = ?",
            (json.dumps(entry, ensure_ascii=False),),
        )
    with pytest.raises(DictionaryError) as error:
        service.lookup_readings("綺麗")
    assert error.value.kind == "metadata_mismatch"
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        request = Request("綺麗")
        with pytest.raises(DictionaryError) as error:
            analyzer.analyze(request)
        assert error.value.kind == "metadata_mismatch"


@pytest.mark.parametrize("language", [[], {}])
def test_unhashable_lexical_gloss_language_is_metadata_mismatch(
    tmp_path: Path, language: object
) -> None:
    service = DictionaryService(tmp_path / "data")
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>91</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
            "<r_ele><reb>きれい</reb></r_ele><sense><gloss>красивый</gloss></sense></entry>",
        )
    )
    data = tmp_path / "data"
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        document = db.execute("SELECT document FROM lexical_entries").fetchone()[0]
        entry = json.loads(document)
        entry["senses"][0]["glosses"][0]["language"] = language
        db.execute(
            "UPDATE lexical_entries SET document = ?",
            (json.dumps(entry, ensure_ascii=False),),
        )
    with pytest.raises(DictionaryError) as error:
        service.lookup_readings("綺麗")
    assert error.value.kind == "metadata_mismatch"
    with service.frequency_snapshot() as view:
        with pytest.raises(DictionaryError) as error:
            list(view.lexical("綺麗"))
        assert error.value.kind == "metadata_mismatch"


def test_snapshot_parses_corpus_summary_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    parsed: list[str] = []
    original = frequency.parse_summary

    def counting(document: str) -> tuple[tuple[str, int], ...]:
        parsed.append(document)
        return original(document)

    monkeypatch.setattr(frequency, "parse_summary", counting)
    with service.frequency_snapshot() as view:
        assert len(list(view.words("食べる"))) == 2
        assert len(list(view.words("端"))) == 2
    assert len(parsed) == 2


def test_snapshot_caches_missing_summary_without_requery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    data = tmp_path / "data"
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        db.execute("DELETE FROM frequency_keys WHERE key = ''")
    calls: list[str] = []
    original = storage.frequency_documents

    def counting(db, source_id, key):
        if key == "":
            calls.append(source_id)
        return original(db, source_id, key)

    monkeypatch.setattr(storage, "frequency_documents", counting)
    with service.frequency_snapshot() as view:
        for _ in range(2):
            with pytest.raises(DictionaryError) as error:
                list(view.words("食べる"))
            assert error.value.kind == "index_mismatch"
    assert calls == ["bccwj-suw"]


def test_old_index_without_frequency_tables_reports_unavailable(tmp_path: Path) -> None:
    data = tmp_path / "data"
    service = DictionaryService(data)
    service.import_archive(
        archive(tmp_path / "pitch.zip", index("A"), [pitch(0)]), source_id="example"
    )
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        db.executescript(
            "DROP TABLE frequency_keys; DROP TABLE frequencies; PRAGMA user_version=3;"
        )
    with service.frequency_snapshot() as view:
        results = list(view.words("文句"))
        assert [(item.corpus.source.id, item.status) for item in results] == [
            ("bccwj-suw", "unavailable"),
            ("cejc-suw", "unavailable"),
        ]
    with closing(sqlite3.connect(data / INDEX_NAME)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "frequencies" not in tables
        assert "frequency_keys" not in tables


def test_morphology_init_error_is_typed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    from sudachipy.errors import SudachiError

    def broken(*args: object, **kwargs: object) -> None:
        raise SudachiError("broken")

    monkeypatch.setattr(frequency_module, "Dictionary", broken)
    service = DictionaryService(tmp_path / "data")
    with service.frequency_snapshot() as view:
        with pytest.raises(DictionaryError) as error:
            Analyzer(view)
        assert error.value.kind == "storage_unavailable"
    assert main(["frequency", "雨", "--data-dir", str(tmp_path / "data"), "--json"]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "storage_unavailable"


def test_corrupt_and_unconfirmed(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    data = tmp_path / "data"
    service = DictionaryService(data)
    path = tmp_path / "j.tsv"
    path.write_text("1\tjpn\t雪が降る。\n", encoding="utf8")
    service.import_archive(path, source_id="tatoeba-jpn")
    args = ["frequency", "雪が降る", "--data-dir", str(data), "--json"]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["preliminary"] == 100
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        db.execute("DELETE FROM frequencies")
    assert main(args) == 5
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "index_mismatch"
    with closing(sqlite3.connect(data / ARCHIVES_NAME, autocommit=True)) as db:
        db.execute("UPDATE sources SET manifest=json_remove(manifest,'$.origin_confirmed')")
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "unconfirmed"


def test_resolution_options_and_meanings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from dataclasses import replace
    from typing import Any, cast

    from anki_toolkit.anki import batch, resolution
    from anki_toolkit.modules.frequency import Identity

    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    glosses = "".join(f"<gloss>g{index}</gloss>" for index in range(20))
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>1</ent_seq><k_ele><keb>端</keb></k_ele>"
            "<r_ele><reb>はし</reb></r_ele><r_ele><reb>はた</reb></r_ele>"
            f"<sense><stagr>はし</stagr><pos>n</pos>{glosses}</sense>"
            "<sense><stagr>はし</stagr><pos>v</pos><gloss>wrong</gloss></sense>"
            "<sense><stagr>はた</stagr><pos>n</pos><gloss>side</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("端"))
        assert result.status == "ambiguous"
        answer = batch.evaluate(analyzer, "端") | {"request": "端"}
        choices = resolution.options(analyzer, answer, 501, "session")
        by_reading = {item["identity"]["reading"]: item for item in choices if item["identity"]}
        assert {"はし", "はた"} <= set(by_reading)
        meanings = resolution.meanings(view, by_reading["はし"]["identity"])
        assert meanings == [f"g{index}" for index in range(16)]
        assert "wrong" not in meanings
        assert "side" in resolution.meanings(view, by_reading["はた"]["identity"])
        assert (
            resolution.meanings(
                view, {"lemma": "端", "reading": "はし", "pos": "名詞-普通名詞-一般"}
            )
            == meanings
        )
        assert resolution.meanings(view, {"lemma": "端", "reading": "はし", "pos": "形容詞"}) == []
        assert resolution.meanings(view, {"lemma": "端", "reading": None}) == []
        stale_request = dict(answer, request="猫")
        with pytest.raises(ValueError, match="Данные изменились"):
            resolution.options(analyzer, stale_request, 501, "session")
        candidates = list(cast(list[Any], answer["candidates"]))
        candidates.reverse()
        stale_candidates = dict(answer, candidates=candidates)
        with pytest.raises(ValueError, match="Данные изменились"):
            resolution.options(analyzer, stale_candidates, 501, "session")
        plain_answer = batch.evaluate(analyzer, "猫") | {"request": "猫"}
        plain = resolution.options(analyzer, plain_answer, 501, "session")
        assert plain[0]["identity"] == plain_answer["identity"]
        assert plain[0]["score"] is None
        assert plain[0]["preliminary"] is None
        bogus = Identity("端", "ねこ", "名詞-普通名詞-一般", None)
        with pytest.raises(ValueError, match="Вариант недоступен"):
            analyzer.candidate(result, bogus)
        resolved = analyzer.analyze(Request("端", reading="はし"))
        first = result.candidates[0]
        with pytest.raises(ValueError, match="Вариант недоступен"):
            analyzer.candidate(resolved, first)
        missing = replace(result, candidates=(result.candidates[0], bogus))
        assert analyzer.candidate(missing, bogus).status == "unresolved"


@pytest.mark.parametrize(
    ("pos", "tag", "wrong"),
    (
        ("接頭辞", "pref", "接尾辞"),
        ("接頭辞", "n-pref", "接尾辞"),
        ("接尾辞", "suf", "接頭辞"),
        ("接尾辞", "n-suf", "接頭辞"),
        ("助動詞", "aux-v", "動詞"),
        ("助動詞", "cop", "動詞"),
        ("連体詞", "adj-pn", "副詞"),
        ("名詞-数詞", "num", "名詞"),
        ("動詞", "v1", "助動詞"),
        ("形容詞", "adj-i", "形状詞"),
        ("形状詞", "adj-na", "形容詞"),
        ("名詞-普通名詞-一般", "n", "動詞"),
        ("名詞-普通名詞-一般", "n-adv", "動詞"),
        ("名詞-固有名詞-一般", "n-pr", "動詞"),
        ("代名詞", "pn", "名詞"),
        ("副詞", "adv", "形容詞"),
        ("接続詞", "conj", "助詞"),
        ("感動詞", "int", "副詞"),
        ("助詞", "prt", "接続詞"),
        ("連語", "exp", "名詞"),
    ),
)
def test_dictionary_meanings_use_compatible_pos_tags(
    tmp_path: Path, pos: str, tag: str, wrong: str
) -> None:
    from anki_toolkit.anki import resolution

    service = DictionaryService(tmp_path / "data")
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.xml",
            "<entry><ent_seq>1</ent_seq><k_ele><keb>語</keb></k_ele>"
            "<r_ele><reb>ご</reb></r_ele>"
            f"<sense><pos>{tag}</pos><gloss>значение</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        identity = {"lemma": "語", "reading": "ご", "pos": pos}
        assert resolution.meanings(view, identity) == ["значение"]
        assert resolution.meanings(view, identity | {"pos": wrong}) == []


def test_transitivity_restricts_only_documented_readings(tmp_path, monkeypatch):
    rows = (
        "1\tアク\t空く\t動詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tスク\t空く\t動詞-一般\t\t和\t50\t\t2\t50\t\n"
        "3\t\t\t\t\t\t850\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>44</ent_seq><k_ele><keb>空く</keb></k_ele>"
            "<r_ele><reb>あく</reb></r_ele><r_ele><reb>すく</reb></r_ele>"
            "<sense><stagr>あく</stagr><pos>vi</pos><gloss>первое</gloss></sense>"
            "<sense><stagr>すく</stagr><pos>vt</pos><gloss>второе</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        assert analyzer.analyze(Request("空く", pos="глагол")).status == "ambiguous"
        for pos, reading in (("自動詞", "あく"), ("transitive verb", "すく")):
            result = analyzer.analyze(Request("空く", pos=pos))
            assert result.identity is not None
            assert result.identity.reading == reading
            assert result.preliminary is not None


def test_compatible_noun_categories_and_whole_compounds(tmp_path, monkeypatch):
    rows = (
        "1\tコドク\t孤独\t名詞-普通名詞-形状詞可能\t\t和\t100\t\t1\t100\t\n"
        "2\t\t\t\t\t\t900\t\t2\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    install(tmp_path, monkeypatch, "cejc-suw", 101, rows.replace("100", "101"))
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "".join(
                f"<entry><ent_seq>{i}</ent_seq><k_ele><keb>{term}</keb></k_ele>"
                f"<r_ele><reb>{reading}</reb></r_ele><sense><pos>n</pos><gloss>слово</gloss></sense></entry>"
                for i, (term, reading) in enumerate(
                    [("主人公", "しゅじんこう"), ("有刺鉄線", "ゆうしてっせん")], 51
                )
            ),
        )
    )
    sentences = tmp_path / "sentences.tsv"
    sentences.write_text("1\tjpn\t主人公は猫だ。\n", encoding="utf8")
    service.import_archive(sentences, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        assert analyzer.analyze(Request("孤独", pos="na-adjective")).score is not None
        assert analyzer.analyze(Request("孤独", pos="глагол")).score is None
        result = analyzer.analyze(Request("主人公", pos="名詞"))
        assert result.unit == "word"
        assert result.identity is not None
        assert result.identity.lemma == "主人公"
        assert result.preliminary is not None
        assert result.reference == "tatoeba-sudachi-a"
        missing = analyzer.analyze(Request("有刺鉄線", pos="名詞"))
        assert missing.unit == "word"
        assert missing.status == "not_listed"
        assert missing.preliminary is None
        assert missing.score is None


def test_exact_noun_survives_verb_segmentation(tmp_path, monkeypatch):
    rows = (
        "1\tオコナイ\t行い\t名詞-普通名詞-一般\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t900\t\t2\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("行い", pos="существительное"))
        assert result.identity is not None
        assert result.identity.lemma == "行い"
        assert result.preliminary is not None


@pytest.mark.parametrize("proper_tag", [False, True])
@pytest.mark.parametrize("observed_name", [False, True])
def test_noun_hint_checks_dictionary_before_adding_a_name(
    tmp_path, monkeypatch, proper_tag, observed_name
):
    rows = "1\tマユ\t繭\t名詞-普通名詞-一般\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t900\t\t2\t0\t\n"
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    if observed_name:
        spoken = (
            "1\tマユ\t繭\t名詞-固有名詞-人名-名\t\t和\t101\t\t1\t101\t\n"
            "2\t\t\t\t\t\t899\t\t2\t0\t\n"
        )
        install(tmp_path, monkeypatch, "cejc-suw", 101, spoken)
    name = "<sense><pos>n-pr</pos><gloss>имя</gloss></sense>" if proper_tag else ""
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>1</ent_seq><k_ele><keb>繭</keb></k_ele>"
            "<r_ele><reb>まゆ</reb></r_ele><sense><pos>n</pos><gloss>кокон</gloss></sense>"
            f"{name}</entry>",
        )
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        assert analyzer.analyze(Request("繭")).status == "ambiguous"
        result = analyzer.analyze(Request("繭", reading="まゆ", pos="名詞"))
        if proper_tag:
            assert result.status == "ambiguous"
        else:
            assert result.preliminary is not None
            assert result.identity is not None
            assert result.identity.pos == "名詞-普通名詞-一般"
        name_result = analyzer.analyze(Request("繭", pos="名詞-固有名詞"))
        assert name_result.status == ("preliminary" if observed_name else "incomplete")
        assert name_result.identity is not None
        assert name_result.identity.pos == "名詞-固有名詞-人名-名"
        assert (name_result.preliminary is not None) == observed_name


def test_narrower_unobserved_spelling_adds_no_new_sense(tmp_path, monkeypatch):
    rows = "1\tイカス\t生かす\t動詞-一般\t\t和\t100\t\t1\t100\t\n2\t\t\t\t\t\t900\t\t2\t0\t\n"
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>2</ent_seq><k_ele><keb>生かす</keb></k_ele>"
            "<k_ele><keb>活かす</keb></k_ele><r_ele><reb>いかす</reb></r_ele>"
            "<sense><pos>vt</pos><gloss>применять</gloss></sense>"
            "<sense><stagk>生かす</stagk><pos>vt</pos><gloss>щадить</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("生かす", pos="他動詞"))
        assert result.preliminary is not None
        assert result.identity is not None
        assert result.identity.lemma == "生かす"
        assert not result.aggregated


def test_direct_suru_hint_precedes_noun_fallback(tmp_path, monkeypatch):
    rows = (
        "1\tデザイン\tデザイン\t名詞-普通名詞-サ変可能\t\t外\t100\t\t1\t100\t\n"
        "2\tデザイン\tデザイン\t名詞-普通名詞-一般\t\t外\t300\t\t2\t300\t\n"
        "3\t\t\t\t\t\t600\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, rows)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>3</ent_seq><r_ele><reb>デザイン</reb></r_ele>"
            "<sense><pos>n</pos><pos>vs</pos><gloss>дизайн</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        assert analyzer.analyze(Request("デザイン", pos="名詞")).status == "ambiguous"
        result = analyzer.analyze(Request("デザイン", pos="サ変"))
        assert result.identity is not None
        assert result.identity.pos == "名詞-普通名詞-サ変可能"
        assert result.evidence[0].count == 100


def test_sublemma_normalization_merges_representation_variants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = (
        "1\tピンチ\tピンチ\t名詞-普通名詞-一般\tpinch \t外\t470\t\t1\t470\t\n"
        "2\tワレワレ\t我々\t代名詞\t\t和\t10000\t\t2\t10000\t\n"
        "3\tマウス\tマウス\t名詞-普通名詞-一般\tmouse\t外\t100\t\t3\t100\t\n"
        "4\tマウス\tマウス\t名詞-普通名詞-一般\tmouth\t外\t20\t\t4\t20\t\n"
        "5\t\t\t\t\t\t89410\t\t5\t0\t\n"
    )
    spoken = (
        "1\tピンチ\tピンチ\t名詞-普通名詞-一般\tpinch\t外\t4\t\t1\t4\t\n"
        "2\tワレワレ\t我々\t代名詞\t代名詞\t和\t500\t\t2\t500\t\n"
        "3\tマウス\tマウス\t名詞-普通名詞-一般\tmouse\t外\t8\t\t3\t8\t\n"
        "4\tマウス\tマウス\t名詞-普通名詞-一般\tmouth\t外\t3\t\t4\t3\t\n"
        "5\t\t\t\t\t\t100485\t\t5\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 100, spoken)
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        pinch = analyzer.analyze(Request("ピンチ", reading="ぴんち", pos="名詞-普通名詞-一般"))
        assert pinch.status == "complete"
        assert pinch.identity is not None
        assert pinch.identity.sublemma == "pinch"
        assert [e.count for e in pinch.evidence] == [470, 4]
        pronoun = analyzer.analyze(Request("我々", reading="われわれ", pos="代名詞"))
        assert pronoun.status == "complete"
        assert pronoun.identity is not None
        assert pronoun.identity.sublemma is None
        assert [e.count for e in pronoun.evidence] == [10000, 500]
        mouse = analyzer.analyze(Request("マウス", reading="まうす", pos="名詞-普通名詞-一般"))
        assert mouse.status == "ambiguous"
        assert {candidate.sublemma for candidate in mouse.candidates} == {"mouse", "mouth"}


def test_same_identity_rows_are_aggregated_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    written = (
        "1\tトモダチ\t友達\t名詞-普通名詞-一般\t\t和\t500\t\t1\t500\t\n"
        "2\tトモダチ\t友達\t名詞-普通名詞-一般\t\t外\t3\t\t2\t3\t\n"
        "1\tトモダチ\t友達\t名詞-普通名詞-一般\t\t和\t500\t\t1\t500\t\n"
        "4\t\t\t\t\t\t998997\t\t4\t0\t\n"
    )
    spoken = (
        "1\tトモダチ\t友達\t名詞-普通名詞-一般\t\t和\t200\t\t1\t200\t\n"
        "2\tトモダチ\t友達\t名詞-普通名詞-一般\t\t外\t1\t\t2\t1\t\n"
        "3\t\t\t\t\t\t100799\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 100, spoken)
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("友達"))
        assert result.status == "complete"
        assert result.identity is not None
        assert [e.count for e in result.evidence] == [503, 201]


def test_user_pos_matches_grammatical_function_across_taxonomies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = (
        "1\tイッキ\t一気\t名詞-普通名詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tオノオノ\t各々\t名詞-普通名詞-副詞可能\t\t和\t100\t\t2\t100\t\n"
        "3\tトオマワリ\t遠回り\t名詞-普通名詞-一般\t\t和\t100\t\t3\t100\t\n"
        "4\tホームシック\tホームシック\t名詞-普通名詞-一般\thomesick\t外\t100\t\t4\t100\t\n"
        "5\t\t\t\t\t\t99600\t\t5\t0\t\n"
    )
    spoken = (
        "1\tイッキ\t一気\t名詞-普通名詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tオノオノ\t各々\t名詞-普通名詞-副詞可能\t\t和\t101\t\t2\t101\t\n"
        "3\tトオマワリ\t遠回り\t名詞-普通名詞-一般\t\t和\t101\t\t3\t101\t\n"
        "4\tホームシック\tホームシック\t名詞-普通名詞-一般\thomesick\t外\t101\t\t4\t101\t\n"
        "5\t\t\t\t\t\t100596\t\t5\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 100, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>201</ent_seq><k_ele><keb>一気</keb></k_ele>"
            "<r_ele><reb>いっき</reb></r_ele><sense><pos>n</pos><gloss>разом</gloss></sense>"
            "<sense><pos>int</pos><gloss>ну</gloss></sense></entry>"
            "<entry><ent_seq>202</ent_seq><k_ele><keb>各々</keb></k_ele>"
            "<r_ele><reb>おのおの</reb></r_ele><sense><pos>n</pos><pos>adv</pos>"
            "<gloss>каждый</gloss></sense><sense><pos>pn</pos><gloss>каждый</gloss></sense></entry>"
            "<entry><ent_seq>203</ent_seq><k_ele><keb>遠回り</keb></k_ele>"
            "<r_ele><reb>とおまわり</reb></r_ele><sense><pos>n</pos><gloss>обход</gloss></sense></entry>"
            "<entry><ent_seq>204</ent_seq><k_ele><keb>ホームシック</keb></k_ele>"
            "<r_ele><reb>ほーむしっく</reb></r_ele><sense><pos>n</pos><gloss>тоска</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        adverb = analyzer.analyze(Request("一気", reading="いっき", pos="副詞"))
        assert adverb.status == "complete"
        assert adverb.identity is not None
        assert adverb.identity.pos == "名詞-普通名詞-一般"
        pronoun = analyzer.analyze(Request("各々", reading="おのおの", pos="代名詞"))
        assert pronoun.status == "complete"
        assert pronoun.identity is not None
        assert pronoun.identity.pos == "名詞-普通名詞-副詞可能"
        suru = analyzer.analyze(Request("遠回り", reading="とおまわり", pos="サ変"))
        assert suru.status == "complete"
        assert suru.identity is not None
        assert suru.identity.pos == "名詞-普通名詞-一般"
        contradiction = analyzer.analyze(
            Request("ホームシック", reading="ほーむしっく", pos="形状詞")
        )
        assert contradiction.status == "unresolved"
        assert contradiction.candidates == ()


def test_suru_hint_without_reading_keeps_direct_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = (
        "1\tハヤリ\t流行\t名詞-普通名詞-一般\t\t和\t100\t\t1\t100\t\n"
        "2\tリュウコウ\t流行\t名詞-普通名詞-サ変可能\t\t和\t50\t\t2\t50\t\n"
        "3\t\t\t\t\t\t99850\t\t3\t0\t\n"
    )
    spoken = (
        "1\tハヤリ\t流行\t名詞-普通名詞-一般\t\t和\t101\t\t1\t101\t\n"
        "2\tリュウコウ\t流行\t名詞-普通名詞-サ変可能\t\t和\t51\t\t2\t51\t\n"
        "3\t\t\t\t\t\t99848\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 100, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>205</ent_seq><k_ele><keb>流行</keb></k_ele>"
            "<r_ele><reb>りゅうこう</reb></r_ele><sense><pos>n</pos><pos>vs</pos><pos>vi</pos>"
            "<gloss>мода</gloss></sense></entry>"
            "<entry><ent_seq>206</ent_seq><k_ele><keb>流行</keb></k_ele>"
            "<r_ele><reb>はやり</reb></r_ele><sense><pos>n</pos><pos>adj-no</pos>"
            "<gloss>модный</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        result = Analyzer(view).analyze(Request("流行", pos="サ変"))
        assert result.status == "complete"
        assert result.identity is not None
        assert result.identity.reading == "りゅうこう"


def test_counter_construction_is_a_word_and_uses_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = (
        "1\tヒトツ\t一つ\t名詞-数詞\t\t和\t100\t\t1\t100\t\n"
        "2\tツイタチ\t一日\t名詞-普通名詞-副詞可能\t\t和\t80\t\t2\t80\t\n"
        "3\t\t\t\t\t\t99820\t\t3\t0\t\n"
    )
    spoken = (
        "1\tヒトツ\t一つ\t名詞-数詞\t\t和\t101\t\t1\t101\t\n"
        "2\tツイタチ\t一日\t名詞-普通名詞-副詞可能\t\t和\t81\t\t2\t81\t\n"
        "3\t\t\t\t\t\t100818\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 100, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>207</ent_seq><k_ele><keb>一つ</keb></k_ele>"
            "<r_ele><reb>ひとつ</reb></r_ele><sense><pos>num</pos><gloss>один</gloss></sense>"
            "<sense><pos>n</pos><gloss>одно</gloss></sense></entry>"
            "<entry><ent_seq>208</ent_seq><k_ele><keb>一日</keb></k_ele>"
            "<r_ele><reb>ついたち</reb></r_ele><sense><pos>n</pos><gloss>первое число</gloss>"
            "</sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        for term, reading in (("一つ", "ひとつ"), ("一日", "ついたち")):
            result = analyzer.analyze(Request(term, reading=reading, pos="名詞-数詞"))
            assert result.unit == "word"
            assert result.status == "complete"
            assert result.identity is not None
            assert result.identity.lemma == term


def test_counter_fallback_uses_contextual_tokenization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 100)
    sentences = tmp_path / "sentences.tsv"
    sentences.write_text(
        "1\tjpn\t四日が過ぎた。\n2\tjpn\t四日が過ぎた。\n",
        encoding="utf8",
    )
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>210</ent_seq><k_ele><keb>四日</keb></k_ele>"
            "<r_ele><reb>よっか</reb></r_ele><sense><pos>n</pos><gloss>четвёртое число</gloss>"
            "</sense></entry>",
        )
    )
    service.import_archive(sentences, source_id="tatoeba-jpn")
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("四日", reading="よっか", pos="名詞-数詞"))
        assert result.unit == "word"
        assert result.status == "preliminary"
        assert result.reference == "tatoeba-sudachi-a"
        assert result.occurrences is not None
        assert result.occurrences.count == 2
        assert result.preliminary is not None
        wrong_pos = analyzer.analyze(Request("四日", reading="よっか", pos="動詞"))
        assert wrong_pos.preliminary is None
        assert wrong_pos.score is None
        wrong_reading = analyzer.analyze(Request("四日", reading="よんか", pos="名詞-数詞"))
        assert wrong_reading.preliminary is None
        assert wrong_reading.score is None


def test_transitivity_uses_documented_lemma_subtype(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    written = (
        "1\tサス\t差す\t動詞-一般\t他動詞\t和\t100\t\t1\t100\t\n"
        "2\tサス\t差す\t動詞-一般\t自動詞\t和\t50\t\t2\t50\t\n"
        "3\t\t\t\t\t\t99850\t\t3\t0\t\n"
    )
    spoken = (
        "1\tサス\t差す\t動詞-一般\t他動詞\t和\t101\t\t1\t101\t\n"
        "2\tサス\t差す\t動詞-一般\t自動詞\t和\t51\t\t2\t51\t\n"
        "3\t\t\t\t\t\t99848\t\t3\t0\t\n"
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100, written)
    install(tmp_path, monkeypatch, "cejc-suw", 100, spoken)
    service.import_archive(
        jmdict_file(
            tmp_path / "dict.gz",
            "<entry><ent_seq>209</ent_seq><k_ele><keb>差す</keb></k_ele>"
            "<r_ele><reb>さす</reb></r_ele><sense><pos>v5s</pos><pos>vt</pos>"
            "<gloss>поднимать</gloss></sense><sense><pos>v5s</pos><pos>vi</pos>"
            "<gloss>подниматься</gloss></sense></entry>",
        )
    )
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        transitive = analyzer.analyze(Request("差す", reading="さす", pos="他動詞"))
        assert transitive.status == "complete"
        assert transitive.identity is not None
        assert transitive.identity.sublemma == "他動詞"
        intransitive = analyzer.analyze(Request("差す", reading="さす", pos="自動詞"))
        assert intransitive.status == "complete"
        assert intransitive.identity is not None
        assert intransitive.identity.sublemma == "自動詞"


def test_request_sublemma_normalization() -> None:
    assert Request("語", pos="代名詞", sublemma=" 代名詞 ").sublemma is None
    assert Identity("語", None, "名詞", " pinch ").sublemma == "pinch"
