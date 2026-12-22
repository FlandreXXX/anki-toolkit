"""Решения по назначениям и повторная проверка плана независимо от Qt."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anki_toolkit.anki.batch import SIZE, Plan, decide, evaluate, project
from anki_toolkit.core.config import FrequencyConfig, FrequencyRule
from anki_toolkit.dictionaries import Operation

RULE = FrequencyRule("demo", "1", "Карточка", "schema", "原文", ("A", "B"), "Моя::Частота")
CONTEXT = {
    "collection": "demo",
    "types": [dict(model="1", name=RULE.name, schema="schema", fields=["原文", "A", "B"])],
}


@pytest.mark.parametrize(
    ("field", "status"),
    [
        ("", "ready"),
        (" <div><br></div>", "ready"),
        ("&nbsp;", "ready"),
        ("0", "same"),
        ("<img src=x>", "protected"),
        ("[sound:a]", "protected"),
        ("<b>0</b>", "protected"),
        ("25", "protected"),
        ("ноль", "protected"),
    ],
)
def test_fields(field, status):
    row = project(RULE, "猫", (field, "0"), ["моя::частота::0"])
    assert decide(RULE, row, 0, False)[0] == status
    if status == "protected":
        assert decide(RULE, row, 0, True) == ("ready", 1, 1)


def test_scoped_tags():
    keep = [
        "Моя::Частота::101",
        "Моя::Частота::9::1",
        "Моя::Частота::一",
        "другая::Моя::Частота::1",
        "Моя::Частота",
    ]
    old = ["Моя::Частота::0", "моя::частота::99"]
    row = project(RULE, "x", ("", ""), keep + old)
    assert row.tags == tuple(old)
    assert decide(RULE, row, 0, False) == ("protected", 0, 0)
    assert decide(RULE, row, 0, True) == ("ready", 3, 1)
    assert decide(RULE, project(RULE, "x", ("", ""), keep), 0, False) == ("ready", 3, 0)


@pytest.mark.parametrize(
    ("status", "automatic", "score", "expected"),
    [
        ("complete", True, 0, 0),
        ("personal", False, 100, 100),
        ("complete", False, 50, None),
        ("preliminary", True, 99, None),
        ("ambiguous", True, 10, None),
        ("personal", False, True, None),
        ("personal", False, -1, None),
        ("complete", True, None, None),
        ("complete", True, 101, None),
    ],
)
def test_eligibility(status, automatic, score, expected):
    result = SimpleNamespace(
        status=status,
        automatic=automatic,
        score=score,
        reason="",
        normalized="猫",
        unit="word",
        candidates=[],
        identity=None,
        preliminary=None,
    )
    analyzer = Mock()
    analyzer.analyze.return_value = result
    assert evaluate(analyzer, "猫").get("score") == expected
    assert evaluate(analyzer, "")["status"] == "empty"
    assert evaluate(analyzer, "猫" * 513)["status"] == "invalid"


class Note(dict):
    mid = 1

    def __init__(self, nid):
        super().__init__(原文="猫", A="", B="")
        self.id = nid
        self.tags = ["другое"]


@pytest.fixture
def plan():
    col = Mock()
    col.undo_status.return_value.last_step = col.add_custom_undo_entry.return_value
    col.models.get.return_value = {
        "type": 0,
        "req": [[0, "any", [0]]],
        "tmpls": [{"ord": 0, "qfmt": "{{原文}}"}],
    }
    col.get_note.side_effect = Note
    col.db.list.side_effect = lambda _, *ids: list(ids)
    col.db.all.side_effect = lambda query, *args: (
        [(nid, 0) for nid in args] if "FROM cards" in query else []
    )
    p = Plan(col, FrequencyConfig((RULE,)), CONTEXT)
    try:
        for i in range(1, SIZE + 4):
            p.record(i, RULE, project(RULE, "猫", ("", ""), []), {"status": "personal", "score": 0})
        p.state = "scanned"
        p.valid = True
        yield p
    finally:
        p.close()


def test_page_and_races(plan):
    assert [r["id"] for r in plan.page(3, 2)["rows"]] == [4, 5]
    with pytest.raises(ValueError):
        plan.page(limit=101)
    with pytest.raises(ValueError):
        plan.validate({"collection": "new", "types": []})
    notes = {i: Note(i) for i in range(2, SIZE + 4)}
    notes[2]["原文"] = "犬"
    notes[3].tags.append("Моя::Частота::7")
    notes[4]["B"] = "1"
    notes[5].mid = 3
    plan.col.db.list.side_effect = lambda _, *ids: list(set(ids) & notes.keys())
    plan.col.get_note.side_effect = notes.get
    report = plan.fill(Operation(), lambda: None, "Частотность")
    assert report["counts"]["stale"] == 5
    assert report["counts"]["written"] == SIZE - 2
    assert report["counts"]["ready"] == 0
    assert not report["valid"]
    assert notes[3]["A"] == ""
    assert notes[6]["A"] == notes[6]["B"] == "0"
    assert notes[6].tags == ["другое", "Моя::Частота::0"]
    assert plan.page()["rows"][0]["outcome"] == "stale"


@pytest.mark.parametrize("cancel", [True, False])
def test_stopped_fill(plan, cancel, caplog):
    if not cancel:
        plan.col.update_notes.side_effect = [Mock(), RuntimeError("Сбой")]
    op = Operation(cancelled=lambda: cancel and bool(plan.counts["written"]))
    if cancel:
        result = plan.fill(op, lambda: None, "Частотность")
    else:
        with caplog.at_level("ERROR", logger="anki_toolkit.anki.batch"):
            result = plan.fill(op, lambda: None, "Частотность")
        assert "Заполнение частотности прервано" in caplog.text
        assert any(record.exc_info for record in caplog.records)
    assert result["state"] == ("cancelled" if cancel else "failed")
    assert result["counts"]["written"] == SIZE
    assert result["counts"]["writtenAssignments"] == 3 * SIZE
    assert not result["valid"]
    plan.col.merge_undo_entries.assert_called_once()
    assert plan.page()["rows"][0]["outcome"] == "written"


def test_failed_first_batch_rolls_back_empty_undo_entry(plan):
    plan.col.update_notes.side_effect = RuntimeError("Сбой")
    with pytest.raises(RuntimeError, match="Сбой"):
        plan.fill(Operation(), lambda: None, "Частотность")
    plan.col.undo.assert_called_once()
    assert plan.changes is plan.col.undo.return_value
    assert plan.counts["written"] == 0
    assert plan.state == "failed"


def test_invalid_rules():
    for rule in (
        replace(RULE, schema="old"),
        replace(RULE, targets=(), prefix=None),
        replace(RULE, collection="other"),
    ):
        with pytest.raises(ValueError):
            Plan(Mock(), FrequencyConfig((rule,)), CONTEXT)


def test_risky_cards_checks_requirement_fields_and_missing_cards():
    rule = replace(RULE, targets=("A",), prefix=None)
    model = {
        "id": 1,
        "type": 0,
        "req": [[0, "any", [0]], [1, "all", [1, 2]]],
        "tmpls": [
            {"ord": 0, "qfmt": "{{原文}}"},
            {"ord": 1, "qfmt": "{{#A}}{{#B}}{{A}}{{/B}}{{/A}}"},
        ],
    }
    col = Mock()
    col.models.get.return_value = model
    rows = [(1, "")]
    queries = []

    def all_(query, *_args):
        queries.append(query)
        if "FROM cards" in query:
            return [(1, 0)]
        if "FROM notes" in query:
            return rows
        raise AssertionError(query)

    col.db.all.side_effect = all_
    plan = Plan(col, FrequencyConfig((rule,)), CONTEXT)
    try:
        assert plan.risky_cards(rule, [1]) == set()
        assert any("field_at_index" in query for query in queries)
        assert not any("flds,tags" in query for query in queries)
        rows[:] = [(1, "x")]
        assert plan.risky_cards(rule, [1]) == {1}
        model["req"] = [[0, "any", [0]], [1, "none", []]]
        model["tmpls"][1]["qfmt"] = "{{#Tags}}{{原文}}{{/Tags}}"
        assert plan.risky_cards(rule, [1]) == {1}
    finally:
        plan.close()


def test_risky_cards_checks_cloze_markers_without_full_fields():
    rule = replace(RULE, targets=("A",), prefix=None)
    model = {
        "id": 1,
        "type": 1,
        "req": [[0, "any", [0]]],
        "tmpls": [{"ord": 0, "qfmt": "{{cloze:Text}}"}],
    }
    col = Mock()
    col.models.get.return_value = model
    present = [(1, 0)]
    rows = [(1, "A {{c1::x}} B {{c2::y}}", "")]

    def all_(query, *args):
        if "FROM cards" in query:
            return present
        if "FROM notes" in query:
            assert "flds" not in query or "field_at_index" in query
            return rows
        raise AssertionError(query)

    col.db.all.side_effect = all_
    plan = Plan(col, FrequencyConfig((rule,)), CONTEXT)
    try:
        assert plan.risky_cards(rule, [1]) == {1}
        present[:] = [(1, 0), (1, 1)]
        assert plan.risky_cards(rule, [1]) == set()
        present[:] = [(1, 0)]
        rows[:] = [(1, "A {{c1::x}}", "")]
        assert plan.risky_cards(rule, [1]) == set()
    finally:
        plan.close()


@pytest.mark.parametrize(
    "qfmt", ["{{cloze:原文}}", "{{type:cloze:原文}}", "{{type:cloze-only:原文}}"]
)
def test_risky_cards_protects_cloze_target_field(qfmt):
    rule = replace(RULE, source="A", targets=("原文",), prefix=None)
    model = {
        "id": 1,
        "type": 1,
        "req": [[0, "any", [0]]],
        "tmpls": [{"ord": 0, "qfmt": qfmt}],
    }
    col = Mock()
    col.models.get.return_value = model
    col.db.all.return_value = [(1, 0)]
    plan = Plan(col, FrequencyConfig((rule,)), CONTEXT)
    try:
        assert plan.risky_cards(rule, [1]) == {1}
    finally:
        plan.close()
