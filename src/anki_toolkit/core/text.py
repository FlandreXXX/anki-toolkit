"""Нормализация Unicode, общая для словаря и лингвистических модулей."""

import re
import unicodedata

_READING_TRANSLATION = str.maketrans(
    {chr(code): chr(code - 0x60) for code in (*range(0x30A1, 0x30F7), 0x30FD, 0x30FE)}
)


def normalize_kana_width(text: str) -> str:
    """Раскрыть полуширинный японский диапазон и применить NFC."""
    return unicodedata.normalize(
        "NFC",
        re.sub(r"[\uff61-\uff9f]+", lambda match: unicodedata.normalize("NFKC", match[0]), text),
    )


def reading_key(reading: str) -> str:
    """Ключ чтения, общий для катаканы и хираганы."""
    return unicodedata.normalize(
        "NFC",
        unicodedata.normalize("NFD", normalize_kana_width(reading)).translate(_READING_TRANSLATION),
    )
