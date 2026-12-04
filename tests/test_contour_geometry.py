"""Геометрия тонального контура: независимые ожидаемые последовательности.

Проверки опираются на заранее известные формы H/L и проверяемые инварианты, а не
на результат того же алгоритма, который проверяется. Каждая проверка описывает
наблюдаемое свойство: на каком уровне идёт участок, где стоит переход и как
отражается известное продолжение.
"""

from __future__ import annotations

import itertools
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

# Параметры по умолчанию совпадают с конфигурацией и не подбираются под пример.
STYLE = {
    "highColor": "#f06292",
    "lowColor": "#42a5f5",
    "width": 2.5,
    "radius": 6.0,
    "padding": 10.0,
    "fontScale": 1.0,
}
# Моры одинаковой ширины: так ожидаемые границы выражаются точно.
ADVANCE = 20.0
INK = {"top": 0.0, "bottom": 30.0}
SCRIPT = Path(__file__).parent / "contour_geometry.mjs"


def boxes(count: int) -> list[dict[str, float]]:
    return [{"left": index * ADVANCE, "right": (index + 1) * ADVANCE} for index in range(count)]


def run(payload: dict) -> Any:
    """Вычислить контур настоящим продуктовым модулем через node."""
    result = subprocess.run(
        ["node", str(SCRIPT)],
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


def levels(layout: dict) -> list[tuple[float, float, float]]:
    """Горизонтальные участки пути как (x начала, x конца, y уровня)."""
    numbers: list[float] = []
    for token in layout["path"].replace("M", " ").replace("L", " ").replace("Q", " ").split():
        try:
            numbers.append(float(token))
        except ValueError:
            continue
    points = list(zip(numbers[0::2], numbers[1::2], strict=False))
    return [
        (start[0], end[0], start[1])
        for start, end in itertools.pairwise(points)
        if abs(start[1] - end[1]) < 0.01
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
    # Полотно выше чернил на `inset`: высокий уровень в координатах текста — это
    # `highY - inset`, низкий — `lowY - inset`. Сравнение идёт с известными
    # границами чернил, а не с вычисленными уровнями.
    high_in_text_space = layout["highY"] - layout["inset"]
    low_in_text_space = layout["lowY"] - layout["inset"]

    assert high_in_text_space < INK["top"], "высокий уровень должен быть над глифами"
    assert low_in_text_space > INK["bottom"], "низкий уровень должен быть под глифами"


def test_staggered_transition_stands_on_mora_boundary() -> None:
    """Вертикальный переход стоит на границе мор, а не в центре моры."""
    layout = geometry("HL")
    inset = layout["inset"]

    horizontal = levels(layout)
    high = [item for item in horizontal if abs(item[2] - layout["highY"]) < 0.01]
    low = [item for item in horizontal if abs(item[2] - layout["lowY"]) < 0.01]

    assert high and low
    # Высокий участок покрывает первую мору, низкий начинается ровно на границе.
    assert high[0][0] == pytest.approx(inset, abs=0.01)
    assert high[0][1] == pytest.approx(inset + ADVANCE, abs=0.01)
    assert low[0][0] == pytest.approx(inset + ADVANCE, abs=0.01)


def test_padding_moves_the_line_away_from_the_text() -> None:
    """Параметр отступа увеличивает зазор между текстом и линией."""
    tight = geometry("HL", style={**STYLE, "padding": 0.0})
    wide = geometry("HL", style={**STYLE, "padding": 20.0})

    assert wide["inset"] > tight["inset"]
    # Полотно растёт вместе с отступом: линия не приближается к тексту.
    assert wide["height"] > tight["height"]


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
                {"left": 0, "right": ADVANCE},
                {"left": ADVANCE, "right": ADVANCE * 2},
                {"left": ADVANCE * 2, "right": ADVANCE * 3},
            ],
            "ink": INK,
            "input": {"morae": ["き", "ゃ", "く"], "tones": ["L", "H", "L"], "following": "L"},
            "style": STYLE,
        }
    )

    assert [run["first"] for run in layout["runs"]] == [0, 1, 2]
