"""Точка входа для папки дополнения Anki."""

import sys
from pathlib import Path


def _register() -> None:
    vendor = Path(__file__).parent / "vendor"
    sys.path.insert(0, str(vendor))
    from anki_toolkit.anki.config_dialog import register

    register(__name__)


_register()
