"""Интерпретация числовых и явных тональных контуров."""

from dataclasses import dataclass
from itertools import pairwise
from typing import Literal, cast

from .reading import Mora

type Tone = Literal["H", "L"]
type ContourSemantics = Literal["current", "legacy", "unknown"]


@dataclass(frozen=True, slots=True)
class Contour:
    tones: tuple[Tone, ...]
    following_tone: Tone | None
    downsteps: tuple[int, ...]
    word_final_drop: bool | None


def _numeric_levels(position: int, mora_count: int) -> tuple[tuple[Tone, ...], Tone]:
    if type(position) is not int or not 0 <= position <= mora_count:
        raise ValueError("Позиция акцента должна быть целым числом от нуля до числа мор.")
    high: tuple[Tone, ...] = ("H",)
    low: tuple[Tone, ...] = ("L",)
    if position == 0:
        return low + high * (mora_count - 1), "H"
    if position == 1:
        return high + low * (mora_count - 1), "L"
    return low + high * (position - 1) + low * (mora_count - position), "L"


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
        tones, following = _numeric_levels(position, mora_count)
    known_levels = tones if following is None else (*tones, following)
    downsteps = tuple(
        index for index, pair in enumerate(pairwise(known_levels), start=1) if pair == ("H", "L")
    )
    return Contour(
        tones, following, downsteps, None if following is None else mora_count in downsteps
    )


def _legacy_widths(morae: tuple[Mora, ...]) -> tuple[int, ...]:
    return tuple(
        2 if len(mora.text) == 2 and (mora.text[0] < "ァ") != (mora.text[1] < "ァ") else 1
        for mora in morae
    )


def _legacy_contour(position: int | str, widths: tuple[int, ...]) -> Contour:
    former = interpret(position, sum(widths))
    # У объединённой моры остаётся тон её начала. Следующий тон хранится отдельно.
    offset = 0
    tones: list[str] = []
    for width in widths:
        tones.append(former.tones[offset])
        offset += width
    return interpret("".join(tones) + (former.following_tone or ""), len(widths))


def interpret_stored(
    position: int | str, morae: tuple[Mora, ...], semantics: ContourSemantics
) -> Contour:
    """Вернуть контур только при установленной или однозначной семантике."""
    if semantics == "current":
        return interpret(position, len(morae))
    widths = _legacy_widths(morae)
    if sum(widths) == len(morae):
        return interpret(position, len(morae))
    if semantics == "legacy":
        return _legacy_contour(position, widths)
    try:
        current = interpret(position, len(morae))
        if current == _legacy_contour(position, widths):
            return current
    except ValueError as error:
        raise ValueError(_UNKNOWN_SEMANTICS) from error
    raise ValueError(_UNKNOWN_SEMANTICS)


_UNKNOWN_SEMANTICS = (
    "Для сохранённого контура не установлена версия деления на моры. "
    "Укажите семантику исходного пользовательского архива по его происхождению."
)


def _valid(position: int | str, count: int) -> bool:
    """Проверить допустимость позиции без построения контура."""
    if isinstance(position, str):
        return len(position) in (count, count + 1) and not set(position) - {"H", "L"}
    return type(position) is int and 0 <= position <= count


def validate_positions(
    positions: tuple[int | str, ...], morae: tuple[Mora, ...], semantics: ContourSemantics
) -> None:
    """Проверить позиции записи, не строя контур для каждой из них."""
    current = len(morae)
    legacy = sum(_legacy_widths(morae))
    allowed = {
        "current": (current,),
        "legacy": (legacy,),
        "unknown": (current, legacy),
    }[semantics]
    if all(any(_valid(position, count) for count in allowed) for position in positions):
        return
    raise ValueError("Позиция акцента недопустима для этой семантики.")
