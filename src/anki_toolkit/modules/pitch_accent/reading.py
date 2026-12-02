"""Грамматика входного поля и границы японских мор."""

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from anki_toolkit.core.text import normalize_kana_width, reading_key

_PAIR = re.compile(r"([^{}]+)\{([^{}]+)\}")
_KANA = re.compile(r"[ぁ-ゖァ-ヺーゝゞヽヾ]")
_SMALL = frozenset("ァィゥェォャュョヮ")
# Ёон и сочетания из таблиц и примечаний к 外来語の表記.
_COMBINING = {
    "ァ": "ウクグツフヴ",
    "ィ": "ウクグスズテデトドフヴ",
    "ゥ": "トドホ",
    "ェ": "イウキギシジチヂニヒビピミリグツフヴ",
    "ォ": "ウグツフヴ",
    "ャ": "キギシジチヂニヒビピミリ",
    "ュ": "キギシジチヂニヒビピミリテデフヴ",
    "ョ": "キギシジチヂニヒビピミリフヴ",
    "ヮ": "クグ",
}


@dataclass(frozen=True, slots=True)
class PitchInput:
    term: str
    reading: str
    normalized_term: str
    display_reading: str


@dataclass(frozen=True, slots=True)
class ReadingRequest:
    mode: Literal["auto", "single", "multiple", "all"]
    term: str
    inputs: tuple[PitchInput, ...] = ()


@dataclass(frozen=True, slots=True)
class Mora:
    text: str
    start: int
    end: int


def _term_char(char: str) -> bool:
    return (
        _KANA.fullmatch(char) is not None
        or char in "々〆〇・"
        or unicodedata.name(char, "").startswith(
            ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")
        )
    )


def parse_input(value: object) -> PitchInput:
    """Разобрать одну пару, сохраняя исходные формы обоих компонентов."""
    pair = _PAIR.fullmatch(value.strip(" \u3000")) if isinstance(value, str) else None
    if pair is None:
        raise ValueError("Укажите одну пару в формате чтение{написание}.")
    reading, term = (part.strip(" \u3000") for part in pair.groups())
    return _pair(term, reading)


def _normalize_term(term: str) -> str:
    normalized_term = normalize_kana_width(term)
    if not normalized_term or not all(map(_term_char, normalized_term)):
        raise ValueError("Используйте японское написание без разметки и внутренних пробелов.")
    return normalized_term


def _pair(term: str, reading: str) -> PitchInput:
    normalized_term = _normalize_term(term)
    display_reading = normalize_kana_width(reading)
    if not display_reading or not all(_KANA.fullmatch(char) for char in display_reading):
        raise ValueError("Укажите чтение хираганой или катаканой.")
    return PitchInput(term, reading, normalized_term, display_reading)


def parse_request(value: object) -> ReadingRequest:
    """Разобрать автоматический, одиночный, множественный или полный запрос."""
    if not isinstance(value, str):
        raise ValueError("Укажите японское написание или чтение{написание}.")
    field = value.strip(" \u3000")
    pair = _PAIR.fullmatch(field)
    if pair is None:
        _normalize_term(field)
        return ReadingRequest("auto", field)
    raw_readings, term = (part.strip(" \u3000") for part in pair.groups())
    if raw_readings == "*":
        _normalize_term(term)
        return ReadingRequest("all", term)
    inputs = tuple(_pair(term, part.strip(" \u3000")) for part in raw_readings.split(","))
    if len({reading_key(item.display_reading) for item in inputs}) != len(inputs):
        raise ValueError("Не повторяйте одинаковые чтения в списке.")
    if len(inputs) > 1:
        for item in inputs:
            segment_morae(item.display_reading)
    return ReadingRequest("single" if len(inputs) == 1 else "multiple", term, inputs)


def _katakana(char: str) -> str:
    return chr(ord(char) + 0x60) if "ぁ" <= char <= "ゖ" else char


def segment_morae(display_reading: str) -> tuple[Mora, ...]:
    """Сегментировать нормализованное чтение с индексами кодовых точек Python."""
    if not display_reading or not all(_KANA.fullmatch(char) for char in display_reading):
        raise ValueError("Укажите чтение хираганой или катаканой.")
    morae: list[Mora] = []
    for index, char in enumerate(display_reading):
        kana = _katakana(char)
        previous = morae[-1].text if morae else ""
        if char == "ー" and not previous:
            raise ValueError("Знак долготы не может начинать чтение.")
        if char in "ゝゞヽヾ":
            script = ("あ", "ゖ") if char in "ゝゞ" else ("ア", "ヺ")
            if not (len(previous) == 1 and script[0] <= previous <= script[1]) or (
                _katakana(previous) in _SMALL or _katakana(previous) in "ッンヵヶ"
            ):
                raise ValueError("Знак повтора должен следовать за одиночной каной того же письма.")
        if (
            kana in _COMBINING
            and len(previous) == 1
            and (char == kana) == (previous == _katakana(previous))
            and _katakana(previous) in _COMBINING[kana]
        ):
            morae[-1] = Mora(previous + char, index - 1, index + 1)
        else:
            morae.append(Mora(char, index, index + 1))
    return tuple(morae)
