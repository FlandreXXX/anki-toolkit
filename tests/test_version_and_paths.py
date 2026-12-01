"""Тесты версии, контракта путей и изоляции от Anki."""

from __future__ import annotations

import re
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

import anki_toolkit
from anki_toolkit._version import __version__ as source_version
from anki_toolkit.cli.main import installed_version, main
from anki_toolkit.core.paths import package_dir, resources_dir

# SemVer 2.0.0 без предварительных версий и метаданных сборки: MAJOR.MINOR.PATCH.
SEMVER_RE = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)")


def test_version_is_semver() -> None:
    """Версия соответствует формату MAJOR.MINOR.PATCH без ведущих нулей."""
    assert SEMVER_RE.fullmatch(source_version), source_version


def test_version_matches_metadata_and_source() -> None:
    """--version, метаданные и __version__ совпадают."""
    assert anki_toolkit.__version__ == source_version
    assert version("anki-toolkit") == source_version
    assert installed_version() == source_version


def test_installed_version_ignores_foreign_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Устаревшие метаданные другого экземпляра не подменяют версию исходников."""
    monkeypatch.setattr("anki_toolkit.cli.main.version", lambda _name: "0.0.1")

    assert installed_version() == source_version


def test_installed_version_falls_back_without_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Без метаданных установленного дистрибутива версия берётся из исходников."""
    from importlib.metadata import PackageNotFoundError

    def missing(_name: str) -> str:
        raise PackageNotFoundError

    monkeypatch.setattr("anki_toolkit.cli.main.version", missing)

    assert installed_version() == source_version


def test_cli_version_matches_metadata(capsys: pytest.CaptureFixture[str]) -> None:
    """Печатаемая CLI версия согласована с метаданными и форматом SemVer."""
    code = main(["--version"])

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == f"anki-toolkit {version('anki-toolkit')}"
    assert SEMVER_RE.fullmatch(captured.out.strip().removeprefix("anki-toolkit "))


def test_module_entry_point_reports_same_version() -> None:
    """python -m anki_toolkit --version сообщает ту же версию."""
    result = subprocess.run(
        [sys.executable, "-m", "anki_toolkit", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"anki-toolkit {source_version}"


def test_paths_independent_of_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Пути не зависят от текущего каталога."""
    before = (package_dir(), resources_dir())

    monkeypatch.chdir(tmp_path)
    after = (package_dir(), resources_dir())

    assert before == after
    assert package_dir().name == "anki_toolkit"
    assert resources_dir() == package_dir() / "resources"


def test_paths_are_absolute() -> None:
    """Пути абсолютны, каталог пакета существует."""
    assert package_dir().is_absolute()
    assert package_dir().is_dir()
    assert resources_dir().is_absolute()


def test_package_does_not_import_aqt() -> None:
    """Импорт пакета не подтягивает aqt и PyQt6."""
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
