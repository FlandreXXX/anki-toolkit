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
# Для постоянных сообщений сервисов допустимы только точные известные литералы.
_KEYS = {item["ru"]: key for key, item in MESSAGES.items()}


def label(key: str, locale: str) -> str:
    item = MESSAGES[key]
    return item.get(locale) or item.get("en") or item["ru"]


def translate(text: str, locale: str, fallback: str = "unexpected") -> str:
    if isinstance(text, Message):
        return label(_KEYS[text.template], locale).format_map(text.parameters)
    key = _KEYS.get(text)
    if key is None:
        key = fallback if fallback in MESSAGES else "unexpected"
    return label(key, locale)


def _source(value: dict[str, Any], locale: str) -> None:
    if value["id"] == "user":
        value["title"] = label("userDictionary", locale)
    if value["id"] in {"kanjium", "jmdict"}:
        for field in ("attribution", "license"):
            if value.get(field) in _KEYS:
                value[field] = translate(value[field], locale)
    if value.get("issue") in MESSAGES:
        value["issue"] = label(value["issue"], locale)


def _project(value: Any, locale: str) -> None:
    if isinstance(value, list):
        for row in value:
            _project(row, locale)
    if not isinstance(value, dict):
        return
    if "message" in value:
        kind = value.get("kind") or value.get("code")
        if kind:
            value["message"] = translate(value["message"], locale, kind)
    if "state" in value and "id" in value:
        _source(value, locale)
    for key in ("error", "diagnostic", "sources", "readings", "variants", "check"):
        if key in value:
            _project(value[key], locale)


def localize(reply: dict[str, Any], locale: str) -> dict[str, Any]:
    """Переводить только собственные поля проекции, сохраняя пользовательский текст."""
    _project(reply.get("value") if reply["ok"] else reply["error"], locale)
    return reply
