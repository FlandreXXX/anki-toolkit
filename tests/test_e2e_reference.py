from copy import deepcopy
from typing import Any

import pytest

from tests.e2e.verify_reference import (
    UserPairs,
    _check_coverage,
    _check_exit,
    _check_request,
    _coverage,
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
    assert status == "invalid_input" and not pairs
    _check_exit(5, status)
    with pytest.raises(AssertionError):
        _check_exit(3, status)
    for changed in ({"schema_version": 1}, {"diagnostic": {"code": "invalid_reading"}}):
        with pytest.raises(AssertionError):
            _check_request(item | {"analysis": invalid | changed}, expected, {}, {}, {})
