"""Интерпретация числовых и явных тональных контуров."""

from dataclasses import dataclass
from itertools import pairwise
from typing import Literal, cast

from .reading import Mora

type Tone = Literal["H", "L"]


@dataclass(frozen=True, slots=True)
class Contour:
    tones: tuple[Tone, ...]
    following_tone: Tone | None
    downsteps: tuple[int, ...]
    word_final_drop: bool | None


def interpret(position: int | str, mora_count: int) -> Contour:
    """Вернуть наблюдаемые уровни и позиции падения, считая моры от единицы."""
    if mora_count < 1:
        raise ValueError("Для тонального контура нужна хотя бы одна мора.")
    following: Tone | None
    if isinstance(position, str):
        if len(position) not in (mora_count, mora_count + 1):
            raise ValueError("Длина H/L должна равняться числу мор или превышать его на один.")
        if set(position) - {"H", "L"}:
            raise ValueError("Тональная строка может содержать только H и L.")
        levels = cast("tuple[Tone, ...]", tuple(position))
        tones = levels[:mora_count]
        following = levels[-1] if len(levels) > mora_count else None
    else:
        if type(position) is not int or not 0 <= position <= mora_count:
            raise ValueError("Позиция акцента должна быть целым числом от нуля до числа мор.")
        if position == 0:
            tones = ("L",) + ("H",) * (mora_count - 1)
            following = "H"
        elif position == 1:
            tones = ("H",) + ("L",) * (mora_count - 1)
            following = "L"
        else:
            tones = ("L",) + ("H",) * (position - 1) + ("L",) * (mora_count - position)
            following = "L"
    known_levels = tones if following is None else (*tones, following)
    downsteps = tuple(
        index for index, pair in enumerate(pairwise(known_levels), start=1) if pair == ("H", "L")
    )
    return Contour(
        tones, following, downsteps, None if following is None else mora_count in downsteps
    )


def interpret_stored(position: int | str, morae: tuple[Mora, ...]) -> Contour:
    """Привести прежний контур со смешанными морами к текущей сегментации."""
    try:
        return interpret(position, len(morae))
    except ValueError:
        # У объединённой моры остаётся тон её начала. Следующий тон хранится отдельно.
        widths = tuple(
            2 if len(mora.text) == 2 and (mora.text[0] < "ァ") != (mora.text[1] < "ァ") else 1
            for mora in morae
        )
        former_count = sum(widths)
        if former_count == len(morae):
            raise
        former = interpret(position, former_count)
        offset = 0
        tones: list[str] = []
        for width in widths:
            tones.append(former.tones[offset])
            offset += width
        return interpret("".join(tones) + (former.following_tone or ""), len(morae))
