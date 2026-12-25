"""Сквозные контракты инженерных команд на изолированном хранилище."""

import json
import tracemalloc
from pathlib import Path

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.core.diagnostics import current
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.dictionaries.user import UserEntry, validated


def test_settings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "settings.json"
    args = ["--config", str(path), "--json"]
    assert main(["config", "set", "display.outline_width", "3.5", *args]) == 0
    from anki_toolkit import default_config

    radius = default_config().display.corner_radius
    assert main(["config", "set", "display.corner_radius", str(radius + 1), *args]) == 0
    before = path.read_bytes()
    assert json.loads(before)["display"]["corner_radius"] == radius + 1
    assert main(["config", "set", "display.outline_width", "true", *args]) == 1
    assert path.read_bytes() == before
    assert main(["config", "reset", "display.corner_radius", *args]) == 0
    assert json.loads(path.read_bytes())["display"]["outline_width"] == 3.5
    assert json.loads(path.read_bytes())["display"]["corner_radius"] == radius
    capsys.readouterr()
    assert main(["doctor", "--json"]) == 4
    assert json.loads(capsys.readouterr().out)["reason"] == "not_configured"


def test_transfer(tmp_path: Path) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    args = ["dictionary", "user"]
    path = tmp_path / "entries.json"
    first = UserEntry("眉毛", "まゆげ", (1, "LHH"))
    other = UserEntry("雨", "あめ", (1,))
    service.save_user_entries([first, other])
    assert main([*args, "export", "--data-dir", str(db), "--output", str(path)]) == 0
    exported = json.loads(path.read_bytes())
    assert exported["version"] == 1
    assert all(set(item) == {"term", "reading", "positions"} for item in exported["entries"])
    new = tmp_path / "new"
    target = DictionaryService(new)
    load = [*args, "import", "--input", str(path), "--data-dir", str(new), "--json"]
    assert main(load) == 0
    assert not new.exists()
    assert main([*load, "--apply"]) == 0
    assert target.user_entries() == (first, other)
    assert main([*load, "--apply"]) == 0
    stale = target.user_entries_snapshot()
    target.save_user_entries([UserEntry("雨", "あめ", (0,))], previous=other)
    keys = frozenset({other.key})
    with pytest.raises(DictionaryError):
        target.save_user_entries([other], expected=stale, replacements=keys)
    before = target.user_entries()
    assert main([*load, "--apply"]) == 5
    assert target.user_entries() == before
    assert main([*load, "--apply", "--replace", "雨", "あめ"]) == 0
    assert target.user_entries() == (first, other)
    doc = json.loads(path.read_bytes())
    doc["entries"].append({"term": "例", "reading": "れい", "positions": [99]})
    path.write_text(json.dumps(doc), "utf-8")
    assert main([*load, "--apply"]) == 5
    assert target.user_entries() == (first, other)


def test_transfer_plan_limits_accent_conflicts_and_pair_replacement(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    service.save_user_entries([UserEntry("雨", "あめ", (1,), 10, pos="名詞")])
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "雨",
                        "reading": "あめ",
                        "positions": [1],
                        "frequency": 20,
                        "unit": "word",
                        "pos": "動詞",
                        "sublemma": None,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    before = service.user_entries()
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
    ]
    assert main(args) == 5
    report = json.loads(capsys.readouterr().out)
    assert report["conflicts"] == [0]
    assert report["conflict_count"] == 1
    assert service.user_entries() == before
    assert main([*args, "--apply", "--replace", "雨", "あめ"]) == 0
    assert service.user_entries() == (UserEntry("雨", "あめ", (1,), 20, pos="動詞"),)


def test_transfer_plan_counts_pair_replacement_once(tmp_path: Path, capsys) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    service.save_user_entries([UserEntry("雨", "あめ", (1,))])
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {"term": "雨", "reading": "あめ", "positions": [], "frequency": 10},
                    {
                        "term": "雨",
                        "reading": "あめ",
                        "positions": [1],
                        "frequency": 20,
                        "pos": "名詞",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--replace",
        "雨",
        "あめ",
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == 1
    assert report["replace"] == 1
    assert main([*args, "--apply"]) == 0
    assert service.user_entries() == (
        UserEntry("雨", "あめ", (), 10),
        UserEntry("雨", "あめ", (1,), 20, pos="名詞"),
    )


def test_transfer_plan_does_not_remove_unchanged_accent_for_incoming_duplicate(
    tmp_path: Path, capsys
) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    saved = UserEntry("雨", "あめ", (1,))
    service.save_user_entries([saved])
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {"term": "雨", "reading": "あめ", "positions": [1]},
                    {
                        "term": "雨",
                        "reading": "あめ",
                        "positions": [1],
                        "frequency": 20,
                        "pos": "名詞",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--apply",
        "--replace",
        "雨",
        "あめ",
    ]
    assert main(args) == 5
    report = json.loads(capsys.readouterr().out)
    assert report["conflicts"] == [1]
    assert service.user_entries() == (saved,)


def test_transfer_preserves_legacy_pos_alias_duplicates(tmp_path: Path, capsys) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    alias = validated("奇麗", "きれい", (), 87, pos="na-adjective")
    canonical = validated("奇麗", "きれい", (), 42, pos="形状詞")
    service._save_user_entries(None, (alias, canonical))
    exported = tmp_path / "entries.json"
    assert (
        main(
            [
                "dictionary",
                "user",
                "export",
                "--data-dir",
                str(db),
                "--output",
                str(exported),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert len(json.loads(exported.read_text("utf8"))["entries"]) == 2

    base = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(exported),
        "--json",
    ]
    assert main([*base, "--data-dir", str(db)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["conflict_count"] == 0
    assert report["unchanged"] == 2
    assert report["applied"] is False
    assert set(DictionaryService(db).user_entries()) == {alias, canonical}

    document = json.loads(exported.read_text("utf8"))
    for item in document["entries"]:
        if item["pos"] == "na-adjective":
            item["frequency"] = 77
    modified = tmp_path / "modified.json"
    modified.write_text(json.dumps(document), encoding="utf8")
    modified_args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(modified),
        "--data-dir",
        str(db),
        "--json",
        "--apply",
        "--replace",
        "奇麗",
        "きれい",
    ]
    assert main(modified_args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["conflict_count"] == 0
    assert report["unchanged"] == 1
    assert report["replace"] == 1
    assert report["applied"] is True
    assert set(DictionaryService(db).user_entries()) == {
        validated("奇麗", "きれい", (), 77, pos="na-adjective"),
        canonical,
    }

    fresh = tmp_path / "fresh"
    assert main([*base, "--data-dir", str(fresh), "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["conflict_count"] == 0
    assert report["add"] == 2
    assert report["applied"] is True
    assert set(DictionaryService(fresh).user_entries()) == {alias, canonical}


def test_transfer_replacement_preserves_adjacent_alias_entry(tmp_path: Path, capsys) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    japanese = validated("走る", "はしる", (), 87, pos="動詞")
    english = validated("走る", "はしる", (), 42, pos="verb")
    service._save_user_entries(None, (japanese, english))
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [],
                        "frequency": 88,
                        "unit": "word",
                        "pos": "動詞",
                        "sublemma": None,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--replace",
        "走る",
        "はしる",
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == 0
    assert report["replace"] == 1
    assert main([*args, "--apply"]) == 0
    capsys.readouterr()
    assert set(DictionaryService(db).user_entries()) == {
        validated("走る", "はしる", (), 88, pos="動詞"),
        english,
    }


def test_transfer_logical_replacement_expands_to_selected_stored_keys(
    tmp_path: Path, capsys
) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    service._save_user_entries(
        None,
        (
            validated("走る", "はしる", (), 87, pos="動詞"),
            validated("走る", "はしる", (), 42, pos="verb"),
        ),
    )
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [],
                        "frequency": 88,
                        "unit": "word",
                        "pos": "глагол",
                        "sublemma": None,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--replace",
        "走る",
        "はしる",
        "--apply",
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == 0
    assert report["replace"] == 2
    assert report["unchanged"] == 0
    assert report["conflict_count"] == 0
    assert DictionaryService(db).user_entries() == (
        validated("走る", "はしる", (), 88, pos="глагол"),
    )


def test_transfer_logical_replacement_removes_other_accented_pos(tmp_path: Path, capsys) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    service._save_user_entries(
        None,
        (
            validated("猫", "ねこ", (), 10, pos="noun"),
            validated("猫", "ねこ", (1,), 42, pos="名詞-普通名詞-一般"),
        ),
    )
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "猫",
                        "reading": "ねこ",
                        "positions": [2],
                        "frequency": 88,
                        "unit": "word",
                        "pos": "名詞",
                        "sublemma": None,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    base = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
    ]
    before = DictionaryService(db).user_entries()
    assert main(base) == 5
    report = json.loads(capsys.readouterr().out)
    assert report["conflicts"] == [0]
    assert DictionaryService(db).user_entries() == before
    assert main([*base, "--replace", "猫", "ねこ", "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == 0
    assert report["replace"] == 2
    assert report["conflict_count"] == 0
    assert report["applied"] is True
    assert DictionaryService(db).user_entries() == (validated("猫", "ねこ", (2,), 88, pos="名詞"),)


def test_transfer_counts_addition_alongside_logical_replacement(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    service._save_user_entries(
        None,
        (
            validated("走る", "はしる", (), 87, pos="動詞"),
            validated("走る", "はしる", (), 42, pos="verb"),
        ),
    )
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [],
                        "frequency": 88,
                        "unit": "word",
                        "pos": "глагол",
                        "sublemma": None,
                    },
                    {
                        "term": "猫",
                        "reading": "ねこ",
                        "positions": [],
                        "frequency": 50,
                        "unit": "word",
                        "pos": "名詞",
                        "sublemma": None,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--replace",
        "走る",
        "はしる",
        "--apply",
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == 1
    assert report["replace"] == 2
    assert report["conflict_count"] == 0
    assert report["applied"] is True
    assert set(service.user_entries()) == {
        validated("走る", "はしる", (), 88, pos="глагол"),
        validated("猫", "ねこ", (), 50, pos="名詞"),
    }


@pytest.mark.parametrize(
    ("extra", "additions"),
    [
        ([], 0),
        (
            [
                {
                    "term": "猫",
                    "reading": "ねこ",
                    "positions": [],
                    "frequency": 50,
                    "unit": "word",
                    "pos": "名詞",
                    "sublemma": None,
                }
            ],
            1,
        ),
    ],
)
def test_transfer_plan_counts_overlapping_replacement_claims(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extra: list[dict[str, object]],
    additions: int,
) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    accented = validated("走る", "はしる", (1,), 42, pos="verb")
    plain = validated("走る", "はしる", (), 87, pos="動詞")
    service._save_user_entries(None, (accented, plain))
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [],
                        "frequency": 50,
                        "unit": "word",
                        "pos": "глагол",
                        "sublemma": None,
                    },
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [1],
                        "frequency": 60,
                        "unit": "word",
                        "pos": "名詞",
                        "sublemma": None,
                    },
                    *extra,
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--replace",
        "走る",
        "はしる",
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == additions
    assert report["replace"] == 2
    assert report["conflict_count"] == 0
    assert report["applied"] is False
    assert main([*args, "--apply"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == additions
    assert report["replace"] == 2
    assert report["applied"] is True
    expected = {
        validated("走る", "はしる", (), 50, pos="глагол"),
        validated("走る", "はしる", (1,), 60, pos="名詞"),
    }
    if extra:
        expected.add(validated("猫", "ねこ", (), 50, pos="名詞"))
    assert set(service.user_entries()) == expected


def test_transfer_counts_accent_collision_without_addition(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    service._save_user_entries(None, (validated("雨", "あめ", (1,), 10, pos="名詞"),))
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "雨",
                        "reading": "あめ",
                        "positions": [1],
                        "frequency": 20,
                        "unit": "word",
                        "pos": "動詞",
                        "sublemma": None,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "dictionary",
                "user",
                "import",
                "--input",
                str(path),
                "--data-dir",
                str(db),
                "--json",
                "--replace",
                "雨",
                "あめ",
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["add"] == 0
    assert report["replace"] == 1
    assert report["conflict_count"] == 0


def test_transfer_keeps_unchanged_draft_replaced_by_other_draft(tmp_path: Path, capsys) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    unchanged = validated("走る", "はしる", (), 87, pos="動詞")
    service._save_user_entries(None, (unchanged,))
    other = validated("走る", "はしる", (), 42, pos="verb")
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [],
                        "frequency": 87,
                        "unit": "word",
                        "pos": "動詞",
                        "sublemma": None,
                    },
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [],
                        "frequency": 42,
                        "unit": "word",
                        "pos": "verb",
                        "sublemma": None,
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--replace",
        "走る",
        "はしる",
        "--apply",
    ]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["conflict_count"] == 0
    assert report["add"] == 1
    assert report["replace"] == 0
    assert report["unchanged"] == 1
    assert report["add"] + report["replace"] + report["unchanged"] + report["conflict_count"] == 2
    assert DictionaryService(db).user_entries() == (unchanged, other)


def test_transfer_plan_keeps_unselected_alias_for_accent_conflict(tmp_path: Path, capsys) -> None:
    db = tmp_path / "data"
    service = DictionaryService(db)
    service._save_user_entries(
        None,
        (
            validated("走る", "はしる", (), 87, pos="動詞"),
            validated("走る", "はしる", (1,), 42, pos="verb"),
        ),
    )
    path = tmp_path / "incoming.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "semantics": "current",
                "entries": [
                    {
                        "term": "走る",
                        "reading": "はしる",
                        "positions": [1],
                        "frequency": 88,
                        "unit": "word",
                        "pos": "動詞",
                        "sublemma": None,
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    before = DictionaryService(db).user_entries()
    args = [
        "dictionary",
        "user",
        "import",
        "--input",
        str(path),
        "--data-dir",
        str(db),
        "--json",
        "--replace",
        "走る",
        "はしる",
    ]
    assert main(args) == 5
    assert json.loads(capsys.readouterr().out) == {"version": 1, "error": "invalid_input"}
    assert DictionaryService(db).user_entries() == before


def test_batch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "data"
    DictionaryService(db).save_user_entries([UserEntry("雨", "あめ", (1,))])
    common = ["--data-dir", str(db), "--json"]
    queries = ["あめ{雨}", "あめ,う{雨}", "{雨}", "あめ{雨}", "いぬ{犬}", "?"]
    rows = []
    for value in queries:
        code = main(["pitch", "analyze", value, *common])
        rows.append((code, json.loads(capsys.readouterr().out)))
    source = tmp_path / "in"
    out = tmp_path / "out"
    trace = tmp_path / "trace"
    source.write_text(
        "".join(json.dumps(dict(id=str(i), query=q)) + "\n" for i, q in enumerate(queries)), "utf-8"
    )
    cmd = ["pitch", "analyze-batch", "--input", str(source), "--output", str(out), *common]
    assert (
        main(
            [
                *cmd,
                "--trace-output",
                str(trace),
                "--trace-request",
                "0",
                "--profile",
                str(tmp_path / "profile"),
            ]
        )
        == 5
    )
    assert json.loads(capsys.readouterr().out)["complete"]
    assert not tracemalloc.is_tracing()
    assert current.get() is None
    assert [
        (r["code"], r["result"]) for r in map(json.loads, out.read_bytes().splitlines())
    ] == rows
    events = list(map(json.loads, trace.read_bytes().splitlines()))
    assert events[-1]["complete"]
    plans = [event for event in events[:-1] if event["name"] == "plan"]
    assert plans
    assert all(plan["fields"]["plan"] for plan in plans)
    assert events[-1]["counts"]["sql.plan"] == len(plans)
    assert events[0]["name"] == events[-2]["name"] == "row"
    assert events[0]["span_id"] == events[-2]["span_id"]
    assert all(plan["span_id"] == events[0]["span_id"] for plan in plans)
    assert [event["sequence"] for event in events[:-1]] == list(range(1, len(events)))
    assert all(e["request_id"] == "0" for e in events[:-1])
    assert "雨" not in json.dumps(events, ensure_ascii=False)
    assert main(cmd) == 4
    before = out.read_bytes()
    assert main(["pitch", "analyze", "あめ{雨}", *common, "--trace-output", str(out)]) == 4
    assert out.read_bytes() == before
    assert current.get() is None


@pytest.mark.parametrize("data", ["", "null", "{", "{}"])
def test_bad_row(tmp_path: Path, data: str) -> None:
    source = tmp_path / "in"
    source.write_text(data, "utf-8")
    assert (
        main(["pitch", "analyze-batch", "--input", str(source), "--output", str(tmp_path / "out")])
        == 5
    )


@pytest.mark.parametrize("encoding", ["utf-16", "utf-32"])
def test_batch_accepts_only_utf8(tmp_path: Path, encoding: str) -> None:
    source = tmp_path / "in"
    source.write_bytes(json.dumps(dict(id="a", query="あめ{雨}")).encode(encoding))
    assert (
        main(["pitch", "analyze-batch", "--input", str(source), "--output", str(tmp_path / "out")])
        == 5
    )


def test_bounds(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "bounded.jsonl"
    assert (
        main(["pitch", "analyze", "?", "--json", "--trace-limit", "1", "--trace-output", str(path)])
        == 5
    )
    assert json.loads(capsys.readouterr().out)["status"] == "invalid_input"
    event, summary = map(json.loads, path.read_bytes().splitlines())
    assert not summary["complete"]
    assert summary["dropped"] > 0
    assert event["trace_id"] == summary["trace_id"]
    assert current.get() is None


def test_card_trace(tmp_path: Path) -> None:
    from anki_toolkit.anki.card_pitch import CardPitch, pending_field
    from anki_toolkit.core.config import default_config
    from anki_toolkit.core.diagnostics import Trace

    db = tmp_path / "data"
    service = DictionaryService(db)
    first = service.save_user_entry("雨", "あめ", (1,))
    view = CardPitch()
    marked = pending_field("あめ{雨}", "あめ{雨}")
    trace = Trace()
    token = current.set(trace)
    try:
        html = view.show(marked, default_config(), db)
        assert html == view.show(marked, default_config(), db)
        service.save_user_entry("雨", "あめ", (0,), previous=first)
        assert html != view.show(marked, default_config(), db)
    finally:
        current.reset(token)
    events = list(map(json.loads, trace.data.splitlines()))
    assert [e["outcome"] for e in events if e["name"] == "lookup"] == ["miss", "hit", "miss"]
    assert trace.counts["dictionary.exact"] == 2


@pytest.fixture
def doctor_resources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from anki_toolkit.anki.card_pitch import ASSET_NAMES
    from anki_toolkit.cli import engineering

    root = tmp_path / "resources"
    for folder, names in (
        ("configuration", ("configuration.js", "configuration.css", "index.html")),
        ("card-pitch", ASSET_NAMES),
    ):
        (root / folder).mkdir(parents=True)
        for name in names:
            (root / folder / name).write_bytes(b"resource")
    monkeypatch.setattr(engineering, "resources_dir", lambda: root)


@pytest.mark.usefixtures("doctor_resources")
def test_doctor_and_private_trace(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "data"
    DictionaryService(db).save_user_entry("雨", "あめ", (1,))
    config = tmp_path / "settings.json"
    config.write_text('{"display":{"outline_width":3}}', "utf-8")
    common = ["--data-dir", str(db), "--config", str(config), "--json"]
    code = main(["doctor", *common])
    report = json.loads(capsys.readouterr().out)
    assert code == 0
    assert report["ready"] is True
    assert report["origins"]["display.outline_width"] == "file"
    assert report["origins"]["dictionaries.data_dir"] == "override"
    assert report["sources"][0]["state"] == "installed"
    assert str(tmp_path) not in json.dumps(report, ensure_ascii=False)
    trace = tmp_path / "trace"
    assert (
        main(["pitch", "analyze", "{雨}", *common, "--detailed", "--trace-output", str(trace)]) == 0
    )
    events = list(map(json.loads, trace.read_bytes().splitlines()))
    assert any(e.get("name") == "readings" for e in events)
    candidates = next(e["fields"]["values"] for e in events if e.get("name") == "candidates")
    assert candidates[0]["reading"] == "あめ"
    assert candidates[0]["facts"][0]["origin"] == "user"
    variant = next(e["fields"]["contour"] for e in events if e.get("name") == "variant")
    assert variant["tones"] == ["H", "L"]
    assert events[-1]["complete"]
    assert current.get() is None


def test_path_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.chdir(folder)
    args = ["config", "reset", "display.corner_radius", "--config"]
    assert main([*args, "../outside.json"]) == 2
    assert not (tmp_path / "outside.json").exists()
    assert main([*args, "settings.json"]) == 0
    assert (folder / "settings.json").is_file()


def test_path_redirect_after_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from argparse import ArgumentTypeError

    from anki_toolkit.cli.engineering import change
    from anki_toolkit.cli.main import build_parser
    from anki_toolkit.core.config import default_config

    path = tmp_path / "settings.json"
    args = build_parser().parse_args(
        ["config", "reset", "display.corner_radius", "--config", str(path)]
    )
    original = Path.resolve

    def redirect(file: Path, *args, **kwargs) -> Path:
        return tmp_path / "other.json" if file == path else original(file, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", redirect)
    config = default_config()
    with pytest.raises(ArgumentTypeError):
        change(args, config)
    assert not path.exists()
    assert not (tmp_path / "other.json").exists()


@pytest.mark.usefixtures("doctor_resources")
@pytest.mark.parametrize("lexical", [True, False])
def test_doctor_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lexical: bool,
) -> None:
    from anki_toolkit.cli import engineering
    from anki_toolkit.dictionaries.storage import INDEX_NAME
    from tests.dictionary_fixtures import archive, index, jmdict_file, pitch

    db = tmp_path / "db"
    service = DictionaryService(db)
    if lexical:
        service.import_archive(jmdict_file(tmp_path / "dict.gz"))
    else:
        for i in ("one", "two"):
            service.import_archive(archive(tmp_path / f"{i}.zip", index(i, title=i), [pitch()]))
    args = ["doctor", "--data-dir", str(db), "--json"]
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    sources = result["sources"]
    assert result["ready"]
    assert len({s["id"] for s in sources}) == (1 if lexical else 2)
    assert all(("readings" if lexical else "pitch") in s["capabilities"] for s in sources)
    assert all(s["revision"] for s in sources)
    with monkeypatch.context() as patch:
        patch.setattr(engineering, "resources_dir", lambda: tmp_path / "absent")
        assert main(args) == 4
        report = json.loads(capsys.readouterr().out)
        assert not report["ready"]
        assert report["missing_resources"]
    (db / INDEX_NAME).write_bytes(b"broken")
    assert main(args) == 4
    report = json.loads(capsys.readouterr().out)
    assert not report["ready"]
    assert report["reason"]


def test_parallel_trace(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from anki_toolkit.core.diagnostics import Trace, operation

    trace = Trace(limit=100)

    def worker(number: int) -> None:
        token = current.set(trace)
        try:
            with operation("bridge", "worker", str(number)):
                for _ in range(20):
                    trace.event("sql", "plan")
        finally:
            current.reset(token)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(16)))
    path = tmp_path / "events"
    trace.save(path)
    *events, summary = map(json.loads, path.read_bytes().splitlines())
    assert [row["sequence"] for row in events] == list(range(1, 101))
    assert len({(row["request_id"], row["span_id"]) for row in events}) == len(
        {row["request_id"] for row in events}
    )
    assert summary["counts"] == {"bridge.worker": 32, "sql.plan": 320}
    assert summary["dropped"] == 252
    assert not summary["complete"]


def test_unexpected_error_is_not_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from anki_toolkit.cli import pitch

    def defect(*args):
        raise ValueError("дефект")

    monkeypatch.setattr(pitch, "run", defect)
    source = tmp_path / "in"
    source.write_text(json.dumps(dict(id="a", query="?")), "utf-8")
    for args in (
        ["analyze", "?"],
        ["analyze-batch", "--input", str(source), "--output", str(tmp_path / "out")],
    ):
        with pytest.raises(ValueError, match="дефект"):
            main(["pitch", *args, "--json"])
        assert not capsys.readouterr().out


def test_user_entry_validation_does_not_build_contours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from anki_toolkit.dictionaries.user import validated
    from anki_toolkit.modules.pitch_accent import tones

    calls = []
    original = tones.interpret

    def counted(*args):
        calls.append(args)
        return original(*args)

    monkeypatch.setattr(tones, "interpret", counted)
    entry = validated("字", "あ" * 32, tuple(range(32)))
    assert entry.positions == tuple(range(32))
    assert not calls


def test_trace_failure_keeps_primary_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from anki_toolkit.cli import pitch
    from anki_toolkit.core.diagnostics import Trace

    def defect(*args):
        raise ValueError("дефект")

    def broken_save(*args, **kwargs):
        raise OSError("диск")

    monkeypatch.setattr(pitch, "run", defect)
    monkeypatch.setattr(Trace, "save", broken_save)
    with pytest.raises(ValueError, match="дефект") as info:
        main(["pitch", "analyze", "?", "--json", "--trace-output", str(tmp_path / "events")])
    assert any("диск" in note for note in getattr(info.value, "__notes__", ()))


def test_observation_limits_and_pending(tmp_path: Path) -> None:
    from anki_toolkit.core.diagnostics import Trace
    from tests.e2e.visual_inspection import Messages, check_geometry

    logs = Messages()
    for _ in range(129):
        logs.append("ok")
    assert len(logs.lines) == 128
    assert logs.truncated
    logs = Messages()
    logs.append("x" * 1025)
    assert logs.truncated
    assert len(logs.lines[0]) == 1024
    with pytest.raises(ValueError, match="Усечён"):
        check_geometry({"truncated": True})
    trace = Trace()
    for window in ("first", "second"):
        trace.event("bridge", "start", window=window, rid=1)
    trace.event("bridge", "finish", window="first", rid=1)
    path = tmp_path / "trace"
    trace.save(path)
    *rows, summary = map(json.loads, path.read_bytes().splitlines())
    assert rows[0]["request_id"] != rows[1]["request_id"]
    assert summary["pending"] == 1
    assert not summary["complete"]
    assert summary["dropped"] == 0


def test_private_outputs(tmp_path: Path) -> None:
    import os

    from tests.e2e.visual import _new_directory

    if os.name != "posix":
        pytest.skip("Проверка прав POSIX.")
    path = tmp_path / "trace"
    profile = tmp_path / "profile"
    assert (
        main(["pitch", "analyze", "?", "--trace-output", str(path), "--profile", str(profile)]) == 5
    )
    folder = tmp_path / "capture"
    _new_directory(folder)
    for artifact in (folder, path, profile):
        assert artifact.stat().st_mode & 0o077 == 0
    before = path.stat().st_mode
    assert main(["pitch", "analyze", "?", "--trace-output", str(path)]) == 4
    assert path.stat().st_mode == before


def test_visual_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.e2e.visual import main as visual

    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    for args in (
        ["render", "?", "--output", "../outside"],
        ["render-batch", "--input", "../input", "--output", "child"],
    ):
        with pytest.raises(SystemExit) as failure:
            visual(args)
        assert failure.value.code == 1
    assert not (tmp_path / "outside").exists()
    assert not (work / "child").exists()


@pytest.mark.parametrize("value", [float("nan"), "x" * 2048], ids=["invalid", "oversize"])
def test_trace_keeps_valid_prefix_and_counts_lost_finish(tmp_path: Path, value: object) -> None:
    from anki_toolkit.core.diagnostics import Trace

    trace = Trace(size=1024)
    trace.event("bridge", "start", window="main", rid=7)
    trace.event("pitch", "result", value=value)
    trace.event("bridge", "finish", window="main", rid=7)
    path = tmp_path / "trace.jsonl"
    trace.save(path)
    first, summary = map(json.loads, path.read_bytes().splitlines())
    assert first["request_id"] == "main/7"
    assert first["name"] == "start"
    assert summary["counts"] == {"bridge.start": 1, "pitch.result": 1, "bridge.finish": 1}
    assert summary["dropped"] == 2
    assert summary["pending"] == 0
    assert not summary["complete"]
