import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest

from anki_toolkit.cli.main import main
from tests.dictionary_fixtures import ARTICLE, READING_ARTICLES, archive, index, jmdict_file, pitch
from tests.e2e.build_reference import build
from tests.e2e.verify_reference import (
    UserPairs,
    _check_coverage,
    _check_exit,
    _check_request,
    _coverage,
    _user_pairs,
    expected_card,
)


def test_reference_from_apkg_crowdanki_and_raw_dictionaries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    values = {
        "blank": " \u3000\t\n",
        "restricted": "{標記}",
        "ordinary": "{表記}",
        "kana": "{ひょう}",
        "tie": "{工場}",
        "all": "*{工場}",
    }
    db_path = tmp_path / "source.sqlite3"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE col(models TEXT)")
        db.execute("CREATE TABLE notes(id INTEGER, guid TEXT, mid INTEGER, flds TEXT)")
        db.execute("CREATE TABLE cards(id INTEGER, nid INTEGER)")
        db.execute(
            "INSERT INTO col VALUES (?)",
            (json.dumps({"7": {"name": "Слова", "flds": [{"name": "Акцент", "ord": 1}]}}),),
        )
        db.executemany(
            "INSERT INTO notes VALUES (?, ?, 7, ?)",
            [
                (i, guid, "Другое поле\x1f" + value)
                for i, (guid, value) in enumerate(values.items())
            ],
        )
        db.executemany("INSERT INTO cards VALUES (?, ?)", enumerate((1, 1, 2, 3, 4, 5)))
    apkg = tmp_path / "source.apkg"
    with ZipFile(apkg, "w") as package:
        package.write(db_path, "collection.anki2")
    crowd = tmp_path / "deck.json"
    document = {
        "note_models": [
            {
                "crowdanki_uuid": "model",
                "name": "Слова",
                "flds": [{"name": "X"}, {"name": "Акцент"}],
            }
        ],
        "notes": [],
        "children": [
            {
                "notes": [
                    {"guid": guid, "note_model_uuid": "model", "fields": ["X", value]}
                    for guid, value in values.items()
                ],
                "children": [],
            }
        ],
    }
    crowd.write_text(json.dumps(document), encoding="utf-8")
    lexical = jmdict_file(tmp_path / "jm.xml", ARTICLE + READING_ARTICLES)
    accent = archive(
        tmp_path / "accent.zip", index("test"), [pitch(0, term="工場", reading="こうば")]
    )
    user = tmp_path / "user.json"
    user.write_text(
        json.dumps([{"term": "標記", "reading": "しるし", "positions": [0], "source": "Фикстура"}]),
        encoding="utf-8",
    )
    edges = ["", " ", "\u3000", "\t\n", "-bad"]
    config = {"note_types": {"Слова": "Акцент"}, "edge_inputs": edges}
    reference = build(apkg, crowd, lexical, accent, config, user, {})
    assert reference["cards"] == {
        "blank": 0,
        "restricted": 2,
        "ordinary": 1,
        "kana": 1,
        "tie": 1,
        "all": 1,
    }
    notes = reference["notes"]
    assert {guid: note["value"] for guid, note in notes.items()} == values
    assert notes["blank"]["mode"] == "empty_input"
    assert notes["blank"]["readings"] == []
    assert [record["mode"] for record in reference["edge"]] == ["invalid_input"] * len(edges)
    assert [record["value"] for record in reference["edge"]] == edges
    assert build(apkg, crowd, lexical, accent, config | {"edge_inputs": []}, user, {})["edge"] == []

    def candidates(guid: str) -> list[tuple[str, str]]:
        return [(item["reading"], item["decision"]) for item in notes[guid]["candidates"]]

    assert candidates("restricted") == [("ひょうき", "limited"), ("しるし", "selected")]
    assert notes["restricted"]["readings"] == ["しるし"]
    assert notes["restricted"]["reason"] == "user_priority"
    first, second = notes["restricted"]["candidates"]
    assert first["facts"][0]["reading_priorities"] == ["ichi1"]
    assert [fact["origin"] for fact in second["facts"]] == ["lexical", "user"]
    [(ordinal, sense)] = second["facts"][0]["senses"]
    assert (ordinal, sense["spellings"], sense["readings"]) == (1, ["標記"], ["しるし"])
    assert sense["glosses"] == [{"text": "しるし", "language": "jpn", "type": None}]
    assert candidates("ordinary") == [("ひょうき", "selected")]
    assert candidates("kana") == [("ひょう", "selected")]
    assert notes["kana"]["candidates"][0]["facts"][0]["senses"][0][0] == 2
    assert candidates("tie") == [("こうば", "selected"), ("こうじょう", "ambiguous")]
    assert notes["tie"]["reason"] == "source_order"
    assert notes["all"]["reason"] == "all"
    assert notes["all"]["readings"] == ["こうば", "こうじょう"]
    assert candidates("all") == [("こうば", "selected"), ("こうじょう", "selected")]

    empty = {
        "guid": "blank",
        "input": None,
        "field_value": values["blank"],
        "reason": "empty_input",
    }
    status, pairs = _check_request(empty | {"analysis": None}, notes["blank"], {}, {}, {})
    assert (status, pairs) == ("empty_input", [])
    _check_exit(None, status)
    for value, expected in zip(edges, reference["edge"], strict=True):
        code = main(["pitch", "analyze", "--data-dir", str(tmp_path), "--json", "--", value])
        report = json.loads(capsys.readouterr().out)
        edge = {"guid": value, "input": None, "field_value": value, "reason": "invalid_input"}
        status, _ = _check_request(edge | {"analysis": report}, expected, {}, {}, {})
        assert status == "invalid_input"
        assert code == 5
        _check_exit(code, status)
        with pytest.raises(AssertionError):
            _check_exit(0, status)
        with pytest.raises(AssertionError):
            _check_request(
                edge | {"analysis": report | {"status": "empty_input"}}, expected, {}, {}, {}
            )

    document["children"][0]["notes"][0]["fields"][1] = "Другое значение"
    crowd.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(AssertionError, match="APKG и CrowdAnki расходятся"):
        build(apkg, crowd, lexical, accent, config, user, {})


@pytest.mark.parametrize("value", ("", "\u3000", " \u3000\t\n"))
def test_expected_empty_input_preserves_original_card_text(value: str) -> None:
    expected = {"mode": "empty_input", "term": "", "readings": [], "value": value}

    assert expected_card(expected, {}, {}) == ("empty_input", value, [], [])


def test_user_reference_trims_field_padding_and_keeps_user_priority() -> None:
    users = _user_pairs([{"term": " 眉毛\u3000", "reading": " まゆげ\u3000", "positions": [1]}])
    raw = {"眉毛": {"まゆげ": [{"position": 0}]}}
    expected = {
        "mode": "single",
        "term": "眉毛",
        "readings": ["まゆげ"],
        "value": "まゆげ{眉毛}",
    }

    assert expected_card(expected, raw, users) == (
        "found",
        "まゆげ",
        [{"morae": ["ま", "ゆ", "げ"], "tones": ["H", "L", "L"], "following": "L"}],
        ["found"],
    )


def test_multiple_explicit_readings_count_as_one_resolved_note() -> None:
    report = _coverage(
        [
            {"mode": "multiple", "category": "partial", "pair_statuses": ["found", "not_found"]},
            {"mode": "single", "category": "found", "pair_statuses": ["found"]},
            {"mode": "auto", "category": "reading_not_found", "pair_statuses": []},
            {"mode": "invalid_input", "category": "invalid_input", "pair_statuses": []},
        ]
    )
    assert report["resolved_modes"] == {"multiple": 1, "single": 1}
    assert report["accent_coverage"] == {
        "full": 1,
        "partial": 1,
        "any": 2,
        "all_notes": 4,
        "resolved_notes": 2,
        "found_readings": 2,
        "all_readings": 3,
    }
    _check_coverage(report, {"full": False, "note_statuses": ["partial"], "reading_statuses": []})
    for criteria in (
        {"full": True, "note_statuses": [], "reading_statuses": []},
        {"full": False, "note_statuses": ["no_accent"], "reading_statuses": []},
    ):
        with pytest.raises(AssertionError):
            _check_coverage(report, criteria)


@pytest.mark.parametrize(
    "path, changed",
    [
        (("status",), "partial"),
        (("schema_version",), 1),
        (("reason",), "source_order"),
        (("candidates",), []),
        (("candidates", 0, "decision"), "ambiguous"),
        (("candidates", 0, "facts", 0, "origin"), "pitch"),
        (("candidates", 0, "facts", 0, "source_id"), "kanjium"),
        (("candidates", 0, "facts", 0, "reading_info"), ["sk"]),
        (("analyses", 0, "schema_version"), 2),
        (("analyses", 0, "selected"), None),
        (("analyses", 0, "variants", 0, "contour", "tones"), ["L"]),
    ],
)
def test_verifier_rejects_altered_public_result(path: tuple[str | int, ...], changed: Any) -> None:
    fact = {
        "source_id": "user",
        "entry_id": None,
        "reading": "きゃ",
        "origin": "user",
        "reading_info": [],
        "reading_priorities": [],
        "spelling_info": [],
        "spelling_priorities": [],
        "senses": [],
    }
    candidate = {"reading": "きゃ", "usage": "unmarked", "decision": "selected", "facts": [fact]}
    expected = {
        "value": "{語}",
        "mode": "auto",
        "term": "語",
        "reason": "only_reading",
        "readings": ["きゃ"],
        "candidates": [candidate],
    }
    pair = {
        "schema_version": 1,
        "input": "きゃ{語}",
        "term": "語",
        "reading": "きゃ",
        "normalized_term": "語",
        "display_reading": "きゃ",
        "selected": 0,
        "status": "found",
        "diagnostic": None,
        "selection_reason": "first_valid",
        "morae": [{"text": "きゃ", "start": 0, "end": 2}],
        "variants": [
            {
                "match": {
                    "term": "語",
                    "reading": "きゃ",
                    "source_id": "user",
                    "revision": "user-digest",
                    "pitch": {"position": "H"},
                },
                "contour": {
                    "tones": ["H"],
                    "following_tone": None,
                    "downsteps": [],
                    "word_final_drop": None,
                },
                "diagnostic": None,
            }
        ],
    }
    analysis = {
        "schema_version": 2,
        "input": "{語}",
        "term": "語",
        "reason": "only_reading",
        "mode": "auto",
        "status": "found",
        "analyses": [pair],
        "diagnostic": None,
        "candidates": [candidate | {"facts": [fact | {"revision": "user-digest"}]}],
    }
    item = {"guid": "fixed", "reason": None, "input": "{語}", "analysis": analysis}
    pairs: UserPairs = {("語", "きゃ"): ["H"]}
    revisions = {"user": "user-digest", "kanjium": "other-digest"}
    assert _check_request(item, expected, {}, pairs, revisions) == ("found", ["found"])
    broken = deepcopy(item)
    target: Any = broken["analysis"]
    for component in path[:-1]:
        target = target[component]
    target[path[-1]] = changed
    with pytest.raises(AssertionError):
        _check_request(broken, expected, {}, pairs, revisions)


def test_invalid_edge_checks_schema_diagnostic_and_exit() -> None:
    invalid = {
        "schema_version": 2,
        "input": "-bad",
        "term": None,
        "reason": None,
        "mode": None,
        "status": "invalid_input",
        "analyses": [],
        "candidates": [],
        "diagnostic": {"code": "invalid_input", "message": "Ошибка.", "dictionary_kind": None},
    }
    expected = {"term": None, "mode": "invalid_input", "value": "-bad", "readings": []}
    item = {
        "guid": "fixed",
        "reason": "invalid_input",
        "input": None,
        "field_value": "-bad",
        "analysis": invalid,
    }
    status, pairs = _check_request(item, expected, {}, {}, {})
    assert status == "invalid_input"
    assert not pairs
    _check_exit(5, status)
    with pytest.raises(AssertionError):
        _check_exit(3, status)
    for changed in ({"schema_version": 1}, {"diagnostic": {"code": "invalid_reading"}}):
        with pytest.raises(AssertionError):
            _check_request(item | {"analysis": invalid | changed}, expected, {}, {}, {})
