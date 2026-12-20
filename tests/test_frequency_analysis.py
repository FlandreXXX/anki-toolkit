"""Независимые эталоны шкалы и проверка через настоящие локальные индексы."""

import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, Operation, frequency
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, INDEX_NAME
from anki_toolkit.modules.frequency import Analyzer, Request
from anki_toolkit.modules.frequency.model import Profile, Sample, calculate, points

from .dictionary_fixtures import jmdict_file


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


def install(tmp_path: Path, patch: pytest.MonkeyPatch, source: str, count: int):
    path = tmp_path / f"{source}.tsv"
    path.write_text(
        "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw\n"
        f"1\tタベル\t食べる\t動詞-一般\t\t和\t{count}\t\t1\t{count}\t\n"
        "2\tキレイ\t奇麗\t形状詞-一般\t\t漢\t100\t\t2\t100\t\n"
        "3\tハシ\t端\t名詞\t\t和\t80\t\t3\t0\t\n"
        "4\tハタ\t端\t名詞\t\t和\t1\t\t4\t1\t\n"
        "5\tユキ\t雪\t名詞\t\t和\t\t\t5\t\t\n"
        "6\tアメ\t雨\t名詞\t\t和\t20\t\t6\t20\t\n"
        f"7\t\t\t\t\t\t{999799 - count}\t\t7\t0\t\n",
        encoding="utf8",
    )
    patch.setitem(
        frequency._LISTS, sha256(path.read_bytes()).hexdigest(), (frequency.CORPORA[source], "test")
    )
    service = DictionaryService(tmp_path / "data")
    service.import_archive(path)
    return service


def test_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    with service.frequency_snapshot() as view:
        partial = Analyzer(view).analyze(Request("食べる"))
        assert partial.status == "incomplete"
        assert partial.score is None
        assert partial.evidence[0].weight == 0.7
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
        assert a.analyze(Request("雪")).status == "incomplete"
        assert a.analyze(Request("猫")).status == "not_listed"
        assert a.analyze(Request("雪が降る", "word")).status == "unresolved"
        for text in ("綺麗", "きれい"):
            assert a.analyze(Request(text)).score == 80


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
        "6\tjpn\t食べた。\n7\tjpn\t食べる。\n8\tjpn\t雪が。\n9\tjpn\t降る。\n",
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
        with pytest.raises(DictionaryError):
            a.analyze(Request("雨が降る", pos="名詞"))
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
