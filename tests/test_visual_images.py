"""Проверки сравнения кадров без браузера."""

import json
from argparse import Namespace
from hashlib import sha256
from pathlib import Path
from typing import cast
from zipfile import ZipFile

import pytest

pytest.importorskip("PIL")

from PIL import Image

from tests.e2e import visual
from tests.e2e.visual import _compare
from tests.e2e.visual_images import compare, contact_sheet, open_frame
from tests.e2e.visual_scenarios import Surface, perform


def test_reports_change_in_a_single_channel(tmp_path: Path) -> None:
    frame = Image.new("RGB", (3, 2))
    frame.putpixel((0, 0), (0, 255, 0))
    before = tmp_path / "source.png"
    frame.save(before)
    assert compare(before, before, tmp_path / "same")["changed_pixels"] == 0

    frame.putpixel((2, 1), (255, 0, 0))
    after = tmp_path / "target.png"
    frame.save(after)
    output = tmp_path / "comparison"
    metrics = compare(before, after, output)
    assert metrics["changed_pixels"] == 1
    assert metrics["bounds"] == (2, 1, 3, 2)
    assert open_frame(output / "diff.png").getpixel((2, 1)) == (255, 0, 0)
    contact_sheet([before, after], output / "contact-sheet.png")
    assert open_frame(output / "contact-sheet.png").width == 800


def test_rejects_empty_and_incompatible_frames(tmp_path: Path) -> None:
    empty = tmp_path / "empty.png"
    Image.new("RGB", (3, 2)).save(empty)
    with pytest.raises(ValueError, match="нет изображения"):
        open_frame(empty)
    frames = [tmp_path / "before.png", tmp_path / "after.png"]
    for index, path in enumerate(frames):
        frame = Image.new("RGB", (index + 2, 2))
        frame.putpixel((0, 0), (255, 255, 255))
        frame.save(path)
    with pytest.raises(ValueError, match="одного размера"):
        compare(frames[0], frames[1], tmp_path / "report")


@pytest.mark.parametrize(
    ("changes", "comparable", "rejection"),
    [
        ({}, True, None),
        ({"scenario": "words"}, False, "scenario"),
        ({"dpr": 1.5}, False, "dpr"),
        ({"requested": {"settings": {"Толщина": "4"}}}, False, "requested"),
        ({"effective_theme": "light", "result": {"paint": 4}}, True, None),
        ({"dpi": None}, False, None),
        ({"sha256": "неверный хеш кадра"}, False, None),
    ],
)
def test_compare_verifies_conditions_of_selected_images(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    changes: dict,
    comparable: bool,
    rejection: str | None,
) -> None:
    files = []
    for index in range(2):
        root = tmp_path / str(index)
        root.mkdir()
        frame = Image.new("RGB", (4, 3))
        frame.putpixel((index, 0), (0, 0, 255))
        path = root / "selected.png"
        frame.save(path)
        files.append(path)
        record = {
            "scenario": "appearance",
            "file": path.name,
            "dpr": 1.25,
            "viewport": [4, 3],
            "dpi": 120,
            "font": "Noto Sans CJK JP",
            "glyph_family": "Noto Sans CJK JP",
            "effective_theme": "dark",
            "sha256": sha256(path.read_bytes()).hexdigest(),
            "request_sha256": "a" * 64,
            "requested": {},
        }
        if index:
            record.update(changes)
        (root / "capture.json").write_text(
            json.dumps(
                {
                    "mode": "native",
                    "theme": "inherit",
                    "host_theme": "dark",
                    "os": "Linux",
                    "anki": "1",
                    "qt": "2",
                    "webengine": "3",
                    "chromium": "4",
                    "complete": True,
                    "viewport": [4, 3],
                    "dpi": 120,
                    "font_sha256": "system",
                    "input_sha256": {"package": "b" * 64},
                    "input_origins": {"package": "real"},
                    "git_head": str(index) * 40,
                    "source": {"head": str(index) * 40, "tracked_diff_sha256": "f" * 64},
                    "wheel_sha256": str(index) * 64,
                    "bundle": dict.fromkeys(
                        ("configuration.css", "configuration.js"), str(index) * 64
                    ),
                    "frames": [{"file": "other.png", "scenario": "words"}, record],
                }
            ),
            encoding="utf-8",
        )
    args = Namespace(before=files[0], after=files[1], output=tmp_path / "result")
    if not changes:
        inspect = visual._frame_conditions

        def substitute(path: Path, image: bytes):
            conditions = inspect(path, image)
            if path == files[1]:
                Image.new("RGB", (4, 3), "orange").save(path)
            return conditions

        monkeypatch.setattr(visual, "_frame_conditions", substitute)
    if rejection:
        with pytest.raises(ValueError, match=rejection):
            _compare(args)
    else:
        _compare(args)
        report = json.loads((args.output / "comparison.json").read_text(encoding="utf-8"))
        assert report["compared_capture_metadata"] is comparable
        assert report["changed_pixels"] == 2
        assert report["before_build"]["git_head"] != report["after_build"]["git_head"]
        assert report["before_build"]["wheel_sha256"] != report["after_build"]["wheel_sha256"]


@pytest.mark.parametrize("kind", ["relative", "hardlink", "symlink", "report"])
def test_compare_preserves_input_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    output = tmp_path / "output"
    output.mkdir()
    before = tmp_path / "original.png"
    frame = Image.new("RGB", (4, 3))
    frame.putpixel((0, 0), (0, 0, 255))
    frame.save(before)
    original = before.read_bytes()
    if kind == "relative":
        frame.save(output / "after.png")
        monkeypatch.chdir(tmp_path)
        before = Path("output") / ".." / "output" / "after.png"
    elif kind == "hardlink":
        (output / "diff.png").hardlink_to(before)
    elif kind == "symlink":
        try:
            (output / "side-by-side.png").symlink_to(before)
        except OSError as error:
            pytest.skip(f"Символические ссылки недоступны: {error}")
    else:
        (output / "comparison.json").hardlink_to(before)
    with pytest.raises(ValueError, match="пересекается"):
        _compare(Namespace(before=before, after=before, output=output))
    assert before.read_bytes() == original
    assert len(list(output.iterdir())) == 1


@pytest.mark.parametrize("failure", [None, "wheel", "source", "frames"])
def test_capture_publishes_only_a_validated_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str | None
) -> None:
    browser = pytest.importorskip("tests.e2e.visual_browser")
    output = tmp_path / "capture"
    wheel = tmp_path / "toolkit.whl"
    with ZipFile(wheel, "w") as archive:
        for name in browser.ASSETS:
            archive.writestr(f"anki_toolkit/resources/configuration/{name}", name.encode())
    inputs = tmp_path / "inputs.json"
    inputs.write_text(json.dumps({"wheel": wheel.name}), "utf-8")
    states = iter([{"head": "a" * 40}, {"head": ("b" if failure == "source" else "a") * 40}])
    monkeypatch.setattr(visual, "_source_state", lambda: next(states))

    def frames(_path, scenarios, theme, _viewport, _dpi, _inputs, directory):
        frame = Image.new("RGB", (4, 3))
        frame.putpixel((0, 0), (0, 0, 255))
        path = directory / f"{scenarios[0]}-{theme}.png"
        frame.save(path)
        assets = {
            name: sha256((name + ("changed" if failure == "wheel" else "")).encode()).hexdigest()
            for name in browser.ASSETS
        }
        return {
            "bundle_sha256": assets,
            "scenarios": (
                [{"scenario": scenarios[0], "file": path.name, "sha256": visual._sha(path)}]
                if failure != "frames"
                else []
            ),
        }

    monkeypatch.setattr(browser, "capture", frames)
    args = Namespace(
        mode="chromium",
        scenarios=["appearance"],
        theme="dark",
        viewport=[430, 390],
        dpi=120,
        output=output,
        command="capture-batch",
        inputs=inputs,
        bundle=tmp_path,
        font=None,
        anki_dark=False,
    )
    expected = {"wheel": "не совпадает", "source": "неизменность", "frames": "не все запрошенные"}
    if failure:
        with pytest.raises(ValueError, match=expected[failure]):
            visual._capture(args)
        assert not (output / "capture.json").exists()
    else:
        visual._capture(args)
        assert visual._read(output / "capture.json")["complete"] is True
        assert (output / "result.json").is_file() and (output / "contact-sheet.png").is_file()


def test_unregistered_appearance_case_does_not_render_default() -> None:
    with pytest.raises(ValueError, match="Неизвестный сценарий"):
        perform(cast(Surface, object()), "appearance-unknown", "light", "")
