"""Общие помощники тестов: не обращаются к сети, Anki и реальному профилю."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from anki_toolkit import SCHEMA_VERSION

# Независимый эталон документированного формата: сознательно повторяет
# docs/configuration.md, а не берётся из производственной конфигурации.
DEFAULT_JSON: dict[str, Any] = {
    "schema_version": 1,
    "pitch_accent": {"enabled": True},
    "frequency": {"rules": [], "overwrite": False},
    "dictionaries": {"data_dir": None, "check_for_updates": True},
    "display": {
        "high_tone_color": "#d66796",
        "low_tone_color": "#708bd4",
        "outline_width": 2.5,
        "corner_radius": 6.0,
        "padding": 10.0,
        "font_scale": 1.0,
    },
    "audio": {
        "enabled": True,
        "endpoint": None,
        "executable": None,
        "port": 10101,
        "device": "cpu",
        "threads": 0,
        "timeout": 180,
        "cache_mib": 512,
        "profiles": None,
        "word_profile": None,
        "sentence_profile": None,
    },
    "appearance": {"theme": "inherit"},
}


def write_json(path: Path, data: Any) -> Path:
    """Записать данные как JSON с UTF-8 без BOM."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def unsupported_version() -> int:
    """Версия схемы, гарантированно не поддерживаемая текущей политикой."""
    return SCHEMA_VERSION + 1
