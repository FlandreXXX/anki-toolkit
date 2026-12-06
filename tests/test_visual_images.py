"""Проверки сравнения кадров без браузера."""

import json
from argparse import Namespace
from hashlib import sha256
from pathlib import Path
from typing import cast

import pytest

pytest.importorskip("PIL")

from PIL import Image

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
        ({"dpi": None}, False, None),
        ({"sha256": "неверный хеш кадра"}, False, None),
    ],
)
def test_compare_verifies_conditions_of_selected_images(
    tmp_path: Path, changes: dict, comparable: bool, rejection: str | None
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
            "request_sha256": "same query",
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
                    "font_sha256": "system",
                    "query_sha256": "same query",
                    "input_sha256": {"package": "same deck"},
                    "git_head": f"build-{index}",
                    "wheel_sha256": f"wheel-{index}",
                    "frames": [{"file": "other.png", "scenario": "words"}, record],
                }
            ),
            encoding="utf-8",
        )
    args = Namespace(before=files[0], after=files[1], output=tmp_path / "result")
    if rejection:
        with pytest.raises(ValueError, match=rejection):
            _compare(args)
    else:
        _compare(args)
        assert (
            json.loads((args.output / "comparison.json").read_text(encoding="utf-8"))[
                "compared_capture_metadata"
            ]
            is comparable
        )


def test_unregistered_appearance_case_does_not_render_default() -> None:
    with pytest.raises(ValueError, match="Неизвестный сценарий"):
        perform(cast(Surface, object()), "appearance-unknown", "light", "")
