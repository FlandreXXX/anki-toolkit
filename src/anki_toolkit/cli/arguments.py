"""Явные пути локальных инженерных операций."""

import argparse
from pathlib import Path


def local_path(value: str | Path) -> Path:
    """Относительный путь ограничен рабочим каталогом, абсолютный выбирается явно."""
    path = Path(value)
    try:
        if not path.name or ".." in path.parts or path.is_symlink():
            raise ValueError
        root = path.parent if path.is_absolute() else Path.cwd().resolve()
        target = path.resolve()
        if not target.is_relative_to(root) or target != path.absolute():
            raise ValueError
        if target.exists() and not target.is_file():
            raise ValueError
    except (OSError, ValueError, RuntimeError) as error:
        raise argparse.ArgumentTypeError(
            "Укажите прямой локальный путь без переходов вверх и ссылок."
        ) from error
    return root / target.relative_to(root)
