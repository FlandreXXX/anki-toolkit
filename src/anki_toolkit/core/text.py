"""Нормализация Unicode, общая для словаря и лингвистических модулей."""

import re
import unicodedata

_READING_TRANSLATION = str.maketrans(
    {chr(code): chr(code - 0x60) for code in (*range(0x30A1, 0x30F7), 0x30FD, 0x30FE)}
)
_TERM_TRANSLATION = str.maketrans(
    {chr(code): chr(code - 0xFEE0) for code in (*range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B))}
)


def strip_japanese_field(text: str) -> str:
    """Убрать обычные и полноширинные пробелы по краям поля."""
    return text.strip(" \u3000")


def normalize_kana_width(text: str) -> str:
    """Раскрыть полуширинный японский диапазон и применить NFC."""
    return unicodedata.normalize(
        "NFC",
        re.sub(r"[\uff61-\uff9f]+", lambda match: unicodedata.normalize("NFKC", match[0]), text),
    )


def term_key(term: str) -> str:
    """Сделать ключ написания с единым видом латинских букв разной ширины."""
    return normalize_kana_width(term).translate(_TERM_TRANSLATION)


def term_pattern(term: str, *, limit: int | None = None) -> str | None:
    """Шаблон точного поиска по ключам с прежним видом латиницы."""
    pattern: list[str] = []
    size = 0
    for char in term:
        if char.isascii() and char.isalpha():
            part = f"[{char}{chr(ord(char) + 0xFEE0)}]"
        else:
            part = {"*": "[*]", "?": "[?]", "[": "[[]", "]": "[]]"}.get(char, char)
        size += len(part.encode("utf-8"))
        if limit is not None and size > limit:
            return None
        pattern.append(part)
    return "".join(pattern)


def reading_key(reading: str) -> str:
    """Ключ чтения, общий для катаканы и хираганы."""
    return unicodedata.normalize(
        "NFC",
        unicodedata.normalize("NFD", normalize_kana_width(reading)).translate(_READING_TRANSLATION),
    )
