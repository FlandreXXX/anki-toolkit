"""Нормализация Unicode, общая для словаря и лингвистических модулей."""

import re
import unicodedata


def normalize_kana_width(text: str) -> str:
    """Раскрыть полуширинный японский диапазон и применить NFC."""
    return unicodedata.normalize(
        "NFC",
        re.sub(r"[\uff61-\uff9f]+", lambda match: unicodedata.normalize("NFKC", match[0]), text),
    )
