"""Контракт путей: каталог установленного пакета и его ресурсы."""

from pathlib import Path


def package_dir() -> Path:
    """Каталог установленного пакета ``anki_toolkit`` (не зависит от cwd)."""
    return Path(__file__).resolve().parent.parent


def resources_dir() -> Path:
    """Каталог статических ресурсов пакета (шаблоны и оформление рендерера)."""
    return package_dir() / "resources"
