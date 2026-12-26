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


_POS_ALIASES: dict[str, str] = {}


def _pos_key(value: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum()
    )


def _pos_alias(canonical: str, *aliases: str) -> None:
    for alias in (canonical, *aliases):
        _POS_ALIASES[_pos_key(alias)] = canonical


_pos_alias(
    "名詞",
    "noun",
    "существительное",
    "имя существительное",
    "名词",
)
_pos_alias(
    "名詞-数詞",
    "数詞",
    "numeral",
    "числительное",
    "число",
    "имя числительное",
    "数词",
)
_pos_alias("代名詞", "pronoun", "местоимение", "代词", "代名词")
_pos_alias(
    "形状詞",
    "形容動詞",
    "形容动词",
    "形状词",
    "adjectival",
    "adjectival noun",
    "adjectival verb",
    "na-adjective",
    "na adjective",
    "(na) adjective",
    "adjective (na)",
    "(な) adjective",
    "な形容詞",
    "ナ形容詞",
    "な形容词",
    "ナ形容词",
    "(な)形容詞",
    "(な)形容词",
    "な-形容詞",
    "な-形容词",
    "(な) прилагательное",
    "な-прилагательное",
    "на-прилагательное",
    "прилагательное (な)",
    "прилагательное (на)",
    "полуприлагательное",
    "адъективное существительное",
    "предикативное прилагательное",
)
_pos_alias(
    "形容詞",
    "adjective",
    "прилагательное",
    "имя прилагательное",
    "i-adjective",
    "i adjective",
    "(i) adjective",
    "adjective (i)",
    "い形容詞",
    "イ形容詞",
    "い形容词",
    "(い) adjective",
    "(い)形容詞",
    "(い)形容词",
    "(い) прилагательное",
    "い-прилагательное",
    "и-прилагательное",
    "прилагательное (い)",
    "прилагательное (и)",
    "形容词",
)
_pos_alias(
    "連体詞",
    "連體詞",
    "连体词",
    "adnominal",
    "adnominal adjective",
    "prenominal adjective",
    "pre-noun adjectival",
    "адноминальное прилагательное",
    "атрибутивное прилагательное",
    "предыменное слово",
)
_pos_alias("副詞", "adverb", "наречие", "副词")
_pos_alias("接続詞", "conjunction", "союз", "连词", "接续词")
_pos_alias(
    "感動詞",
    "間投詞",
    "间投词",
    "interjection",
    "междометие",
    "感叹词",
    "感动词",
)
_pos_alias(
    "動詞",
    "verb",
    "глагол",
    "动词",
    "переходный/непереходный глагол",
    "непереходный/переходный глагол",
    "transitive/intransitive verb",
    "自他動詞",
    "自他动词",
)
_pos_alias("他動詞", "переходный глагол", "transitive verb", "vt", "他动词", "及物动词", "及物動詞")
_pos_alias(
    "自動詞", "непереходный глагол", "intransitive verb", "vi", "自动词", "不及物动词", "不及物動詞"
)
_pos_alias("サ変", "(する) глагол", "глагол する", "suru verb", "する verb", "サ変動詞", "サ变动词")
_pos_alias("の形容詞", "(の) прилагательное", "no-adjective", "の adjective", "の形容词")
_pos_alias("形状詞-タリ", "(たる) прилагательное", "taru adjective", "タルト形容動詞")
_pos_alias(
    "助動詞",
    "auxiliary verb",
    "auxiliary",
    "вспомогательный глагол",
    "助动词",
)
_pos_alias("助詞", "particle", "частица", "助词")
_pos_alias(
    "接頭辞",
    "接頭詞",
    "接頭語",
    "prefix",
    "приставка",
    "префикс",
    "接头词",
    "前缀",
)
_pos_alias(
    "接尾辞",
    "接尾詞",
    "接尾語",
    "suffix",
    "суффикс",
    "接尾词",
    "后缀",
)
_pos_alias(
    "補助記号",
    "辅助符号",
    "supplementary symbol",
    "auxiliary symbol",
    "дополнительный знак",
    "вспомогательный знак",
    "знак препинания",
)
_pos_alias("記号", "記號", "符号", "记号", "symbol", "sign", "символ", "знак")
_pos_alias("空白", "whitespace", "space", "blank", "пробел", "空格")
_pos_alias("連語", "phrase", "collocation", "словосочетание", "词组")

_POS_LABELS = (
    "代名詞",
    "副詞",
    "助動詞",
    "助詞-係助詞",
    "助詞-副助詞",
    "助詞-接続助詞",
    "助詞-格助詞",
    "助詞-準体助詞",
    "助詞-終助詞",
    "動詞-一般",
    "動詞-非自立可能",
    "名詞-助動詞語幹",
    "名詞-固有名詞-一般",
    "名詞-固有名詞-人名-一般",
    "名詞-固有名詞-人名-名",
    "名詞-固有名詞-人名-姓",
    "名詞-固有名詞-地名-一般",
    "名詞-固有名詞-地名-国",
    "名詞-固有名詞-組織",
    "名詞-数詞",
    "名詞-普通名詞-サ変可能",
    "名詞-普通名詞-サ変形状詞可能",
    "名詞-普通名詞-一般",
    "名詞-普通名詞-副詞可能",
    "名詞-普通名詞-助数詞可能",
    "名詞-普通名詞-形状詞可能",
    "形容詞-一般",
    "形容詞-非自立可能",
    "形状詞-タリ",
    "形状詞-一般",
    "形状詞-助動詞語幹",
    "感動詞-フィラー",
    "感動詞-一般",
    "接尾辞-動詞的",
    "接尾辞-名詞的-サ変可能",
    "接尾辞-名詞的-一般",
    "接尾辞-名詞的-副詞可能",
    "接尾辞-名詞的-助数詞",
    "接尾辞-形容詞的",
    "接尾辞-形状詞的",
    "接続詞",
    "接頭辞",
    "空白",
    "補助記号-一般",
    "補助記号-句点",
    "補助記号-括弧閉",
    "補助記号-括弧開",
    "補助記号-読点",
    "補助記号-AA-一般",
    "補助記号-AA-顔文字",
    "記号-一般",
    "記号-文字",
    "連体詞",
)
_KNOWN_POS = frozenset(_POS_ALIASES.values()) | frozenset(
    "-".join(parts[:length])
    for label in _POS_LABELS
    for parts in (label.split("-"),)
    for length in range(1, len(parts) + 1)
)


def known_pos(value: str) -> str | None:
    normalized = normalize_pos(value)
    return normalized if normalized in _KNOWN_POS else None


def normalize_pos(value: str | None) -> str | None:
    """Привести локализованное обозначение части речи к каноническому виду."""
    if not isinstance(value, str):
        return value
    text = unicodedata.normalize("NFKC", value).strip()
    if not text:
        return text
    if canonical := _POS_ALIASES.get(_pos_key(text)):
        return canonical
    for index, char in enumerate(text):
        if char != "-":
            continue
        tail = text[index + 1 :].strip()
        if tail and (canonical := _POS_ALIASES.get(_pos_key(text[:index]))):
            return f"{canonical}-{tail}"
    return text
