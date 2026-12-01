"""Тесты CLI: команды, коды выхода, JSON-режим и отсутствие traceback."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from anki_toolkit import __version__, default_config
from anki_toolkit.cli.main import main

from .helpers import DEFAULT_JSON, write_json


def run_json(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, Any, str]:
    """Запустить CLI в JSON-режиме и вернуть код, разобранный документ и stderr."""
    code = main(argv)
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 11/12: --version печатает имя и версию без traceback."""
    code = main(["--version"])

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == f"anki-toolkit {__version__}"


def test_help_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 12: --help работает и упоминает реальные команды."""
    code = main(["--help"])

    captured = capsys.readouterr()
    assert code == 0
    assert "config" in captured.out
    assert "dictionary" not in captured.out


def test_show_defaults_human(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 12: config show печатает dotted.key = value."""
    code = main(["config", "show"])

    captured = capsys.readouterr()
    assert code == 0
    assert "dictionaries.data_dir = null" in captured.out
    assert 'appearance.theme = "inherit"' in captured.out
    assert captured.err == ""


def test_show_defaults_json(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 12: config show --json — ровно один JSON-документ в stdout."""
    code, document, err = run_json(capsys, ["config", "show", "--json"])

    assert code == 0
    assert document == DEFAULT_JSON
    assert err == ""


def test_show_from_file(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Пункт 12: config show -c читает явный файл."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON | {"appearance": {"theme": "dark"}})

    code, document, err = run_json(capsys, ["config", "show", "-c", str(path), "--json"])

    assert code == 0
    assert document["appearance"]["theme"] == "dark"
    assert err == ""


def test_data_dir_override(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Пункт 12: --data-dir переопределяет dictionaries.data_dir."""
    data_dir = tmp_path / "словари и данные"

    code, document, _ = run_json(capsys, ["config", "show", "--data-dir", str(data_dir), "--json"])

    assert code == 0
    assert document["dictionaries"]["data_dir"] == str(data_dir)


def test_data_dir_override_rejects_relative(capsys: pytest.CaptureFixture[str]) -> None:
    """Относительный --data-dir отвергается с кодом 1."""
    code, document, _ = run_json(capsys, ["config", "show", "--data-dir", "relative", "--json"])

    assert code == 1
    assert document["error"]["parameter"] == "dictionaries.data_dir"


def test_validate_success_json(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 12: config validate --json возвращает valid и конфигурацию."""
    code, document, err = run_json(capsys, ["config", "validate", "--json"])

    assert code == 0
    assert document == {"valid": True, "config": default_config().to_mapping()}
    assert err == ""


def test_validate_success_human(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 12: в человеческом режиме печатается сообщение об успехе."""
    code = main(["config", "validate"])

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == "конфигурация корректна"


def test_validate_error_exit_one(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Пункт 12: config validate на битом файле даёт код 1 и объяснение."""
    path = tmp_path / "config.json"
    path.write_text("{битый json", encoding="utf-8")

    code = main(["config", "validate", "-c", str(path)])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "ошибка конфигурации" in captured.err
    assert "Traceback" not in captured.err


def test_validate_error_json_document(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Пункт 12: ошибка в JSON-режиме — единственный документ в stdout."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON | {"schema_version": 2})

    code, document, err = run_json(capsys, ["config", "validate", "-c", str(path), "--json"])

    assert code == 1
    assert document["error"]["kind"] == "schema_version_unsupported"
    assert document["error"]["parameter"] == "schema_version"
    assert document["error"]["message"]
    assert err == ""


def test_missing_config_file_exit_one(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Пункт 12: отсутствующий файл — код 1 и причина в stderr."""
    path = tmp_path / "нет.json"

    code = main(["config", "show", "-c", str(path)])

    captured = capsys.readouterr()
    assert code == 1
    assert "не найден" in captured.err
    assert "Traceback" not in captured.err


def test_unknown_command_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 12: ошибка использования даёт код 2 и не падает traceback."""
    code = main(["dictionary", "show"])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.err
    assert "Traceback" not in captured.err


def test_missing_command_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Пункт 12: отсутствие команды — ошибка использования, код 2."""
    code = main([])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.err
