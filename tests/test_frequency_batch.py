"""Решения по назначениям и повторная проверка плана независимо от Qt."""

import json
import re
import sqlite3
import sys
from dataclasses import asdict, replace
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from anki_toolkit.anki import resolution
from anki_toolkit.anki.batch import SIZE, STALE, Plan, decide, evaluate, has_value, project
from anki_toolkit.core.config import FrequencyConfig, FrequencyRule
from anki_toolkit.core.text import known_pos
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.modules.frequency import Identity, Result

RULE = FrequencyRule(
    "demo", "1", "Карточка", "schema", "原文", ("A", "B"), "Моя::Частота", deck="7"
)
CONTEXT = {
    "collection": "demo",
    "decks": [{"id": "7"}],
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


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("日本", "日本"),
        ("<b>日本</b>", "日本"),
        ("<ruby>日本<rt>にほん</rt></ruby>", "日本"),
        ("<ruby>日本<rp>(</rp><rt>にほん</rt><rp>)</rp></ruby>", "日本"),
        ("<ruby>日本<rt><rp>(</rp>にほん<rp>)</rp></rt></ruby>", "日本"),
        ("<ruby>日本<rt><!-- </ruby> -->にほん</rt></ruby>", "日本"),
        ("<RUBY class=x><RB>日本</RB><RT lang=ja>にほん</RT></RUBY>", "日本"),
        ("<ruby><rb>日本</rb><rt>にほん</rt></ruby>", "日本"),
        ("<ruby>日本<ruby>漢字<rt>かんじ</rt></ruby><rt>にほん</rt></ruby>", "日本漢字"),
        ("<ruby>明日<rt>あす</rt><rt>あした</rt></ruby>", "明日"),
        ("<ruby>日本</ruby>", "日本"),
        ("日本<rt>にほん</rt>語", "日本語"),
        ("<ruby>漢<rt>かん</ruby>字<ruby>字<rt>じ</rt></ruby>", "漢かん字字"),
    ],
)
def test_scan_rows_strips_ruby_annotations_before_html(plan, source, expected):
    texts = []

    def analyze(text, reading, pos):
        texts.append(text)
        return {"status": "not_listed"}

    plan._scan_rows(
        RULE,
        [(1000, "", source, "", "", 1)],
        set(),
        analyze,
        lambda value: re.sub(r"<[^>]+>", "", value),
        Operation(),
    )
    assert texts == [expected]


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


def test_decomposed_prefix_matches_nfc_tags():
    rule = replace(RULE, prefix="カ\u3099")
    row = project(rule, "x", ("", ""), ["ガ::20"])
    assert row.tags == ("ガ::20",)
    assert decide(rule, row, 30, False) == ("protected", 0, 0)
    assert decide(rule, row, 30, True) == ("ready", 3, 1)
    nfc = replace(RULE, prefix="ガ")
    assert project(nfc, "x", ("", ""), ["カ\u3099::20"]).tags == ("カ\u3099::20",)
    assert project(
        replace(RULE, prefix="Моя::Частота"), "x", ("", ""), ["моя::частота::0"]
    ).tags == ("моя::частота::0",)
    note = Note(1)
    Plan.assign(note, rule, json.dumps({"tags": []}), 30)
    assigned = project(rule, note["原文"], (note["A"], note["B"]), note.tags)
    assert assigned.tags == (note.tags[-1],)
    assert decide(rule, assigned, 30, False) == ("same", 0, 0)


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
        reference="bccwj-cejc",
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


def test_fill_reports_written_notes_when_plan_confirmation_fails(plan, monkeypatch, caplog):
    def fail(*_args):
        raise RuntimeError("План недоступен")

    monkeypatch.setattr(plan, "transition", fail)
    with caplog.at_level("ERROR", logger="anki_toolkit.anki.batch"):
        result = plan.fill(Operation(), lambda: None, "Частотность")
    assert result["state"] == "failed"
    assert result["counts"]["written"] == SIZE
    assert result["counts"]["ready"] == 3
    assert result["counts"]["writtenAssignments"] == 3 * SIZE
    assert "Заполнение частотности прервано" in caplog.text
    assert any(record.exc_info for record in caplog.records)
    plan.col.merge_undo_entries.assert_called_once()
    assert plan.page(0, 100)["rows"][0]["outcome"] == "written"
    assert (
        plan.db.execute("SELECT COUNT(*) FROM notes WHERE outcome='written'").fetchone()[0] == SIZE
    )


def test_fill_confirmation_failure_on_second_note_counts_once_and_marks_written(
    plan, monkeypatch, caplog
):
    original = plan.transition
    calls = 0

    def fail_on_second(nid, outcome, old):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("План недоступен")
        return original(nid, outcome, old)

    monkeypatch.setattr(plan, "transition", fail_on_second)
    with caplog.at_level("ERROR", logger="anki_toolkit.anki.batch"):
        result = plan.fill(Operation(), lambda: None, "Частотность")
    assert result["state"] == "failed"
    assert result["counts"]["written"] == SIZE
    assert result["counts"]["ready"] == 3
    assert result["counts"]["writtenAssignments"] == 3 * SIZE
    assert plan.page(0, 100)["rows"][0]["outcome"] == "written"
    assert plan.page(100, 100)["rows"][0]["outcome"] == "written"
    assert (
        plan.db.execute("SELECT COUNT(*) FROM notes WHERE outcome='written'").fetchone()[0] == SIZE
    )
    assert any(record.exc_info for record in caplog.records)


def test_fill_models_second_batch_backend_error_clearing_undo(plan, caplog):
    calls = 0

    def update_notes(_notes):
        nonlocal calls
        calls += 1
        if calls > 1:
            status = plan.col.undo_status.return_value
            status.undo = status.redo = None
            status.last_step = 0
            raise RuntimeError("Сбой транзакции Anki")
        return Mock()

    plan.col.update_notes.side_effect = update_notes
    with caplog.at_level("ERROR", logger="anki_toolkit.anki.batch"):
        result = plan.fill(Operation(), lambda: None, "Частотность")
    assert result["state"] == "failed"
    assert result["counts"]["written"] == SIZE
    assert result["counts"]["ready"] == 3
    plan.col.undo.assert_not_called()
    assert plan.page()["rows"][0]["outcome"] == "written"
    assert any(record.exc_info for record in caplog.records)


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


@pytest.mark.parametrize(
    ("qfmt", "targets", "values", "expected"),
    [
        ("{{A}}{{#B}}{{C}}{{/B}}", ("B",), {"A": "", "B": "", "C": "x"}, {1}),
        ("{{A}}{{#B}}{{C}}{{/B}}", ("B",), {"A": "", "B": "", "C": ""}, set()),
        ("{{A}}{{#B}}{{C}}{{/B}}", ("B",), {"A": "", "B": "", "C": "&nbsp;"}, {1}),
        ("{{A}}{{#B}}{{C}}{{/B}}", ("B",), {"A": "", "B": "", "C": "<p></p>"}, {1}),
        ("{{A}}{{#B}}{{C}}{{/B}}", ("B",), {"A": "&nbsp;", "B": "", "C": ""}, {1}),
        ("{{#B}}{{C}}{{/B}}", ("B",), {"B": "", "C": "&nbsp;"}, {1}),
        ("{{#B}}{{C}}{{/B}}", ("B",), {"B": "", "C": "<p></p>"}, {1}),
        ("{{#B}}{{C}}{{/B}}", ("B",), {"B": "", "C": "<div></div>"}, set()),
        ("{{#B}}{{C}}{{/B}}", ("B",), {"B": "", "C": "<br>"}, set()),
        ("{{#B}}{{C}}{{/B}}", ("B",), {"B": "", "C": "<span></span>"}, {1}),
        ("{{#A}}{{#B}}{{C}}{{/B}}{{/A}}", ("C",), {"A": "x", "B": "<p></p>", "C": ""}, {1}),
        ("{{#A}}{{#B}}{{C}}{{/B}}{{/A}}", ("C",), {"A": "x", "B": "", "C": ""}, set()),
        ("{{^B}}{{A}}{{/B}}", ("B",), {"A": "x", "B": ""}, set()),
        ("{{^B}}{{A}}{{/B}}", ("C",), {"A": "x", "B": ""}, {1}),
        ("{{^B}}{{A}}{{/B}}", ("C",), {"A": "x", "B": "&nbsp;"}, set()),
    ],
)
def test_risky_cards_uses_anki_template_conditions_and_emptiness(qfmt, targets, values, expected):
    fields = ["Src", "A", "B", "C"]
    indexes = {name: index for index, name in enumerate(fields)}
    rule = replace(RULE, source="Src", targets=targets, prefix=None)
    context = {
        "collection": "demo",
        "decks": [{"id": "7"}],
        "types": [dict(model="1", name=rule.name, schema="schema", fields=fields)],
    }
    model = {
        "id": 1,
        "type": 0,
        "tmpls": [
            {"ord": 0, "qfmt": "{{Src}}"},
            {"ord": 1, "qfmt": qfmt},
        ],
    }
    col = Mock()
    col.models.get.return_value = model

    def all_(query, *args):
        if "FROM cards" in query:
            return [(1, 0)]
        if "FROM notes" in query:
            count = query.count("field_at_index")
            row = {indexes[name]: value for name, value in values.items()}
            return [(1, *(row.get(index, "") for index in args[:count]))]
        raise AssertionError(query)

    col.db.all.side_effect = all_
    plan = Plan(col, FrequencyConfig((rule,)), context)
    try:
        assert plan.risky_cards(rule, [1]) == expected
    finally:
        plan.close()
    assert has_value("<p></p>") is False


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


@pytest.fixture
def queue(plan, monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "anki.utils",
        SimpleNamespace(strip_html=lambda s: s.replace("<b>", "").replace("</b>", "")),
    )
    notes = {}
    plan.col.get_note.side_effect = notes.get
    rule = replace(RULE, pos="Перевод")
    plan.rules[RULE.key] = rule
    for nid in range(500, 520):
        note = Note(nid)
        note["Перевод"] = "<b>Кот</b>"
        if nid == 501:
            note["B"] = "прежнее"
        notes[nid] = note
        answer = {"status": "not_listed"}
        plan.record(
            nid,
            rule,
            project(rule, "猫", ("", note["B"]), note.tags, note["Перевод"]),
            answer,
            risky=nid == 519,
        )
    resolution.prepare(plan, Mock(), Operation())
    return notes


def save(plan, actions):
    return resolution.apply(plan, actions, Operation(), lambda: None, "Частотность")


def manual(row, value):
    return dict(
        id=row["id"], option=row["choices"][0]["id"], action="manual", value=value, replace=False
    )


def test_partial_review(plan, queue):
    plan.valid = False
    plan.state = "filled"
    page = resolution.page(plan, Mock(), 0, "", Operation())
    assert page["next"] == 507
    assert page["matched"] == 19
    assert resolution.page(plan, Mock(), 0, "protected", Operation())["matched"] == 0
    rows = page["cases"]
    assert {"model", "context", "detail"}.isdisjoint(rows[0])
    assert plan.counts["review"] == 19
    assert plan.counts["unsafe"] == 1
    assert resolution.page(plan, Mock(), 507, "missing", Operation())["cases"][0]["id"] == 508
    queue[503]["Перевод"] = "Кошка"
    result = save(
        plan,
        [
            manual(rows[0], 0),
            dict(id=501, action="keep"),
            manual(rows[2], 0),
            manual(rows[3], 55),
            dict(id=504, action="skip"),
        ],
    )
    assert result["finished"] == {
        500: "written",
        501: "kept",
        502: "written",
        503: "stale",
        504: "skipped",
    }
    assert queue[500]["A"] == queue[502]["B"] == "0"
    assert queue[501]["B"] == "прежнее"
    assert queue[503]["A"] == ""
    assert queue[500].tags == ["другое", "Моя::Частота::0"]
    assert plan.counts["review"] == 14
    plan.col.add_custom_undo_entry.assert_called_once()
    plan.col.merge_undo_entries.assert_called_once()
    bad = manual(rows[0], 0)
    with pytest.raises(ValueError):
        save(plan, [bad])


def test_review_rejects_bad_actions_before_writing(plan, queue):
    rows = resolution.page(plan, Mock(), 0, "", Operation())["cases"]
    good = manual(rows[0], 12)
    protected = manual(rows[1], 0)
    for bad in [
        good,
        protected,
        dict(id=519, action="skip"),
        dict(id=True, action="skip"),
        good | {"id": 501},
        good | {"id": 503, "option": "other"},
        dict(id=503, action="keep"),
        *(manual(rows[4], value) for value in (True, 1.5, "0", -1, 101, None)),
        manual(rows[4], 2) | {"score": 42},
    ]:
        with pytest.raises(ValueError):
            save(plan, [good, bad])
    plan.col.update_notes.assert_not_called()
    plan.col.add_custom_undo_entry.assert_not_called()
    save(plan, [protected | {"replace": True}])
    assert queue[501]["B"] == "0"


def test_review_stale_page_and_no_empty_undo(plan, queue):
    del queue[500]
    queue[501]["B"] = "новое"
    page = resolution.page(plan, Mock(), 0, "", Operation())
    assert page["stale"] == [500, 501]
    save(plan, [dict(id=503, action="skip")])
    plan.col.add_custom_undo_entry.assert_not_called()
    for after, category in [(-1, ""), (True, ""), (0, "ready")]:
        with pytest.raises(ValueError):
            resolution.page(plan, Mock(), after, category, Operation())


def test_cancel_before_first_batch_keeps_plan_and_calls_no_undo(plan):
    with pytest.raises(DictionaryError) as error:
        plan.fill(Operation(cancelled=lambda: True), lambda: None, "Частотность")
    assert error.value.kind == ErrorKind.CANCELLED
    assert plan.state == "cancelled"
    assert plan.counts["written"] == 0
    plan.col.update_notes.assert_not_called()
    plan.col.add_custom_undo_entry.assert_not_called()
    plan.col.undo.assert_not_called()

    plan.state = "scanned"
    plan.valid = True
    plan.counts["review"] = 1
    with pytest.raises(DictionaryError) as error:
        resolution.apply(
            plan,
            [dict(id=1, action="skip")],
            Operation(cancelled=lambda: True),
            lambda: None,
            "Частотность",
        )
    assert error.value.kind == ErrorKind.CANCELLED
    plan.col.update_notes.assert_not_called()
    plan.col.add_custom_undo_entry.assert_not_called()


def test_same_term_notes_resolved_independently_and_dual_value_skipped(plan):
    plan.db.execute("DELETE FROM notes")
    plan.counts.clear()
    rule = RULE
    plan.rules[RULE.key] = rule
    first = Identity("人気", "ニンキ", "名詞-普通名詞-一般", None)
    second = Identity("人気", "ヒトケ", "名詞-普通名詞-一般", None)
    answer = {
        "status": "ambiguous",
        "request": "人気",
        "candidates": [asdict(first), asdict(second)],
    }
    dual = {
        "pos": "名詞",
        "status": "ambiguous",
        "request": "人気",
        "candidates": [
            asdict(Identity("人気", "ニンキ", "名詞-普通名詞-一般", None, "word")),
            asdict(Identity("人気", None, None, None, "expression")),
        ],
    }
    notes = {nid: Note(nid) for nid in (600, 601, 602)}
    for nid in notes:
        notes[nid]["原文"] = "人気"
    plan.col.get_note.side_effect = notes.get
    for nid, payload in ((600, answer), (601, answer), (602, dual)):
        plan.record(
            nid,
            rule,
            project(rule, "人気", ("", ""), []),
            payload,
        )
    plan.state = "scanned"
    plan.valid = False

    class Analyzer:
        view = SimpleNamespace(has_jmdict=False, lexical=lambda _key: iter(()))

        def analyze(self, request):
            return Result(
                request,
                "人気",
                "word",
                (),
                {},
                "ambiguous",
                "",
                candidates=(first, second)
                if not request.pos
                else tuple(Identity(**item) for item in dual["candidates"]),
            )

        def candidate(self, _result, identity):
            return SimpleNamespace(
                status="complete",
                identity=identity,
                score=11 if identity.reading == "ニンキ" else 22,
                preliminary=None,
            )

    analyzer = Analyzer()
    resolution.prepare(plan, analyzer, Operation())
    first_choices = resolution._choices(plan, 600)
    second_choices = resolution._choices(plan, 601)
    result = resolution.apply(
        plan,
        [
            dict(id=600, option=first_choices[0]["id"], action="select", replace=False),
            dict(id=601, option=second_choices[1]["id"], action="select", replace=False),
            dict(id=602, action="skip"),
        ],
        Operation(),
        lambda: None,
        "Частотность",
    )
    assert result["finished"] == {600: "written", 601: "written", 602: "skipped"}
    assert (notes[600]["A"], notes[601]["A"], notes[602]["A"]) == ("11", "22", "")
    assert notes[600].tags == ["другое", "Моя::Частота::11"]
    assert notes[601].tags == ["другое", "Моя::Частота::22"]
    assert notes[602].tags == ["другое"]
    plan.col.add_custom_undo_entry.assert_called_once()
    plan.col.merge_undo_entries.assert_called_once()


def test_page_reports_original_fill_and_defers_stale(plan, queue):
    rule = plan.rules[RULE.key]
    note = queue[500]
    note["A"] = " " * 4097
    data = json.dumps({"source_digest": "x", "fields": [" " * 4097, ""], "tags": []})
    case = resolution._page_case(plan, rule, note, 500, "ambiguous", "ambiguous", data, [])
    assert [item["filled"] for item in case["fields"]] == [False, False]
    assert case["fields"][0]["value"] == " " * 4096 + "…"
    note["A"] = "значение"
    data = json.dumps({"source_digest": "x", "fields": ["значение", ""], "tags": []})
    case = resolution._page_case(plan, rule, note, 500, "ambiguous", "ambiguous", data, [])
    assert [item["filled"] for item in case["fields"]] == [True, False]

    del queue[500]
    calls = 0

    def cancelled():
        nonlocal calls
        calls += 1
        return calls >= 4

    with pytest.raises(DictionaryError) as error:
        resolution.page(plan, Mock(), 0, "", Operation(cancelled=cancelled))
    assert error.value.kind == ErrorKind.CANCELLED
    assert plan.counts["review"] == 19
    assert resolution.row_for(plan, 500)[0] == 500
    page = resolution.page(plan, Mock(), 0, "", Operation())
    assert page["stale"] == [500]
    assert plan.counts["review"] == 18
    with pytest.raises(ValueError):
        resolution.row_for(plan, 500)


@pytest.mark.parametrize("changed", ["source", "pos", "target", "tag"])
def test_review_apply_rejects_note_changed_after_page(plan, queue, changed):
    rows = resolution.page(plan, Mock(), 0, "", Operation())["cases"]
    row = next(case for case in rows if case["id"] == 502)
    action = manual(row, 0)
    note = queue[502]
    if changed == "source":
        note["原文"] = "犬"
    elif changed == "pos":
        note["Перевод"] = "Собака"
    elif changed == "target":
        note["A"] = "0"
    else:
        note.tags = ["другое", "Моя::Частота::5"]
    before = (note["原文"], note["A"], note["B"], note["Перевод"], list(note.tags))
    result = save(plan, [action])
    assert result["finished"] == {502: "stale"}
    assert before == (note["原文"], note["A"], note["B"], note["Перевод"], note.tags)
    plan.col.update_notes.assert_not_called()
    plan.col.add_custom_undo_entry.assert_not_called()


def test_review_apply_keeps_written_notes_on_undo_failure(plan, queue, caplog):
    page = resolution.page(plan, Mock(), 0, "", Operation())
    row = next(case for case in page["cases"] if case["id"] == 500)
    action = {
        "id": 500,
        "option": row["choices"][0]["id"],
        "action": "manual",
        "value": 12,
        "replace": False,
    }
    plan.col.merge_undo_entries.side_effect = RuntimeError("Undo failed")
    with caplog.at_level("ERROR", logger="anki_toolkit.anki.resolution"):
        result = resolution.apply(plan, [action], Operation(), lambda: None, "Частотность")
    assert result["state"] == "failed"
    assert result["finished"] == {500: "written"}
    assert plan.counts["written"] == 1
    assert any(record.exc_info for record in caplog.records)


def test_review_apply_reports_written_notes_when_plan_confirmation_fails(
    plan, queue, monkeypatch, caplog
):
    page = resolution.page(plan, Mock(), 0, "", Operation())
    row = next(case for case in page["cases"] if case["id"] == 500)
    action = {
        "id": 500,
        "option": row["choices"][0]["id"],
        "action": "manual",
        "value": 12,
        "replace": False,
    }

    def fail(*_args):
        raise RuntimeError("План недоступен")

    monkeypatch.setattr(plan, "transition", fail)
    with caplog.at_level("ERROR", logger="anki_toolkit.anki.resolution"):
        result = resolution.apply(plan, [action], Operation(), lambda: None, "Частотность")
    assert result["state"] == "failed"
    assert result["finished"] == {500: "written"}
    assert result["summary"]["counts"]["written"] == 1
    assert queue[500]["A"] == "12"
    assert plan.db.execute("SELECT outcome FROM notes WHERE id=500").fetchone()[0] == "written"
    assert any(record.exc_info for record in caplog.records)


def test_review_apply_write_error_before_commit_is_not_reported_as_written(plan, queue):
    page = resolution.page(plan, Mock(), 0, "", Operation())
    row = next(case for case in page["cases"] if case["id"] == 500)
    action = {
        "id": 500,
        "option": row["choices"][0]["id"],
        "action": "manual",
        "value": 12,
        "replace": False,
    }
    plan.col.update_notes.side_effect = RuntimeError("Сбой Anki")
    with pytest.raises(RuntimeError, match="Сбой Anki"):
        resolution.apply(plan, [action], Operation(), lambda: None, "Частотность")
    assert plan.counts["written"] == 0


def test_context_config_compatibility():
    from anki_toolkit.core.config import Config, ConfigValueError

    legacy = asdict(RULE)
    legacy.pop("deck")
    legacy["targets"] = list(RULE.targets)

    def parse(data):
        return Config.from_mapping({"frequency": {"rules": [data]}}).frequency.rules[0]

    assert parse(legacy) == replace(RULE, deck=None)
    for deck in (0, "0", "7.0", "9223372036854775808", "7 OR 1", "7１"):
        with pytest.raises(ConfigValueError):
            parse(legacy | {"deck": deck})
    assert parse(legacy | {"deck": "7", "reading": "読み", "pos": "品詞"}).hints == ("読み", "品詞")
    assert parse(legacy | {"context": "例文"}) == parse(legacy)
    assert "context" not in parse(legacy).to_mapping()
    col = Mock()
    config = FrequencyConfig((parse(legacy),))
    with pytest.raises(ValueError, match="Нет правил"):
        Plan(col, config, CONTEXT)
    missing_source = {key: value for key, value in legacy.items() if key != "source"}
    with pytest.raises(ConfigValueError):
        parse(missing_source)
    for hint in ("", "A", 42, False):
        with pytest.raises(ConfigValueError):
            parse(legacy | {"pos": hint})


def test_review_apply_guards_and_partial_cancellation(plan, monkeypatch):
    monkeypatch.setitem(sys.modules, "anki.utils", SimpleNamespace(strip_html=str))
    plan.db.execute(
        "UPDATE notes SET analysis=?, review='ambiguous' WHERE id=1",
        (json.dumps({"status": "not_listed"}),),
    )
    plan.counts["review"] = 1
    resolution.prepare(plan, Mock(), Operation())
    cases = resolution.page(plan, Mock(), 0, "", Operation())["cases"]
    good = manual(cases[0], 0)
    for actions in (cast(list, "bad"), [], [good] * (plan.counts["review"] + 1)):
        with pytest.raises(ValueError):
            resolution.apply(plan, actions, Operation(), lambda: None, "Частотность")
    with pytest.raises(ValueError):
        save(plan, ["bad"])
    with pytest.raises(ValueError):
        save(plan, [good, good])
    with pytest.raises(RuntimeError, match="stop"):
        resolution.apply(
            plan,
            [good],
            Operation(),
            lambda: (_ for _ in ()).throw(RuntimeError("stop")),
            "Частотность",
        )
    count = SIZE + 1
    plan.db.execute(
        "UPDATE notes SET analysis=?, outcome='ambiguous', review='ambiguous' WHERE id<=?",
        (json.dumps({"status": "not_listed"}), count),
    )
    plan.counts["review"] = plan.counts["ambiguous"] = count
    analyzer = Mock()
    plan.db.execute("DELETE FROM choices")
    resolution.prepare(plan, analyzer, Operation())
    actions = []
    for nid in range(1, count + 1):
        answer = json.loads(resolution.row_for(plan, nid)[3])
        item = resolution.options(analyzer, answer, nid, plan.id)[0]
        actions.append(dict(id=nid, option=item["id"], action="manual", replace=False, value=0))
    result = resolution.apply(
        plan,
        actions,
        Operation(cancelled=lambda: bool(plan.counts["written"])),
        lambda: None,
        "Частотность",
    )
    assert result["state"] == "cancelled"
    assert len(result["finished"]) == SIZE
    assert set(result["finished"].values()) == {"written"}
    assert plan.counts["written"] == SIZE


def test_assign_read_pos_and_undo_continuation(plan):
    rule = replace(RULE, pos="Перевод")
    plan.models["1"] = {**plan.models["1"], "fields": ["原文", "A", "B", "Перевод"]}

    def all_(query, *_args):
        if "WHERE mid=?" in query:
            return [(1, "", "猫", "", "", "Кот", 1)]
        if "FROM cards" in query:
            return [(1, 0)]
        return []

    plan.col.db.all.side_effect = all_
    rows, risky = plan.read(rule, -1, 100)
    assert rows == [(1, "", "猫", "", "", "Кот", 1)]
    assert risky == set()
    note = Note(1)
    note.tags = ["другое", "Моя::Частота::0"]
    current = json.dumps(asdict(project(RULE, "猫", ("", ""), ["Моя::Частота::0"], "")))
    plan.assign(note, RULE, current, 0)
    assert note["A"] == note["B"] == "0"
    assert note.tags == ["другое", "Моя::Частота::0"]
    plain = Note(2)
    plain.tags = ["другое"]
    plan.assign(plain, replace(RULE, prefix=None), "", 5)
    assert plain["A"] == plain["B"] == "5"
    assert plain.tags == ["другое"]
    plan.col.undo_status.return_value.last_step = 1
    stale_note = Note(1)
    with pytest.raises(ValueError):
        plan.write([stale_note], "Частотность", 2, {1: 1}, {1: "ready"})


def test_resolution_compatibility_and_text_limit(queue):
    assert resolution.compatible(None, ["n"]) is True
    assert resolution.compatible("名詞", []) is True
    assert resolution.compatible("名詞-固有名詞-組織", ["n-pr"]) is True
    assert resolution.compatible("名詞-固有名詞-組織", ["v"]) is False
    assert resolution.compatible("名詞-普通名詞-一般", ["n"]) is True
    assert resolution.compatible("動詞", ["v"]) is True
    assert resolution.compatible("動詞", ["unknown"]) is False
    assert resolution.compatible("未知", ["n"]) is False
    assert resolution.meanings(Mock(), {}) == []
    assert resolution.text("<b>" + "x" * 5000) == "x" * 4096 + "…"


def test_scope_and_hints_are_shared_by_scan_and_write(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "anki.utils", SimpleNamespace(strip_html=lambda s: re.sub("<[^>]+>", "", s))
    )
    rule = replace(RULE, targets=("A",), prefix=None, reading="B", pos="詞")
    other = replace(rule, deck="8", reading=None, pos=None)
    context = {
        "collection": "demo",
        "decks": [{"id": "7"}, {"id": "8"}],
        "types": [
            dict(model="1", name=rule.name, schema="schema", fields=["原文", "A", "B", "詞"])
        ],
    }
    connection = sqlite3.connect(":memory:")
    connection.create_function("field_at_index", 2, lambda s, i: s.split("|")[i])
    connection.executescript("""
        CREATE TABLE notes(id INTEGER PRIMARY KEY,mid INT,flds TEXT);
        CREATE TABLE cards(nid INT,did INT,odid INT,ord INT);
        INSERT INTO notes VALUES(1,1,'空く||<b>あく{空く}</b>|глагол'),
          (2,1,'空く||ｽｸ|动词'),(3,1,'空く||あく|verb'),(4,1,'空く||すく|動詞'),
          (5,1,'空く||あく|動詞'),(6,2,'空く||あく|動詞'),(7,1,'空く||あく|verb'),
          (8,1,'空く||<b>あく{明く}</b>|глагол');
        INSERT INTO cards VALUES(1,7,0,0),(1,7,0,1),(2,99,7,0),(3,7,0,0),(3,8,0,1),
          (4,8,0,0),(5,9,0,0),(6,7,0,0),(7,7,0,0),(8,7,0,0);
    """)
    col = Mock()
    col.db.all.side_effect = lambda q, *args: connection.execute(q, args).fetchall()
    col.db.first.side_effect = lambda q, *args: connection.execute(q, args).fetchone()
    col.db.list.side_effect = lambda q, *args: [r[0] for r in connection.execute(q, args)]
    col.models.get.return_value = {"type": 0, "tmpls": [{"ord": 0, "qfmt": "{{原文}}"}]}
    analyzer = Mock()
    analyzer.reading_matches.side_effect = lambda text, term: (text, term) == ("空く", "明く")
    analyzer.analyze.side_effect = lambda r: Result(
        r, r.text, "word", (), {}, "preliminary", "", preliminary=63
    )
    plan = Plan(col, FrequencyConfig((rule, other)), context)
    try:
        plan.scan(analyzer, Operation(), lambda fn, *args: fn(*args))
        assert plan.counts["total"] == 6
        assert plan.counts["overlap"] == 1
        assert plan.counts["preliminary"] == plan.counts["ready"] == 5
        assert plan.counts["review"] == 0
        analyzer.reading_matches.assert_called_once_with("空く", "明く")
        assert [(c.args[0].reading, c.args[0].pos) for c in analyzer.analyze.call_args_list] == [
            ("あく", "動詞"),
            ("スク", "動詞"),
            (None, None),
        ]
        rows = plan.db.execute("SELECT id,model FROM notes WHERE outcome='ready'").fetchall()
        assert plan.writable_ids(rows) == {1, 2, 4, 7, 8}
        connection.executescript("""
            UPDATE cards SET did=9 WHERE nid=1;
            INSERT INTO cards VALUES(2,8,0,1);
            DELETE FROM cards WHERE nid=4;
        """)
        assert plan.writable_ids(rows) == {7, 8}
        assert col.db.first.call_count == 2
    finally:
        plan.close()
        connection.close()


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        ("すく{空く}", "すく"),
        ("アク", "アク"),
        ("あく{開く}", None),
        ("あく,すく{空く}", None),
        ("*{空く}", None),
        ("漢字", None),
        ('<span data-atk-pitch="x">あく</span>', None),
    ],
)
def test_optional_reading(plan, reading, expected):
    rule = replace(RULE, reading="読み")
    analyze = Mock(return_value={"status": "not_listed"})
    plan._scan_rows(
        rule,
        [(500, "", "空く", "", "", reading, 1)],
        set(),
        analyze,
        lambda s: re.sub("<[^>]+>", "", s),
        Operation(),
    )
    analyze.assert_called_once_with("空く", expected, None)


@pytest.mark.parametrize(
    ("old", "overwrite", "outcome"),
    [
        ("63", False, "same"),
        ("", False, "ready"),
        ("62", False, "protected"),
        ("62", True, "ready"),
    ],
)
def test_preliminary_uses_regular_protection(plan, old, overwrite, outcome):
    plan.config = replace(plan.config, overwrite=overwrite)
    analyzer = Mock()
    analyzer.analyze.return_value = Result(
        Mock(), "乗り換える", "expression", (), {}, "preliminary", "", preliminary=63
    )
    answer = evaluate(analyzer, "乗り換える")
    rule = replace(RULE, prefix=None, targets=("A",))
    plan.record(500, rule, project(rule, "乗り換える", (old,), []), dict(answer))
    assert plan.page(499)["rows"][0]["outcome"] == outcome
    assert plan.counts["review"] == int(outcome == "protected")


def test_scan_reports_stale_when_note_moves_between_rule_passes(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "anki.utils",
        SimpleNamespace(strip_html=lambda value: re.sub("<[^>]+>", "", value)),
    )
    rule7 = replace(RULE, targets=("A",), prefix=None)
    rule8 = replace(rule7, deck="8")
    context = {
        "collection": "demo",
        "decks": [{"id": "7"}, {"id": "8"}],
        "types": [dict(model="1", name=rule7.name, schema="schema", fields=["原文", "A", "B"])],
    }
    connection = sqlite3.connect(":memory:")
    connection.create_function("field_at_index", 2, lambda value, index: value.split("|")[index])
    connection.executescript(
        """
        CREATE TABLE notes(id INTEGER PRIMARY KEY,mid INT,flds TEXT);
        CREATE TABLE cards(nid INT,did INT,odid INT,ord INT);
        INSERT INTO notes VALUES(1,1,'猫||');
        INSERT INTO notes VALUES(2,1,'犬||');
        INSERT INTO cards VALUES(1,7,0,0);
        INSERT INTO cards VALUES(2,8,0,0);
        """
    )
    col = Mock()
    col.db.all.side_effect = lambda query, *args: connection.execute(query, args).fetchall()
    col.db.first.side_effect = lambda query, *args: connection.execute(query, args).fetchone()
    col.db.list.side_effect = lambda query, *args: [
        row[0] for row in connection.execute(query, args)
    ]
    col.models.get.return_value = {"type": 0, "tmpls": [{"ord": 0, "qfmt": "{{原文}}"}]}
    analyzer = Mock()
    analyzer.analyze.return_value = Result(Mock(), "猫", "word", (), {}, "not_listed", "")
    plan = Plan(col, FrequencyConfig((rule7, rule8)), context)
    calls = 0

    def run(function, *args):
        nonlocal calls
        result = function(*args)
        calls += 1
        if calls == 2:
            connection.execute("UPDATE cards SET did=8 WHERE nid=1")
        return result

    try:
        with pytest.raises(ValueError, match=STALE):
            plan.scan(analyzer, Operation(), run)
    finally:
        plan.close()
        connection.close()


def test_long_source_skips_reading_hint(plan):
    rule = replace(RULE, reading="読み")
    analyze = Mock(return_value={"status": "not_listed"})
    reading_matches = Mock(side_effect=AssertionError("Длинный источник не должен разбираться."))
    plan._scan_rows(
        rule,
        [(500, "", "猫" * 30000, "", "", "ねこ{犬}", 1)],
        set(),
        analyze,
        lambda value: value,
        Operation(),
        reading_matches,
    )
    reading_matches.assert_not_called()
    analyze.assert_not_called()
    assert plan.page(499)["rows"][0]["outcome"] == "invalid"


def test_unrecognized_pos_hint_is_ignored(plan):
    rule = replace(RULE, pos="品詞")
    analyze = Mock(return_value={"status": "not_listed"})
    plan._scan_rows(
        rule,
        [(500, "", "空く", "", "", "名詞-ошибка", 1)],
        set(),
        analyze,
        lambda value: value,
        Operation(),
    )
    analyze.assert_called_once_with("空く", None, None)


def test_known_pos_accepts_only_known_prefixes():
    assert known_pos("名詞-普通名詞-一般") == "名詞-普通名詞-一般"
    assert known_pos("名詞-固有名詞-組織") == "名詞-固有名詞-組織"
    assert known_pos("形容動詞-一般") == "形状詞-一般"
    assert known_pos("phrase") == "連語"
    assert known_pos("名詞-ошибка") is None
    assert known_pos("名詞-普通名詞-一般-лишнее") is None


def _sqlite_col(connection):
    col = Mock()
    col.db.all.side_effect = lambda q, *args: connection.execute(q, args).fetchall()
    col.db.first.side_effect = lambda q, *args: connection.execute(q, args).fetchone()
    col.db.list.side_effect = lambda q, *args: [r[0] for r in connection.execute(q, args)]
    col.models.get.return_value = {"type": 0, "tmpls": [{"ord": 0, "qfmt": "{{原文}}"}]}
    return col


def _sqlite_context(*decks):
    return {
        "collection": "demo",
        "decks": [{"id": deck_id, "name": name} for deck_id, name in decks],
        "types": [dict(model="1", name=RULE.name, schema="schema", fields=["原文", "A", "B"])],
    }


def _preliminary_analyzer():
    analyzer = Mock()
    analyzer.analyze.side_effect = lambda request: Result(
        request, request.text, "word", (), {}, "preliminary", "", preliminary=63
    )
    return analyzer


def test_deck_scope_includes_descendants_excludes_siblings_and_filtered_home(monkeypatch):
    monkeypatch.setitem(sys.modules, "anki.utils", SimpleNamespace(strip_html=lambda value: value))
    rule = replace(RULE, targets=("A",), prefix=None)
    context = _sqlite_context(
        ("7", "Parent"),
        ("8", "Parent::Child"),
        ("9", "Parent::Child::Grand"),
        ("10", "Parent2"),
        ("11", "Parent::Sibling"),
    )
    connection = sqlite3.connect(":memory:")
    connection.create_function("field_at_index", 2, lambda value, index: value.split("|")[index])
    connection.executescript("""
        CREATE TABLE notes(id INTEGER PRIMARY KEY,mid INT,flds TEXT);
        CREATE TABLE cards(nid INT,did INT,odid INT,ord INT);
        INSERT INTO notes VALUES
          (1,1,'犬||'),(2,1,'猫||'),(3,1,'鳥||'),(4,1,'魚||'),
          (5,1,'花||'),(6,2,'月||'),(7,1,'星||');
        INSERT INTO cards VALUES
          (1,8,0,0),(2,8,0,0),(2,9,0,1),(3,99,9,0),(4,10,0,0),
          (5,7,0,0),(5,8,0,1),(6,7,0,0),(7,11,0,0);
    """)
    col = _sqlite_col(connection)
    analyzer = _preliminary_analyzer()
    plan = Plan(col, FrequencyConfig((rule,)), context)
    try:
        plan.scan(analyzer, Operation(), lambda fn, *args: fn(*args))
        assert plan.counts["total"] == 5
        assert plan.counts["overlap"] == 0
        assert plan.counts["ready"] == plan.counts["preliminary"] == 5
        assert {call.args[0].text for call in analyzer.analyze.call_args_list} == {
            "犬",
            "猫",
            "花",
            "星",
            "鳥",
        }
        rows = plan.db.execute("SELECT id,model FROM notes WHERE outcome='ready'").fetchall()
        assert plan.writable_ids(rows) == {1, 2, 3, 5, 7}
        connection.executescript("""
            UPDATE cards SET did=10 WHERE nid=1;
            UPDATE cards SET did=10,odid=0 WHERE nid=3;
            DELETE FROM cards WHERE nid=2 AND did=9;
            INSERT INTO cards VALUES(2,10,0,2);
            DELETE FROM cards WHERE nid=5;
        """)
        assert plan.writable_ids(rows) == {2, 7}
    finally:
        plan.close()
        connection.close()


def test_parent_and_child_rules_overlap_without_priority(monkeypatch):
    monkeypatch.setitem(sys.modules, "anki.utils", SimpleNamespace(strip_html=lambda value: value))
    parent = replace(RULE, deck="7", targets=("A",), prefix=None)
    child = replace(parent, deck="8")
    context = _sqlite_context(
        ("7", "Parent"),
        ("8", "Parent::Child"),
        ("9", "Parent::Child::Grand"),
        ("10", "Parent::Sibling"),
        ("11", "Parent2"),
    )
    connection = sqlite3.connect(":memory:")
    connection.create_function("field_at_index", 2, lambda value, index: value.split("|")[index])
    connection.executescript("""
        CREATE TABLE notes(id INTEGER PRIMARY KEY,mid INT,flds TEXT);
        CREATE TABLE cards(nid INT,did INT,odid INT,ord INT);
        INSERT INTO notes VALUES
          (1,1,'犬||'),(2,1,'猫||'),(3,1,'鳥||'),(4,1,'魚||'),(5,1,'花||'),(6,1,'月||');
        INSERT INTO cards VALUES
          (1,8,0,0),(2,7,0,0),(3,9,0,0),(4,10,0,0),(5,11,0,0),
          (6,8,0,0),(6,10,0,1);
    """)
    col = _sqlite_col(connection)
    plan = Plan(col, FrequencyConfig((parent, child)), context)
    try:
        plan.scan(_preliminary_analyzer(), Operation(), lambda fn, *args: fn(*args))
        assert plan.counts["total"] == 5
        assert plan.counts["overlap"] == 3
        assert plan.counts["ready"] == plan.counts["preliminary"] == 2
        rows = plan.db.execute("SELECT id,model FROM notes WHERE outcome='ready'").fetchall()
        assert plan.writable_ids(rows) == {2, 4}
        all_rows = plan.db.execute("SELECT id,model FROM notes WHERE outcome!='overlap'").fetchall()
        connection.execute("UPDATE cards SET did=8 WHERE nid=2")
        connection.execute("UPDATE cards SET did=9 WHERE nid=4")
        connection.execute("UPDATE cards SET did=7 WHERE nid=1")
        assert plan.writable_ids([*all_rows, (1, parent.key)]) == {1}
    finally:
        plan.close()
        connection.close()


def test_plan_rejects_deck_hierarchy_change(plan):
    changed = _sqlite_context(("7", "Переименована"))
    with pytest.raises(ValueError, match="иерархия колод"):
        plan.validate(changed)


@pytest.mark.parametrize(
    ("source", "expected_text", "expected_reading"),
    [
        ("空く", "空く", None),
        ("{空く}", "空く", None),
        ("*{空く}", "空く", None),
        ("あく{空く}", "空く", "あく"),
        ("アク{空く}", "空く", "アク"),
        ("ｽｸ{空く}", "空く", "スク"),
        ("あく,すく{空く}", "空く", None),
        ("<b>あく{空く}</b>", "空く", "あく"),
        ("<ruby>空く<rt>あく</rt></ruby>", "空く", None),
        ("{<b>空く</b>}", "空く", None),
        (" あく{空く} ", "空く", "あく"),
        ("雪が降る", "雪が降る", None),
    ],
)
def test_source_pitch_syntax_matches_plain_frequency_request(
    plan, source, expected_text, expected_reading
):
    rule = replace(RULE, targets=("A",), prefix=None)
    analyze = Mock(return_value={"status": "not_listed"})
    plan._scan_rows(
        rule,
        [(500, "", source, "", 1)],
        set(),
        analyze,
        lambda value: re.sub(r"<[^>]+>", "", value),
        Operation(),
    )
    analyze.assert_called_once_with(expected_text, expected_reading, None)
    answer = plan.page(499)["rows"][0]["result"]
    assert answer["request"] == expected_text
    assert answer["reading"] == expected_reading


@pytest.mark.parametrize(
    "source",
    [
        "{空く",
        "あく{空く",
        "{空く}{犬}",
        "あく{空く}лишнее",
        "空く}",
        "{{空く}}",
        "あく,あく{空く}",
        "あく,{空く}",
        "{" + "猫" * 513 + "}",
    ],
)
def test_invalid_source_pitch_syntax_has_no_analysis(plan, source):
    rule = replace(RULE, targets=("A",), prefix=None)
    analyze = Mock()
    plan._scan_rows(
        rule,
        [(500, "", source, "", 1)],
        set(),
        analyze,
        lambda value: value,
        Operation(),
    )
    analyze.assert_not_called()
    row = plan.page(499)["rows"][0]
    assert row["outcome"] == "invalid"
    assert row["result"]["status"] == "invalid"
    assert row["result"].get("score") is None


@pytest.mark.parametrize(
    ("source", "reading", "pos", "hint", "expected"),
    [
        ("{空く}", "B", None, "あく{空く}", ("空く", "あく", None)),
        ("*{空く}", "B", None, "すく", ("空く", "すく", None)),
        ("あく{空く}", "B", None, "アク{空く}", ("空く", "アク", None)),
        ("あく,すく{空く}", "B", None, "あく{空く}", ("空く", "あく", None)),
        ("あく{空く}", "B", None, "漢字", ("空く", "あく", None)),
        ("あく{空く}", "B", None, '<span data-atk-pitch="x">すく</span>', ("空く", "あく", None)),
        ("あく{空く}", None, "C", "глагол", ("空く", "あく", "動詞")),
        ("{空く}", None, "C", "глагол", ("空く", None, "動詞")),
        ("雪が降る", None, None, "", ("雪が降る", None, None)),
    ],
)
def test_source_syntax_combines_with_hints(plan, source, reading, pos, hint, expected):
    rule = replace(
        RULE,
        targets=("A",),
        prefix=None,
        reading="B" if reading else None,
        pos="C" if pos else None,
    )
    fields = [""]
    if reading:
        fields.append(hint)
    if pos:
        fields.append(hint)
    analyze = Mock(return_value={"status": "not_listed"})
    plan._scan_rows(
        rule,
        [(500, "", source, *fields, 1)],
        set(),
        analyze,
        lambda value: re.sub(r"<[^>]+>", "", value),
        Operation(),
    )
    analyze.assert_called_once_with(*expected)


def test_source_reading_hint_confirmation_and_mismatch(plan):
    rule = replace(RULE, targets=("A",), prefix=None, reading="B")
    matches = Mock(side_effect=lambda text, term: (text, term) == ("空く", "明く"))
    analyze = Mock(return_value={"status": "not_listed"})
    plan._scan_rows(
        rule,
        [(500, "", "{空く}", "", "あく{明く}", 1)],
        set(),
        analyze,
        lambda value: value,
        Operation(),
        matches,
    )
    matches.assert_called_once_with("空く", "明く")
    analyze.assert_called_once_with("空く", "あく", None)
    matches.reset_mock()
    analyze.reset_mock()
    plan._scan_rows(
        rule,
        [(501, "", "空く", "", "あく{開く}", 1)],
        set(),
        analyze,
        lambda value: value,
        Operation(),
        lambda text, term: False,
    )
    analyze.assert_called_once_with("空く", None, None)


def test_same_spelling_notes_use_their_own_source_and_hint_refinements(plan):
    rule = replace(RULE, targets=("A",), prefix=None, reading="B")
    analyze = Mock(return_value={"status": "not_listed"})
    plan._scan_rows(
        rule,
        [
            (500, "", "空く", "", "あく{空く}", 1),
            (501, "", "空く", "", "すく{空く}", 1),
            (502, "", "すく{空く}", "", "", 1),
        ],
        set(),
        analyze,
        lambda value: value,
        Operation(),
    )
    assert [call.args for call in analyze.call_args_list] == [
        ("空く", "あく", None),
        ("空く", "すく", None),
        ("空く", "すく", None),
    ]
    rows = plan.page(499)["rows"]
    assert [row["result"]["reading"] for row in rows] == ["あく", "すく", "すく"]


def test_review_rejects_changed_reading_hint(plan, monkeypatch):
    monkeypatch.setitem(sys.modules, "anki.utils", SimpleNamespace(strip_html=lambda value: value))
    rule = replace(RULE, targets=("A",), prefix=None, reading="B")
    plan.rules[rule.key] = rule
    note = Note(600)
    note["原文"] = "空く"
    note["A"] = ""
    note["B"] = "あく{空く}"
    note.tags = []
    plan.col.get_note.side_effect = lambda nid: note if nid == 600 else None
    plan.col.db.list.side_effect = lambda query, *_args: (
        [600] if "SELECT id FROM notes WHERE id IN" in query else []
    )
    plan.record(
        600,
        rule,
        project(rule, "空く", ("",), [], "あく{空く}"),
        {"status": "not_listed", "request": "空く", "reading": "あく"},
    )
    plan.state = "scanned"
    resolution.prepare(plan, Mock(), Operation())
    page = resolution.page(plan, Mock(), 0, "", Operation())
    row = page["cases"][0]
    action = manual(row, 55)
    note["B"] = "すく{空く}"
    result = save(plan, [action])
    assert result["finished"] == {600: "stale"}
    assert note["A"] == ""
    plan.col.update_notes.assert_not_called()
    plan.col.add_custom_undo_entry.assert_not_called()


@pytest.mark.parametrize(
    ("inferred", "expected"),
    [(True, None), (False, "freqHintMismatch")],
)
def test_review_reason_accounts_for_inferred_reading(plan, monkeypatch, inferred, expected):
    monkeypatch.setitem(sys.modules, "anki.utils", SimpleNamespace(strip_html=lambda value: value))
    rule = replace(RULE, targets=("A",), prefix=None, reading="B")
    plan.rules[rule.key] = rule
    note = Note(600)
    note["原文"] = "空く"
    note["A"] = ""
    note["B"] = ""
    note.tags = []
    plan.col.get_note.side_effect = lambda nid: note if nid == 600 else None
    plan.col.db.list.side_effect = lambda query, *_args: (
        [600] if "SELECT id FROM notes WHERE id IN" in query else []
    )
    answer = {
        "status": "unresolved",
        "reason": "Недостаточно данных для разбора.",
        "unit": "word",
        "request": "空く",
        "reading": "あく",
        **({"inferred": True} if inferred else {}),
    }
    plan.record(600, rule, project(rule, "空く", ("",), [], ""), answer)
    plan.state = "scanned"
    resolution.prepare(plan, Mock(), Operation())
    case = resolution.page(plan, Mock(), 0, "", Operation())["cases"][0]
    assert case["reason"] == expected


@pytest.mark.parametrize(
    ("source", "hint"),
    [
        ("あく{空く}", "すく{空く}"),
        ("あく,すく{空く}", "ねこ{空く}"),
        ("あく{空く}", "すく"),
        ("あく,すく{空く}", "ねこ"),
    ],
)
def test_conflicting_explicit_readings_stay_ambiguous(plan, monkeypatch, source, hint):
    monkeypatch.setitem(sys.modules, "anki.utils", SimpleNamespace(strip_html=lambda value: value))
    rule = replace(RULE, targets=("A",), prefix=None, reading="B")
    plan.rules[rule.key] = rule
    analyze = Mock()
    plan._scan_rows(
        rule,
        [(500, "", source, "", hint, 1)],
        set(),
        analyze,
        lambda value: value,
        Operation(),
    )
    analyze.assert_not_called()
    row = plan.page(499)["rows"][0]
    assert row["outcome"] == "ambiguous"
    assert row["result"]["status"] == "ambiguous"
    assert row["result"]["conflict"] is True
    assert row["result"].get("score") is None
    assert row["result"]["reason"] == "freqReadingConflict"
    assert plan.counts["ambiguous"] == plan.counts["review"] == 1
    note = Note(500)
    note["原文"] = source
    note["B"] = hint
    note.tags = []
    plan.col.get_note.side_effect = lambda nid: note if nid == 500 else None
    plan.col.db.list.side_effect = lambda query, *_args: (
        [500] if "SELECT id FROM notes WHERE id IN" in query else []
    )
    analyzer = Mock()
    resolution.prepare(plan, analyzer, Operation())
    case = resolution.page(plan, analyzer.view, 0, "", Operation())["cases"][0]
    analyzer.analyze.assert_not_called()
    (choice,) = case["choices"]
    assert choice["identity"] is None
    assert choice["score"] is None
    assert choice["preliminary"] is None
    assert case["reason"] == row["result"]["reason"]


def test_source_pitch_syntax_end_to_end_with_real_analyzer(tmp_path, monkeypatch):
    from anki_toolkit.modules.frequency import Analyzer, Request

    from .test_frequency_analysis import install

    monkeypatch.setitem(
        sys.modules,
        "anki.utils",
        SimpleNamespace(strip_html=lambda value: re.sub(r"<[^>]+>", "", value)),
    )
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    rule = replace(RULE, targets=("A",), prefix=None, reading="B")
    context = _sqlite_context(("7", "Parent"), ("8", "Parent::Child"))
    sources = [
        ("端", ""),
        ("{端}", ""),
        ("はし{端}", ""),
        ("はた{端}", ""),
        ("はし,はた{端}", ""),
        ("はし{端}", "はた{端}"),
        ("<b>はし{端}</b>", ""),
    ]
    connection = sqlite3.connect(":memory:")
    connection.create_function("field_at_index", 2, lambda value, index: value.split("|")[index])
    connection.executescript(
        "CREATE TABLE notes(id INTEGER PRIMARY KEY,mid INT,flds TEXT);"
        "CREATE TABLE cards(nid INT,did INT,odid INT,ord INT);"
    )
    for nid, (source, hint) in enumerate(sources, 1):
        connection.execute("INSERT INTO notes VALUES(?,?,?)", (nid, 1, f"{source}||{hint}"))
        connection.execute("INSERT INTO cards VALUES(?,?,?,0)", (nid, 8, 0))
    col = _sqlite_col(connection)
    plan = Plan(col, FrequencyConfig((rule,)), context)
    try:
        with service.frequency_snapshot() as view:
            analyzer = Analyzer(view)
            expected = {
                "plain": analyzer.analyze(Request("端")),
                "はし": analyzer.analyze(Request("端", reading="はし")),
                "はた": analyzer.analyze(Request("端", reading="はた")),
            }
            plan.scan(analyzer, Operation(), lambda fn, *args: fn(*args))
            rows = {
                row["id"]: cast(dict[str, Any], row["result"]) for row in plan.page(0, 100)["rows"]
            }
            assert rows[1]["status"] == rows[2]["status"] == "ambiguous"
            assert rows[1]["candidates"] == rows[2]["candidates"]
            assert sorted(rows[1]["candidates"], key=json.dumps) == sorted(
                (asdict(item) for item in expected["plain"].candidates), key=json.dumps
            )
            for nid in (3, 7):
                answer = rows[nid]
                assert answer["status"] == "complete"
                assert answer["score"] == expected["はし"].score
                assert answer["identity"]["reading"] == "はし"
            assert rows[4]["status"] == "preliminary"
            assert rows[4]["preliminary"] == expected["はた"].preliminary
            assert rows[5]["status"] == "ambiguous"
            assert rows[5]["candidates"] == rows[1]["candidates"]
            conflict = rows[6]
            assert conflict["status"] == "ambiguous"
            assert conflict["conflict"] is True
            assert conflict.get("score") is None
            assert conflict.get("preliminary") is None
            assert plan.counts["complete"] == 2
            assert plan.counts["preliminary"] == 1
            assert plan.counts["ambiguous"] == 4
            assert plan.counts["ready"] == 3
    finally:
        plan.close()
        connection.close()


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("ПЕРЕХОДНЫЙ глагол", "他動詞"),
        ("transitive verb", "他動詞"),
        ("及物动词", "他動詞"),
        ("自動詞", "自動詞"),
        ("непереходный глагол", "自動詞"),
        ("intransitive verb", "自動詞"),
        ("不及物动词", "自動詞"),
        ("переходный / непереходный глагол", "動詞"),
        ("(する) Глагол", "サ変"),
        ("(の) Прилагательное", "の形容詞"),
    ],
)
def test_verb_and_compound_hints(label, expected):
    assert known_pos(label) == expected


def test_single_pitch_field_uses_only_unique_readings(plan):
    from anki_toolkit.dictionaries.lexical import ReadingFacts, ReadingLookup
    from anki_toolkit.modules.pitch_accent.resolution import unique_reading

    rule = replace(RULE, targets=("A",), prefix=None, reading=RULE.source)
    first = ReadingFacts("test", "1", "あく", reading_priorities=("ichi1",))
    second = ReadingFacts("test", "1", "すく")
    assert unique_reading(ReadingLookup("found", (first, second))) is None
    infer = Mock(return_value=unique_reading(ReadingLookup("found", (first,))))
    sources = ["{空く}", "すく{空く}", "*{空く}", "あく,すく{空く}"]
    plan._scan_rows(
        rule,
        [(i, "", s, "", s, 1) for i, s in enumerate(sources, 500)],
        set(),
        lambda *_: {"status": "not_listed"},
        str,
        Operation(),
        infer=infer,
    )
    rows = [item["result"] for item in plan.page(499)["rows"]]
    assert [item["reading"] for item in rows] == ["あく", "すく", None, None]
    assert [bool(item.get("inferred")) for item in rows] == [True, False, False, False]
    infer.assert_called_once_with("空く", None)


def test_prepared_page_never_reopens_lexicon(plan, queue, monkeypatch):
    def unexpected(*_):
        pytest.fail("Повторная подготовка вариантов")

    monkeypatch.setattr(resolution, "options", unexpected)
    monkeypatch.setattr(resolution, "meanings", unexpected)
    view = SimpleNamespace(has_jmdict=True)
    first = resolution.page(plan, view, 0, "", Operation())["cases"][0]
    assert first == resolution.page(plan, view, 0, "missing", Operation())["cases"][0]
    save(plan, [manual(first, 0)])
    assert queue[first["id"]]["A"] == "0"
