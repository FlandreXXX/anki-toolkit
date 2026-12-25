"""Синтетические проверки ручной калибровки и её группировки."""

import hashlib
from dataclasses import replace
from pathlib import Path

import pytest
from sudachipy import Dictionary, SplitMode

from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.frequency import Analyzer, Identity, Request, Result

from . import frequency_calibration as calibration
from .dictionary_fixtures import jmdict_file

ARTICLE = (
    "<entry><ent_seq>1</ent_seq><k_ele><keb>綺麗</keb></k_ele>"
    "<k_ele><keb>奇麗</keb></k_ele><r_ele><reb>きれい</reb></r_ele>"
    "<sense><gloss>красивый</gloss></sense></entry>"
    "<entry><ent_seq>2</ent_seq><k_ele><keb>端</keb></k_ele>"
    "<r_ele><reb>はし</reb></r_ele><sense><gloss>край</gloss></sense></entry>"
    "<entry><ent_seq>3</ent_seq><k_ele><keb>端</keb></k_ele>"
    "<r_ele><reb>はた</reb></r_ele><sense><gloss>сторона</gloss></sense></entry>"
    "<entry><ent_seq>4</ent_seq><k_ele><keb>明日</keb></k_ele>"
    "<r_ele><reb>あす</reb></r_ele><r_ele><reb>あした</reb></r_ele>"
    "<sense><gloss>завтра</gloss></sense></entry>"
    "<entry><ent_seq>5</ent_seq><k_ele><keb>猫</keb></k_ele>"
    "<r_ele><reb>ねこ</reb></r_ele><sense><gloss>кошка</gloss></sense></entry>"
)


def test_manual_calibration_requires_jmdict_snapshot(tmp_path: Path):
    with pytest.raises(SystemExit, match="jmdict"):
        calibration.main(
            tmp_path / "data",
            tmp_path / "bccwj.tsv",
            tmp_path / "cejc.tsv",
            tmp_path / "jpn.tsv",
        )


def test_snapshot_revision_and_hash_are_checked():
    good = dict(calibration.SNAPSHOTS)
    calibration.verify_snapshots(good)
    for name in good:
        missing = dict(good)
        del missing[name]
        with pytest.raises(SystemExit, match=name):
            calibration.verify_snapshots(missing)
        revision, checksum = good[name]
        for changed in ((revision + "-иной", checksum), (revision, "0" * 64)):
            bad = dict(good)
            bad[name] = changed
            with pytest.raises(SystemExit, match=name):
                calibration.verify_snapshots(bad)


def test_input_files_keep_sha256_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    spelling = {
        "bccwj-suw": ("bccwj.tsv", b"written"),
        "cejc-suw": ("cejc.tsv", b"spoken"),
        "tatoeba-jpn": ("jpn.tsv", b"sentence"),
        "jmdict": ("jmdict.gz", b"dictionary"),
    }
    paths = {}
    snapshots = {}
    for name, (filename, content) in spelling.items():
        path = tmp_path / filename
        path.write_bytes(content)
        paths[name] = path
        snapshots[name] = ("test", hashlib.sha256(content).hexdigest())
    monkeypatch.setattr(calibration, "SNAPSHOTS", snapshots)
    revisions = dict(snapshots)
    arguments = (paths["bccwj-suw"], paths["cejc-suw"], paths["tatoeba-jpn"])
    calibration.verify_inputs(revisions, *arguments)
    for name in ("bccwj-suw", "cejc-suw", "tatoeba-jpn"):
        path = paths[name]
        original = path.read_bytes()
        path.write_bytes(b"changed")
        with pytest.raises(SystemExit, match=name):
            calibration.verify_inputs(revisions, *arguments)
        path.write_bytes(original)


def test_lexical_groups_and_stratified_split(tmp_path: Path):
    service = DictionaryService(tmp_path / "data")
    service.import_archive(jmdict_file(tmp_path / "dict.gz", ARTICLE))
    keys = [
        ("キレイ", "奇麗", "形状詞-一般", ""),
        ("キレイ", "綺麗", "形状詞-一般", ""),
        ("ハシ", "端", "名詞", ""),
        ("ハタ", "端", "名詞", ""),
        ("アス", "明日", "名詞", ""),
        ("アシタ", "明日", "名詞", ""),
        ("ネコ", "猫", "名詞", ""),
    ]
    with service.frequency_snapshot() as view:
        groups = calibration.lexical_groups(keys, view)
    assert len(groups) == 5
    by_key = {row: group.id for group in groups for row in group.rows}
    assert by_key[keys[0]] == by_key[keys[1]]
    assert by_key[keys[4]] == by_key[keys[5]]
    assert by_key[keys[2]] != by_key[keys[3]]
    written = dict(zip(keys, (100, 100, 100, 0, 50, 50, 1), strict=True))
    spoken = dict(zip(keys, (100, 100, 0, 100, 50, 50, 1), strict=True))
    selected = calibration.select_groups(groups, limit=len(keys))
    assert {row for group in selected for row in group.rows} == set(keys)
    assignment, composition = calibration.assign_splits(groups, selected, written, spoken, 200, 200)
    assert set(assignment) == set(keys)
    for group in groups:
        assert len({assignment[row] for row in group.rows}) == 1
    repeat, repeat_composition = calibration.assign_splits(
        groups, selected, written, spoken, 200, 200
    )
    assert repeat == assignment
    assert repeat_composition == composition
    assert sum(part["групп"] for part in composition) == len(groups)
    assert sum(part["строк"] for part in composition) == len(keys)
    for part in composition:
        for feature in ("частотный диапазон", "POS", "омонимия", "варианты"):
            assert sum(part[feature].values()) == part["групп"]
    assert sum(part["варианты"]["написание"] for part in composition) == 1
    assert sum(part["варианты"]["чтение"] for part in composition) == 1
    assert sum(part["омонимия"]["да"] for part in composition) == 2
    limited = calibration.select_groups(groups, limit=2)
    assert sum(len(group.rows) for group in limited) <= 2
    assert all(len(group.rows) <= 2 for group in limited)


def test_direct_tatoeba_counts_use_raw_snapshot(tmp_path: Path):
    tokenizer = Dictionary(dict="core").tokenizer(mode=SplitMode.A)
    path = tmp_path / "jpn.tsv"
    path.write_text(
        "1\tjpn\t雪が降る。雪が降った。\n2\tjpn\t雨が降る。\n",
        encoding="utf8",
    )
    service = DictionaryService(tmp_path / "data")
    with service.frequency_snapshot() as view:
        sequence = Analyzer(view).analyze(Request("雪が降る")).sequence
    counts, total = calibration.direct_counts(tokenizer, path, {sequence})
    assert counts[sequence] == 2
    assert total == 10


def test_lexical_groups_and_aggregated_keys_do_not_merge_transitively(tmp_path: Path):
    article = (
        "<entry><ent_seq>93</ent_seq>"
        "<k_ele><keb>硬い</keb></k_ele><k_ele><keb>堅い</keb></k_ele>"
        "<k_ele><keb>固い</keb></k_ele><r_ele><reb>かたい</reb></r_ele>"
        "<sense><stagk>硬い</stagk><stagk>堅い</stagk><gloss>твёрдый</gloss></sense>"
        "<sense><stagk>硬い</stagk><stagk>固い</stagk><gloss>крепкий</gloss></sense></entry>"
    )
    service = DictionaryService(tmp_path / "data")
    service.import_archive(jmdict_file(tmp_path / "dict.gz", article))
    keys = [
        ("カタイ", "硬い", "形容詞-一般", ""),
        ("カタイ", "堅い", "形容詞-一般", ""),
        ("カタイ", "固い", "形容詞-一般", ""),
    ]
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        groups = calibration.lexical_groups(keys, view)
        assert len(groups) == 3
        by_key = {row: group.id for group in groups for row in group.rows}
        assert len(set(by_key.values())) == 3
        assert calibration.aggregated_keys(keys, view, analyzer) == set()
        units = calibration._split_units(groups)
        assert len(units) == 1
        assert set(units[0]) == set(groups)
        written = dict(zip(keys, (100, 50, 25), strict=True))
        spoken = dict(zip(keys, (101, 51, 26), strict=True))
        selected = calibration.select_groups(groups, limit=len(keys))
        assignment, _ = calibration.assign_splits(groups, selected, written, spoken, 1000, 1000)
        assert len(set(assignment.values())) == 1


def test_word_requests_pass_sublemma_and_keep_empty_as_none():
    requests = calibration.word_requests(
        [
            ("ハシ", "端", "名詞", "A"),
            ("ハシ", "端", "名詞", ""),
        ]
    )
    assert requests[0] == Request("端", "word", "ハシ", "名詞", "A", exact_sublemma=True)
    assert requests[1] == Request("端", "word", "ハシ", "名詞", None, exact_sublemma=True)
    assert requests[0].sublemma == "A"
    assert requests[1].sublemma is None
    assert all(request.exact_sublemma is True for request in requests)
    assert requests[1] != Request("端", "word", "ハシ", "名詞", None)


def test_sequence_confirms_selected_identity():
    def result(reading: str = "はし", pos: str = "名詞-普通名詞-一般") -> Result:
        return Result(
            Request("端"),
            "端",
            "word",
            (("端", "名詞", "普通名詞", "一般", "*", "ハシ"),),
            {},
            "complete",
            "ok",
            identity=Identity("端", reading, pos, None),
        )

    assert calibration.sequence_confirms(result())
    assert not calibration.sequence_confirms(result(reading="はた"))
    assert not calibration.sequence_confirms(result(pos="名詞-普通名詞-助数詞可能"))
    multi = replace(
        result(),
        sequence=(
            ("端", "名詞", "普通名詞", "一般", "*", "ハシ"),
            ("は", "助詞", "*", "*", "*", "ハ"),
        ),
    )
    assert not calibration.sequence_confirms(multi)


def test_linked_groups_balance_each_affected_stratum():
    r1 = ("ア", "語1", "名詞", "")
    r2 = ("イ", "語2", "名詞", "")
    r3 = ("ウ", "語3", "名詞", "")
    r4 = ("エ", "語4", "名詞", "")
    groups = (
        calibration.LexicalGroup("g1", (r1,), frozenset({("e", 1)})),
        calibration.LexicalGroup("g2", (r2,), frozenset({("e", 1)})),
        calibration.LexicalGroup("g3", (r3,), frozenset({("e", 2)})),
        calibration.LexicalGroup("g4", (r4,), frozenset({("e", 3)})),
    )
    counts = {r1: 200, r3: 200, r2: 0, r4: 0}
    assignment, _ = calibration.assign_splits(groups, groups, counts, counts, 1000, 1000)
    assert assignment[r1] == assignment[r2]
    assert assignment[r3] == assignment[r4] == 1 - assignment[r1]


def test_sample_keeps_unknown_count_separate_from_zero(tmp_path: Path):
    path = tmp_path / "freq.tsv"
    path.write_text(
        "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw\n"
        "1\tア\t語1\t名詞\t\t和\t0\t\t1\t0\t\n"
        "2\tイ\t語2\t名詞\t\t和\t\t\t2\t\t\n"
        "3\tウ\t語3\t名詞\t\t和\t7\t\t3\t7\t\n",
        encoding="utf8",
    )
    counts, total = calibration.sample(path)
    assert counts[("ア", "語1", "名詞", "")] == 0
    assert counts[("イ", "語2", "名詞", "")] is None
    assert counts[("ウ", "語3", "名詞", "")] == 7
    assert total == 7


def test_sample_sums_duplicate_keys_and_keeps_unknown(tmp_path: Path):
    path = tmp_path / "freq.tsv"
    path.write_text(
        "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw\n"
        "1\tア\t語1\t名詞\t\t和\t3\t\t1\t3\t\n"
        "2\tア\t語1\t名詞\t\t漢\t4\t\t2\t4\t\n"
        "3\tイ\t語2\t名詞\t\t和\t5\t\t3\t5\t\n"
        "4\tイ\t語2\t名詞\t\t漢\t\t\t4\t\t\n"
        "5\tウ\t語3\t名詞\t\t和\t\t\t5\t\t\n"
        "6\tエ\t語4\t名詞\t\t和\t\t\t6\t\t\n"
        "7\tエ\t語4\t名詞\t\t漢\t6\t\t7\t6\t\n"
        "8\t\t\t\t\t\t100\t\t8\t0\t\n",
        encoding="utf8",
    )
    counts, total = calibration.sample(path)
    assert counts[("ア", "語1", "名詞", "")] == 7
    assert counts[("イ", "語2", "名詞", "")] is None
    assert counts[("ウ", "語3", "名詞", "")] is None
    assert counts[("エ", "語4", "名詞", "")] is None
    assert ("", "", "", "") not in counts
    assert set(counts) == {
        ("ア", "語1", "名詞", ""),
        ("イ", "語2", "名詞", ""),
        ("ウ", "語3", "名詞", ""),
        ("エ", "語4", "名詞", ""),
    }
    assert total == 118


def test_paired_counts_excludes_rows_with_unknown_count():
    left_key = ("ア", "語1", "名詞", "")
    right_key = ("イ", "語2", "名詞", "")
    mixed_key = ("ウ", "語3", "名詞", "")
    written = {left_key: 0, right_key: None, mixed_key: 5}
    spoken = {left_key: 3, right_key: 4, mixed_key: None}
    written_known, spoken_known, excluded = calibration.paired_counts(written, spoken)
    assert written_known == {left_key: 0}
    assert spoken_known == {left_key: 3}
    assert excluded == 2
