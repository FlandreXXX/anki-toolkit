"""Точка входа для папки дополнения Anki."""

import sys
from pathlib import Path


def _register() -> None:
    vendor = Path(__file__).parent / "vendor"
    if "anki_toolkit" in sys.modules:
        raise ImportError("Уже загружен пакет anki_toolkit. Проверьте дубликаты дополнения.")
    sys.path.insert(0, str(vendor))
    try:
        from anki_toolkit.anki.config_dialog import register
    finally:
        sys.path.remove(str(vendor))

    register(__name__)


_register()
