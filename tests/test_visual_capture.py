"""Захват и проверка материалов с собственным запуском Playwright."""

import json
import os
from hashlib import sha256
from pathlib import Path
from shutil import copytree

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import Page

from anki_toolkit.anki.card_pitch import CardPitch
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryService
from tests.e2e import visual_browser
from tests.e2e.visual_browser import (
    provide_bundle,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("ANKI_TOOLKIT_BROWSER_CHECK") != "1", reason="Отдельный прогон Chromium."
)


def test_capture_serves_the_bundle_bytes_it_hashed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for name in visual_browser.ASSETS:
        (bundle / name).write_bytes((resources_dir() / "configuration" / name).read_bytes())
    css = bundle / "configuration.css"
    expected = sha256(css.read_bytes()).hexdigest()

    def replace_before_serving(context, assets, send, language):
        css.write_bytes(b"body { display: none !important }")
        provide_bundle(context, assets, send, language)

    monkeypatch.setattr(visual_browser, "provide_bundle", replace_before_serving)
    report = visual_browser.capture(
        bundle, ["appearance"], "light", (430, 390), 120, {"empty": True}, tmp_path / "capture"
    )
    assert report["bundle_sha256"]["configuration.css"] == expected
    assert sha256(css.read_bytes()).hexdigest() != expected
    assert report["scenarios"][0]["japanese_glyphs"]


def test_render_respects_expansion_limit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from tests.e2e.visual import main

    data = tmp_path / "data"
    service = DictionaryService(data)
    for reading in "あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむ":
        service.save_user_entry("字", reading, ("H",))
    out = tmp_path / "render"
    main(["render", "{字}", "--inspect", "--data-dir", str(data), "--output", str(out)])
    capsys.readouterr()
    geometry = json.loads((out / "0" / "geometry.json").read_bytes())
    assert not geometry["contours"]
    assert geometry["text"].strip() == "{字}"


def test_render_text_keeps_reading_boundaries() -> None:
    from tests.e2e.visual_render import _same_text

    assert _same_text("きゃく", "きゃ\nく")
    assert _same_text("まゆげ ぬ", "まゆげ\nぬ")
    assert not _same_text("まゆげ ぬ", "まゆげぬ")
    assert not _same_text("a b", "ab")


def test_partial_analysis_requires_a_contour() -> None:
    from tests.e2e.visual_browser import _require_contour

    _require_contour("analysis-partial", {"contours": [{"data": {}}]})
    _require_contour("analysis-missing", {"contours": []})
    _require_contour("appearance-disabled", {"contours": []})
    for scenario in ("analysis", "analysis-partial"):
        with pytest.raises(ValueError, match="контур"):
            _require_contour(scenario, {"contours": []})


def test_frame_materials_complete_only_after_saving(tmp_path: Path) -> None:
    from tests.e2e.visual_browser import _save_materials
    from tests.e2e.visual_inspection import Messages

    class Tracing:
        @staticmethod
        def stop(**kwargs):
            raise OSError("диск")

    class Context:
        tracing = Tracing()

    context = Context()
    console, failures = Messages(), Messages()
    with pytest.raises(OSError, match="диск"):
        _save_materials(
            tmp_path,
            "analysis",
            context,
            console,
            failures,
            {"contours": []},
            passed=True,
            complete=True,
        )
    record = json.loads((tmp_path / "analysis-assertions.json").read_bytes())
    assert record["passed"] is True
    assert record["complete"] is False

    def broken() -> None:
        try:
            raise ValueError("дефект")
        finally:
            _save_materials(
                tmp_path,
                "analysis",
                context,
                console,
                failures,
                {"contours": []},
                passed=False,
                complete=False,
            )

    with pytest.raises(ValueError, match="дефект") as info:
        broken()
    assert any("диск" in note for note in info.value.__notes__)
    assert json.loads((tmp_path / "analysis-assertions.json").read_bytes())["complete"] is False


def test_inspect_render(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from tests.e2e.visual import main

    data = tmp_path / "data"
    DictionaryService(data).save_user_entry("客", "きゃく", ("HL",))
    css = tmp_path / "example.css"
    css.write_text("body{font-size:30px;--atk-pitch-stroke-width:3px}", "utf-8")
    out = tmp_path / "render"
    args = [
        "render",
        "きゃく{客}",
        "--inspect",
        "--data-dir",
        str(data),
        "--css",
        str(css),
        "--output",
    ]
    main([*args, str(out)])
    assert json.loads(capsys.readouterr().out)["frames"] == 1
    frame = out / "0"
    geometry = json.loads((frame / "geometry.json").read_bytes())
    assert any(e["name"] == "measurement" for e in geometry["events"])
    contour = geometry["contours"][0]
    assert contour["data"]["morae"] == ["きゃ", "く"]
    assert float(contour["stroke"]) == 3
    assert {e["name"] for e in geometry["events"] if e.get("instance") == contour["instance"]} >= {
        "css",
        "mount",
        "measurement",
        "layout.miss",
        "glyph.miss",
    }
    main([*args, str(tmp_path / "same"), "--verify", str(out / "summary.json")])
    assert (
        json.loads((tmp_path / "same" / "summary.json").read_bytes())["verification"] == "matched"
    )
    assert (frame / "clean.png").read_bytes() != (frame / "overlay.png").read_bytes()
    assert (frame / "playwright.zip").is_file()

    def tampered(index: int, kind: str, changes: dict) -> Path:
        copy = tmp_path / f"tampered{index}"
        copytree(out, copy)
        target = copy / "0" / f"{kind}.json"
        record = json.loads(target.read_bytes())
        record.update(changes)
        target.write_text(json.dumps(record), "utf8")
        digest = sha256(target.read_bytes()).hexdigest()
        summary = json.loads((copy / "summary.json").read_bytes())
        summary["evidence"][f"0/{kind}.json"] = digest
        summary["frames"]["0"]["files"][f"{kind}.json"] = digest
        (copy / "summary.json").write_text(json.dumps(summary), "utf8")
        return copy

    for index, (kind, changes) in enumerate(
        (
            ("console", {"errors": ["boom"]}),
            ("console", {"truncated": True}),
            ("geometry", {"truncated": True}),
        )
    ):
        copy = tampered(index, kind, changes)
        with pytest.raises(SystemExit):
            main([*args, str(tmp_path / f"refused{index}"), "--verify", str(copy / "summary.json")])
    contradiction = tmp_path / "contradiction"
    copytree(out, contradiction)
    summary = json.loads((contradiction / "summary.json").read_bytes())
    summary["frames"]["0"]["passed"] = False
    (contradiction / "summary.json").write_text(json.dumps(summary), "utf8")
    with pytest.raises(SystemExit):
        main(
            [
                *args,
                str(tmp_path / "refused-frame"),
                "--verify",
                str(contradiction / "summary.json"),
            ]
        )
    css.write_text("body{font-size:18px}", "utf-8")
    with pytest.raises(SystemExit):
        main([*args, str(tmp_path / "repeat"), "--verify", str(out / "summary.json")])
    assert not (tmp_path / "repeat").exists()


@pytest.mark.parametrize("damage", ["field", "svg"])
def test_missing_contour(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str) -> None:
    from tests.e2e.visual import main

    data = tmp_path / "data"
    DictionaryService(data).save_user_entry("客", "きゃく", ("HL",))
    if damage == "field":
        monkeypatch.setattr(CardPitch, "show", lambda *args: "")
    else:
        original = Page.screenshot

        def damaged(page, *args, **kwargs):
            page.evaluate("document.querySelector('.atk-contour-line')?.remove()")
            return original(page, *args, **kwargs)

        monkeypatch.setattr(Page, "screenshot", damaged)
    target = tmp_path / "frame"
    with pytest.raises(SystemExit):
        main(
            ["render", "きゃく{客}", "--inspect", "--data-dir", str(data), "--output", str(target)]
        )
    assert not json.loads((target / "summary.json").read_bytes())["complete"]
    assert (target / "0" / "clean.png").is_file()


@pytest.mark.parametrize("case", ["disabled", "missing", "invalid", "partial"])
def test_missing_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    from anki_toolkit.anki import card_pitch
    from anki_toolkit.dictionaries.user import UserEntry
    from tests.e2e import visual_render
    from tests.e2e.visual import main

    data = tmp_path / "data"
    DictionaryService(data).save_user_entries(
        [UserEntry("眉毛", "まゆげ", (1,)), UserEntry("客", "きゃく", ("HL",))]
    )
    query = {
        "disabled": "きゃく{客}",
        "missing": "いぬ{犬}",
        "invalid": "?",
        "partial": "まゆげ,ぬ{眉毛}",
    }[case]
    extra: list[str] = []
    if case == "partial":
        readings = card_pitch._readings_html

        def damaged(rows, display):
            kept = tuple(row for row in rows if row.tones)
            return readings(kept or rows, display)

        monkeypatch.setattr(card_pitch, "_readings_html", damaged)
    elif case == "invalid":
        monkeypatch.setattr(visual_render, "pending_field", lambda *_args: "")
    else:
        monkeypatch.setattr(CardPitch, "show", lambda *_args: "")
        if case == "disabled":
            config = tmp_path / "disabled.json"
            config.write_text('{"pitch_accent":{"enabled":false}}', "utf8")
            extra = ["--config", str(config)]
    target = tmp_path / "frame"
    with pytest.raises(SystemExit):
        main(
            [
                "render",
                query,
                "--inspect",
                "--data-dir",
                str(data),
                *extra,
                "--output",
                str(target),
            ]
        )
    assert not json.loads((target / "summary.json").read_bytes())["complete"]
    assert (target / "0" / "clean.png").is_file()


def test_render_selection(tmp_path: Path) -> None:
    from anki_toolkit.dictionaries.user import UserEntry
    from tests.e2e.visual import main

    data = tmp_path / "data"
    DictionaryService(data).save_user_entries(
        [UserEntry("雨", "あめ", (1,)), UserEntry("雨", "う", (0,))]
    )
    values = ["あめ,う{雨}", "あめ{雨}", "?", "いぬ{犬}", "あめ,あま{雨}"]
    source = tmp_path / "rows"
    source.write_text(
        "".join(
            json.dumps(dict(id=key, query=q)) + "\n" for key, q in zip("abcde", values, strict=True)
        ),
        "utf8",
    )
    target = tmp_path / "batch"
    css = tmp_path / "multi.css"
    css.write_text(
        ".anki-toolkit-pitch:first-child{--atk-pitch-stroke-width:2px}"
        ".anki-toolkit-pitch:last-child{--atk-pitch-stroke-width:4px}",
        "utf8",
    )
    args = ["--data-dir", str(data), "--inspect", "--css", str(css)]
    main(
        [
            "render-batch",
            "--input",
            str(source),
            *args,
            "--output",
            str(target),
            "--select",
            "e",
            "--select",
            "c",
            "--select",
            "a",
            "--select",
            "d",
        ]
    )
    result = json.loads((target / "summary.json").read_bytes())
    geometry = json.loads((target / "0" / "geometry.json").read_bytes())
    assert [float(c["stroke"]) for c in geometry["contours"]] == [2, 4]
    styles = {
        event["instance"]: event["data"]["width"]
        for event in geometry["events"]
        if event["name"] == "css"
    }
    assert styles == {c["instance"]: float(c["stroke"]) for c in geometry["contours"]}
    assert [(k, v["id"], v["instances"], v["status"]) for k, v in result["frames"].items()] == [
        ("0", "a", 2, "found"),
        ("2", "c", 0, "invalid_input"),
        ("3", "d", 0, "not_found"),
        ("4", "e", 1, "partial"),
    ]
    assert [
        json.loads(row)["id"] for row in (target / "analysis.jsonl").read_bytes().splitlines()
    ] == list("abcde")
    config = tmp_path / "disabled.json"
    config.write_text('{"pitch_accent":{"enabled":false}}', "utf8")
    main(
        [
            "render",
            values[1],
            *args,
            "--output",
            str(tmp_path / "disabled"),
            "--config",
            str(config),
        ]
    )
    frame = json.loads((tmp_path / "disabled" / "summary.json").read_bytes())["frames"]["0"]
    assert frame["status"] == "found"
    assert frame["instances"] == 0


def test_capture_reference(tmp_path: Path) -> None:
    from tests.e2e.visual import main

    args = [
        "capture",
        "--mode",
        "chromium",
        "--scenarios",
        "analysis",
        "--theme",
        "light",
        "--viewport",
        "900",
        "600",
        "--dpi",
        "96",
        "--inspect",
        "--output",
    ]
    root = tmp_path / "first"
    main([*args, str(root)])
    manifest = root / "capture.json"
    record = json.loads(manifest.read_bytes())
    for name, change in (
        ("bad", {}),
        ("incomplete", dict(record, complete=False)),
        ("other", dict(record, chromium="0")),
    ):
        path = root / (name + ".json")
        path.write_text(json.dumps(change), "utf8")
        with pytest.raises(SystemExit):
            main([*args, str(tmp_path / name), "--verify", str(path)])
    contradiction = json.loads(manifest.read_bytes())
    contradiction.get("frames", contradiction.get("scenarios"))[0]["passed"] = False
    path = root / "contradiction.json"
    path.write_text(json.dumps(contradiction), "utf8")
    with pytest.raises(SystemExit):
        main([*args, str(tmp_path / "contradiction"), "--verify", str(path)])
    copy = tmp_path / "copy"
    copytree(root, copy)
    assertions = copy / "analysis-assertions.json"
    incomplete = json.loads(assertions.read_bytes())
    incomplete["complete"] = False
    assertions.write_text(json.dumps(incomplete), "utf8")
    damaged = json.loads((copy / "capture.json").read_bytes())
    damaged["evidence"]["analysis-assertions.json"] = sha256(assertions.read_bytes()).hexdigest()
    (copy / "capture.json").write_text(json.dumps(damaged), "utf8")
    with pytest.raises(SystemExit):
        main(
            [
                *args,
                str(tmp_path / "observation"),
                "--verify",
                str(copy / "capture.json"),
            ]
        )
    (root / "analysis.html").unlink()
    with pytest.raises(SystemExit):
        main([*args, str(tmp_path / "missing"), "--verify", str(manifest)])
