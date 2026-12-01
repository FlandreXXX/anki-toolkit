"""Тесты версии, контракта путей и изоляции от Anki."""

from __future__ import annotations

import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

import anki_toolkit
from anki_toolkit._version import __version__ as source_version
from anki_toolkit.cli.main import installed_version, main
from anki_toolkit.core.paths import package_dir, resources_dir


def test_version_matches_metadata_and_source() -> None:
    """Пункт 11: --version, метаданные и __version__ совпадают."""
    assert anki_toolkit.__version__ == source_version
    assert version("anki-toolkit") == source_version
    assert installed_version() == source_version


def test_version_source_is_single_place() -> None:
    """Версия объявлена в _version.py и реэкспортируется из __init__."""
    root = Path(anki_toolkit.__file__).resolve().parent
    version_file = root / "_version.py"

    assert f'__version__ = "{source_version}"' in version_file.read_text(encoding="utf-8")
    package_init = (root / "__init__.py").read_text(encoding="utf-8")
    assert "from anki_toolkit._version import __version__" in package_init
    # Ни один другой модуль не объявляет собственный литерал версии.
    for module in root.rglob("*.py"):
        if module.stem == "_version":
            continue
        assert "__version__ =" not in module.read_text(encoding="utf-8"), module


def test_cli_version_matches_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 11: печатаемая CLI версия берётся из установленных метаданных."""
    code = main(["--version"])

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == f"anki-toolkit {version('anki-toolkit')}"


def test_paths_independent_of_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Пункт 14: пути не зависят от текущего каталога."""
    before = (package_dir(), resources_dir())

    monkeypatch.chdir(tmp_path)
    after = (package_dir(), resources_dir())

    assert before == after
    assert package_dir().name == "anki_toolkit"
    assert resources_dir() == package_dir() / "resources"


def test_paths_are_absolute_and_exist() -> None:
    """Пути абсолютны, каталог пакета существует, ресурсы пока нет."""
    assert package_dir().is_absolute()
    assert package_dir().is_dir()
    assert resources_dir().is_absolute()
    assert not resources_dir().exists()


def test_package_does_not_import_aqt() -> None:
    """Пункт 13: импорт пакета не подтягивает aqt и PyQt6."""
    probe = (
        "import sys, anki_toolkit, anki_toolkit.cli.main;"
        "assert 'aqt' not in sys.modules, 'aqt импортирован';"
        "assert 'PyQt6' not in sys.modules, 'PyQt6 импортирован';"
        "print(anki_toolkit.__version__)"
    )

    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == source_version
