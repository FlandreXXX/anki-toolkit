"""Локализация представления Anki без изменения исходных ответов сервисов."""

import json
import sys
from pathlib import Path
from typing import Any

from anki_toolkit.core.errors import Message


def locale_for(language: str | None) -> str:
    language_id, *tags = (language or "").lower().replace("_", "-").split("-")
    if language_id == "ru":
        return "ru"
    if (
        language_id == "zh"
        and not {"tw", "hk", "mo", "hant"}.intersection(tags)
        and {"cn", "sg", "hans"}.intersection(tags)
    ):
        return "zh-Hans"
    return "en"


def host_locale() -> str:
    return locale_for(getattr(sys.modules.get("anki.lang"), "current_lang", None))


def _catalog(name: str) -> dict[str, dict[str, str]]:
    return json.loads(Path(__file__).with_name(name).read_text("utf-8"))


MESSAGES = _catalog("messages.json") | _catalog("native.json")


def _reverse(catalog: dict[str, dict[str, str]]) -> dict[str, str]:
    """Обратный поиск по русским литералам каталога диагностик."""
    found: dict[str, str] = {}
    ambiguous: set[str] = set()
    for key, item in catalog.items():
        if found.setdefault(item["ru"], key) != key:
            ambiguous.add(item["ru"])
    return {literal: key for literal, key in found.items() if literal not in ambiguous}


# Для постоянных сообщений сервисов допустимы только известные литералы диагностик.
# Каталог интерфейса в обратный поиск не входит: одинаковые строки UI не должны
# переопределять причину сообщения, а неоднозначный литерал остаётся без ключа.
_KEYS = _reverse(_catalog("native.json"))


def label(key: str, locale: str) -> str:
    item = MESSAGES[key]
    return item.get(locale) or item.get("en") or item["ru"]


def _parameter(value: object, locale: str) -> object:
    """Параметр-сообщение переводится рекурсивно, чтобы причина осталась понятной."""
    if isinstance(value, Message):
        return _projected(_KEYS.get(value.template) or "unexpected", locale, value.parameters)
    return value


def _projected(key: str | None, locale: str, parameters: dict[str, object] | None = None) -> str:
    if key is None or key not in MESSAGES:
        key = "unexpected"
    try:
        text = label(key, locale)
        if not parameters:
            return text
        return text.format_map(
            {name: _parameter(value, locale) for name, value in parameters.items()}
        )
    except (KeyError, IndexError, ValueError):
        # Каталог повреждён или параметры не совпали с шаблоном: пользователь
        # получает общую диагностику, а не traceback и не обрывок шаблона.
        return label("unexpected", locale)


def translate(text: str, locale: str, fallback: str = "unexpected") -> str:
    if isinstance(text, Message):
        return _projected(_KEYS.get(text.template) or fallback, locale, text.parameters)
    return _projected(_KEYS.get(text) or fallback, locale)


def _source(value: dict[str, Any], locale: str) -> None:
    if value["id"] == "user":
        value["title"] = label("userDictionary", locale)
    if value["id"] in {"kanjium", "jmdict"}:
        for field in ("attribution", "license"):
            if value.get(field) in _KEYS:
                value[field] = translate(value[field], locale)
    issue = value.get("issue")
    # Машинное значение причины остаётся исходным, описание живёт рядом и всегда
    # присутствует в ответе, чтобы тип моста не расходился с фактом.
    issue_message = None
    if issue is not None:
        key = issue if issue in MESSAGES else "unknown"
        issue_message = label(key, locale)
    value["issueMessage"] = issue_message


def _message(value: dict[str, Any], locale: str) -> None:
    if "message" not in value:
        return
    kind = value.get("kind") or value.get("code")
    if isinstance(kind, str) and kind.startswith("audio."):
        if locale == "ru":
            return
        reason = value.get("reason")
        if isinstance(reason, str) and reason in MESSAGES:
            value["message"] = label(reason, locale)
            return
        kind = {"audio.accent": "audio.errorAccent", "audio.reading": "audio.errorReading"}.get(
            kind, kind
        )
        kind = kind if kind in MESSAGES else "audio.uiFailure"
    if kind:
        value["message"] = translate(value["message"], locale, kind)


def _cases(value: dict[str, Any], locale: str) -> None:
    cases = value.get("cases")
    if not isinstance(cases, list):
        return
    for case in cases:
        if not isinstance(case, dict):
            continue
        reason = case.get("reason")
        if isinstance(reason, str) and reason in MESSAGES:
            case["reason"] = label(reason, locale)


def _project(value: Any, locale: str) -> None:
    if isinstance(value, list):
        for row in value:
            _project(row, locale)
        return
    if not isinstance(value, dict):
        return
    _message(value, locale)
    if "state" in value and "id" in value:
        _source(value, locale)
    _cases(value, locale)
    for key in ("error", "diagnostic", "sources", "readings", "variants", "check"):
        if key in value:
            _project(value[key], locale)


def localize(reply: dict[str, Any], locale: str) -> dict[str, Any]:
    """Переводить только собственные поля проекции, сохраняя пользовательский текст."""
    _project(reply.get("value") if reply["ok"] else reply["error"], locale)
    return reply
