"""Адаптер конфигурации для Anki Desktop."""

from pathlib import Path


def dictionary_directory(addon: Path) -> Path:
    return addon / "user_files" / "dictionaries"
