"""Сквозные контракты инженерных команд на изолированном хранилище."""

import json
import tracemalloc
from pathlib import Path

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.core.diagnostics import current
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.dictionaries.user import UserEntry


def test_settings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "settings.json"
    args = ["--config", str(path), "--json"]
    assert main(["config", "set", "display.outline_width", "3.5", *args]) == 0
    before = path.read_bytes()
    assert main(["config", "set", "display.outline_width", "true", *args]) == 1
    assert path.read_bytes() == before
    assert main(["config", "reset", "display.corner_radius", *args]) == 0
    assert json.loads(path.read_bytes())["display"]["outline_width"] == 3.5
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
    assert events[-1]["counts"]["sql.plan"] == 1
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


def test_doctor_and_private_trace(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "data"
    DictionaryService(db).save_user_entry("雨", "あめ", (1,))
    config = tmp_path / "settings.json"
    config.write_text('{"display":{"outline_width":3}}', "utf-8")
    common = ["--data-dir", str(db), "--config", str(config), "--json"]
    code = main(["doctor", *common])
    report = json.loads(capsys.readouterr().out)
    assert code == (0 if report["ready"] else 4)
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
    assert any("雨" in str(e.get("fields")) for e in events)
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
