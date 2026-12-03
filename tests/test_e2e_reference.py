from tests.e2e.verify_reference import _coverage


def test_multiple_explicit_readings_count_as_one_resolved_note() -> None:
    report = _coverage(
        [
            {"mode": "multiple", "category": "partial", "pair_statuses": ["found", "not_found"]},
            {"mode": "single", "category": "found", "pair_statuses": ["found"]},
            {"mode": "auto", "category": "ambiguous", "pair_statuses": []},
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
