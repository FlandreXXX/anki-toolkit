"""Проверки сравнения кадров без браузера."""

from pathlib import Path

import pytest

pytest.importorskip("PIL")

from PIL import Image

from tests.e2e.visual_images import compare, contact_sheet, open_frame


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
