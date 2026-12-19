"""Геометрия тонального контура: независимые ожидаемые последовательности.

Проверки опираются на заранее известные формы H/L и проверяемые инварианты, а не
на результат того же алгоритма, который проверяется. Каждая проверка описывает
наблюдаемое свойство: на каком уровне идёт участок, где стоит переход и как
отражается известное продолжение.
"""

from __future__ import annotations

import itertools
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from anki_toolkit.core.config import default_config

# Параметры по умолчанию совпадают с конфигурацией и не подбираются под пример.
STYLE = {
    "highColor": default_config().display.high_tone_color,
    "lowColor": default_config().display.low_tone_color,
    "width": 2.5,
    "radius": 6.0,
    "padding": 10.0,
    "fontScale": 1.0,
}
# Моры одинаковой ширины: так ожидаемые границы выражаются точно.
ADVANCE = 20.0
INK = {"top": 0.0, "bottom": 30.0}
SCRIPT = Path(__file__).parent / "contour_geometry.mjs"
NAN = {"$nan": True}


def box(left: float, right: float, margin: float = 1.0) -> dict:
    return {
        "left": left,
        "right": right,
        "ink": {"left": left + margin, "right": right - margin, **INK},
    }


def boxes(count: int) -> list[dict]:
    return [box(index * ADVANCE, (index + 1) * ADVANCE) for index in range(count)]


def run(payload: dict) -> Any:
    """Вычислить контур настоящим продуктовым модулем через node."""
    node = shutil.which("node")
    assert node, "Для проверки геометрии установите Node.js согласно docs/visual-testing.md."
    result = subprocess.run(
        [node, str(SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(result.stdout)


def geometry(tones: str, following: str | None = None, *, style: dict | None = None) -> Any:
    return run(
        {
            "boxes": boxes(len(tones)),
            "ink": INK,
            "input": {"morae": list(tones), "tones": list(tones), "following": following},
            "style": style or STYLE,
        }
    )


type Point = tuple[float, float]


def path_points(layout: dict) -> list[Point]:
    """Прямые участки и точки на траектории кривых, включая их концы."""
    points: list[Point] = []
    for command, args in re.findall(r"([MLQ])([^MLQ]+)", layout["path"]):
        coords = list(map(float, args.split()))
        end = (coords[-2], coords[-1])
        if command == "Q":
            start = points[-1]
            control = coords[:2]
            for step in range(1, 16):
                t = step / 16
                x, y = (
                    (1 - t) ** 2 * a + 2 * t * (1 - t) * b + t**2 * c
                    for a, b, c in zip(start, control, end, strict=True)
                )
                points.append((x, y))
        points.append(end)
    return points


def levels(layout: dict) -> list[tuple[float, float, float]]:
    """Горизонтальные участки пути как (x начала, x конца, y уровня)."""
    return [
        (start[0], end[0], start[1])
        for start, end in itertools.pairwise(path_points(layout))
        if start[1] == end[1]
    ]


@pytest.mark.parametrize(
    ("tones", "following", "expected"),
    [
        # Референсные формы: внутри слова высокий/низкий участок над/под морами.
        ("LHHH", None, [("L", 0, 1), ("H", 1, 4)]),
        ("HLL", "L", [("H", 0, 1), ("L", 1, 3)]),
        ("LHHLL", "L", [("L", 0, 1), ("H", 1, 3), ("L", 3, 5)]),
        # Одна мора и повторные переходы не ломают разбиение на участки.
        ("H", "L", [("H", 0, 1)]),
        ("LHLH", None, [("L", 0, 1), ("H", 1, 2), ("L", 2, 3), ("H", 3, 4)]),
    ],
)
def test_runs_follow_known_shapes(tones: str, following: str | None, expected: list) -> None:
    """Участки совпадают с независимо заданными формами H/L."""
    layout = geometry(tones, following)

    runs = layout["runs"]
    assert len(runs) == len(expected)
    for run, (tone, first, last) in zip(runs, expected, strict=True):
        assert run["tone"] == tone
        assert (run["first"], run["last"]) == (first, last - 1)
    horizontal = levels(layout)
    for index, tone in enumerate(tones):
        x = layout["inset"] + (index + 0.5) * ADVANCE
        y = layout["highY"] if tone == "H" else layout["lowY"]
        assert any(
            start < x < end and height == pytest.approx(y) for start, end, height in horizontal
        )


def test_high_level_is_above_low_level() -> None:
    """Высокий уровень лежит выше низкого независимо от параметров."""
    layout = geometry("HL")

    assert layout["highY"] < layout["lowY"]
    assert layout["gradient"]["from"] == layout["highY"]
    assert layout["gradient"]["to"] == layout["lowY"]


def test_line_sits_outside_the_glyph_ink() -> None:
    """Линия проходит над и под видимыми глифами, а не по их середине.

    Проверка опирается на абсолютные координаты полотна и известные границы
    чернил, поэтому она обнаруживает прежнюю рамку и прежнюю линию по центру
    текста, не сверяясь с вычисленными уровнями.
    """
    layout = geometry("HL")
    # Полотно выше чернил на `inkInset`: высокий уровень в координатах текста — это
    # `highY - inset`, низкий — `lowY - inset`. Сравнение идёт с известными
    # границами чернил, а не с вычисленными уровнями.
    high_in_text_space = layout["highY"] - layout["inkInset"]
    low_in_text_space = layout["lowY"] - layout["inkInset"]

    assert high_in_text_space < INK["top"], "высокий уровень должен быть над глифами"
    assert low_in_text_space > INK["bottom"], "низкий уровень должен быть под глифами"


def test_staggered_transition_stands_on_mora_boundary() -> None:
    """Вертикальный переход стоит на границе мор, а не в центре моры."""
    layout = geometry("HL", style={**STYLE, "radius": 0.0})
    inset = layout["inset"]

    horizontal = levels(layout)
    high = [item for item in horizontal if abs(item[2] - layout["highY"]) < 0.01]
    low = [item for item in horizontal if abs(item[2] - layout["lowY"]) < 0.01]

    assert high
    assert low
    # Высокий участок покрывает первую мору, низкий начинается ровно на границе.
    assert high[0][0] == pytest.approx(inset, abs=0.01)
    assert high[0][1] == pytest.approx(inset + ADVANCE, abs=0.01)
    assert low[0][0] == pytest.approx(inset + ADVANCE, abs=0.01)


def test_padding_moves_the_line_away_from_the_text() -> None:
    """Параметр отступа увеличивает зазор между текстом и линией."""
    tight = geometry("HL", style={**STYLE, "padding": 0.0})
    wide = geometry("HL", style={**STYLE, "padding": 20.0})

    assert wide["inset"] == tight["inset"]
    for layout, gap in ((tight, 0), (wide, 20)):
        top_stroke_edge = layout["highY"] - layout["inkInset"] + layout["stroke"] / 2
        assert top_stroke_edge == pytest.approx(INK["top"] - gap)


def test_zero_width_hides_the_line_but_keeps_geometry() -> None:
    """Нулевая толщина убирает линию, не уничтожая валидную геометрию."""
    layout = geometry("HL", style={**STYLE, "width": 0.0})

    assert layout["stroke"] == 0
    assert layout["path"]


def test_unknown_following_tone_draws_no_tail() -> None:
    """Неизвестное продолжение не дорисовывается вымышленным участком."""
    layout = geometry("LHH", None)

    assert layout["tail"] is False
    assert layout["tailWidth"] == 0


@pytest.mark.parametrize("following", ["H", "L"])
def test_known_following_tone_is_distinguishable(following: str) -> None:
    """Известное продолжение отличимо от неизвестного и не теряет смысл."""
    known = geometry("LHH", following)
    unknown = geometry("LHH", None)

    assert known["tail"] is True
    assert known["tailWidth"] > 0
    assert known["path"] != unknown["path"]


def test_no_contour_without_valid_tones() -> None:
    """Отсутствие тонов не даёт фиктивного контура."""
    layout = run(
        {
            "boxes": boxes(2),
            "ink": INK,
            "input": {"morae": ["ま", "ゆ"], "tones": [None, None], "following": None},
            "style": STYLE,
        }
    )

    assert layout is None


def test_compound_mora_keeps_one_boundary() -> None:
    """Составная мора остаётся одной границей, а не двумя позициями."""
    layout = run(
        {
            "boxes": [
                box(0, ADVANCE),
                box(ADVANCE, ADVANCE * 1.5),
            ],
            "ink": INK,
            "input": {"morae": ["きゃ", "く"], "tones": ["L", "H"], "following": "H"},
            "style": STYLE,
        }
    )

    assert [run["first"] for run in layout["runs"]] == [0, 1]
    assert any(
        start[0] == end[0] == pytest.approx(ADVANCE + layout["inset"]) and start[1] > end[1]
        for start, end in itertools.pairwise(path_points(layout))
    )


@pytest.mark.parametrize("tones", ["HL", "LH", "LHHLL", "LHLH"])
def test_radius_rounds_every_turn_including_tail(tones: str) -> None:
    following = "H" if tones[-1] == "L" else "L"
    sharp = geometry(tones, following, style={**STYLE, "radius": 0.0})
    rounded = geometry(tones, following)
    points = path_points(rounded)
    turns = [index for index in range(1, len(tones)) if tones[index] != tones[index - 1]]
    turns.append(len(tones))
    for index in turns:
        boundary = sharp["inset"] + index * ADVANCE
        for y in (sharp["highY"], sharp["lowY"]):
            assert (boundary, y) in path_points(sharp)
            assert all(abs(px - boundary) + abs(py - y) > 0.5 for px, py in points)
        assert any(
            px == qx == pytest.approx(boundary) and abs(py - qy) > 1
            for (px, py), (qx, qy) in itertools.pairwise(points)
        )
    for (px, py), (qx, qy) in itertools.pairwise(points):
        assert qx >= px
        assert (px, py) != (qx, qy)


def test_tight_alternating_morae_keep_nonzero_segments() -> None:
    layout = run(
        {
            "boxes": [box(2 * i, 2 * (i + 1), 0.25) for i in range(4)],
            "ink": INK,
            "input": {
                "morae": ["っ", "ディ", "ファ", "ー"],
                "tones": list("LHLH"),
                "following": "H",
            },
            "style": {**STYLE, "radius": 24, "padding": 0, "width": 8},
        }
    )
    for (px, py), (qx, qy) in itertools.pairwise(path_points(layout)):
        assert qx >= px
        assert (px, py) != (qx, qy)
    assert sum(1 for _ in levels(layout)) == 4


def test_fractional_stroke_and_radius_are_respected() -> None:
    style = {**STYLE, "width": 0.005, "radius": 0.001}
    rounded = geometry("HL", style=style)
    sharp = geometry("HL", style={**style, "radius": 0.0})
    assert rounded["stroke"] == style["width"]
    corner = (sharp["inset"] + ADVANCE, sharp["highY"])
    assert corner in path_points(sharp)
    assert corner not in path_points(rounded)


def test_small_padding_leaves_larger_corner_only_when_glyphs_allow_it() -> None:
    def contour(margin: float, radius: float) -> dict:
        return run(
            {
                "boxes": [box(0, 72, margin), box(72, 144, margin)],
                "ink": INK,
                "input": {"morae": ["きゃ", "く"], "tones": ["H", "L"], "following": None},
                "style": {**STYLE, "width": 2, "padding": 0.25, "radius": radius},
            }
        )

    limited = contour(2, 24)
    wide = contour(10, 24)
    assert wide["path"] != contour(10, 6)["path"]
    assert limited["path"] == contour(2, 6)["path"]
    assert wide["highY"] == limited["highY"]
    assert wide["lowY"] == limited["lowY"]
    for margin, layout in ((2, limited), (10, wide)):
        upper_edge = layout["inkInset"] + INK["top"]
        lower_edge = layout["inkInset"] + INK["bottom"]
        stroke = layout["stroke"] / 2
        x_ranges = [(1 + margin, 73 - margin), (73 + margin, 145 - margin)]
        for x, y in path_points(layout):
            assert not (
                upper_edge - stroke < y < lower_edge + stroke
                and any(left - stroke < x < right + stroke for left, right in x_ranges)
            )


@pytest.mark.parametrize(
    ("count", "path"),
    [
        (1, ("ink", "bottom")),
        (1, ("boxes", 0, "right")),
        (2, ("boxes", 1, "right")),
        (2, ("boxes", 1, "left")),
        (2, ("boxes", 1, "ink", "right")),
        (2, ("boxes", 1, "ink", "bottom")),
    ],
)
def test_nan_extent_rejects_contour(count: int, path: tuple[str | int, ...]) -> None:
    bounds = boxes(count)
    ink = dict(INK)
    payload = {
        "boxes": bounds,
        "ink": ink,
        "input": {"morae": ["ま", "ゆ"][:count], "tones": list("HL"[:count]), "following": None},
        "style": STYLE,
    }
    target: Any = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = NAN
    assert run(payload) is None
