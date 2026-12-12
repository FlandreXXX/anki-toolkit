"""Тесты CLI: команды, коды выхода, JSON-режим и отсутствие трассировки стека."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from anki_toolkit import __version__, default_config
from anki_toolkit.cli.main import _localize_usage_message, main

from .helpers import DEFAULT_JSON, unsupported_version, write_json

# Кодировка консоли в CI на windows-latest: русский текст в неё не влезает.
LEGACY_ENV = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}

# Идентификатор, которого нет и не будет среди команд продукта.
UNKNOWN_COMMAND = "no-such-command"


def run_cli_subprocess(argv: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
    """Запустить CLI отдельным процессом с устаревшей кодировкой потоков."""
    env = {**os.environ, **LEGACY_ENV}
    return subprocess.run(
        [sys.executable, "-m", "anki_toolkit", *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        cwd=cwd,
        check=False,
    )


def run_json(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, Any, str]:
    """Запустить CLI в JSON-режиме и вернуть код, разобранный документ и stderr."""
    code = main(argv)
    captured = capsys.readouterr()
    return code, json.loads(captured.out), captured.err


def test_success_output_survives_cp1252_console(tmp_path: Path) -> None:
    """Русский текст в stdout не падает при кодировке консоли cp1252."""
    result = run_cli_subprocess(["config", "validate"], cwd=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "Traceback" not in result.stderr
    assert "Traceback" not in result.stdout
    assert result.stdout.strip() == "конфигурация корректна"


def test_error_output_survives_cp1252_console(tmp_path: Path) -> None:
    """Русский текст ошибки в stderr не падает при кодировке консоли cp1252."""
    broken = tmp_path / "config.json"
    broken.write_text("{битый json", encoding="utf-8")

    result = run_cli_subprocess(["config", "show", "-c", str(broken)], cwd=tmp_path)

    assert result.returncode == 1, result.stderr
    assert "Traceback" not in result.stderr
    assert "Traceback" not in result.stdout
    assert result.stderr.strip()
    assert "ошибка конфигурации" in result.stderr


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    """--version печатает имя и версию без трассировки стека."""
    code = main(["--version"])

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == f"anki-toolkit {__version__}"


def test_help_flag_lists_working_commands(capsys: pytest.CaptureFixture[str]) -> None:
    """--help работает во всех уровнях и перечисляет действующие команды."""
    assert main(["--help"]) == 0
    top_level = capsys.readouterr().out
    assert main(["config", "--help"]) == 0
    config_help = capsys.readouterr().out

    assert "config" in top_level
    assert "использование:" in top_level
    assert "usage:" not in top_level
    # Проверяются именно действующие команды; запрета на будущие в справке нет.
    assert "show" in config_help
    assert "validate" in config_help


def test_help_is_localized_without_translated_identifiers(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Справка русскоязычная, но машинные имена флагов и команд не переводятся."""
    main(["--help"])
    top_level = capsys.readouterr().out
    main(["config", "show", "--help"])
    show_help = capsys.readouterr().out

    assert "--version" in top_level
    assert "--help" in top_level
    assert "--json" in show_help
    assert "--data-dir" in show_help
    assert "показать эту справку и выйти" in show_help
    assert "show this help message and exit" not in show_help


def test_show_defaults_human(capsys: pytest.CaptureFixture[str]) -> None:
    """config show печатает «имя параметра = значение» со значениями в форме JSON."""
    code = main(["config", "show"])

    captured = capsys.readouterr()
    assert code == 0
    assert "dictionaries.data_dir = null" in captured.out
    assert 'appearance.theme = "inherit"' in captured.out
    assert "display.outline_width = 2.5" in captured.out
    assert captured.err == ""


def test_show_defaults_json(capsys: pytest.CaptureFixture[str]) -> None:
    """config show --json — ровно один JSON-документ в stdout."""
    code, document, err = run_json(capsys, ["config", "show", "--json"])

    assert code == 0
    assert document == DEFAULT_JSON
    assert err == ""


def test_show_from_file(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """config show -c читает явный файл."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON | {"appearance": {"theme": "dark"}})

    code, document, err = run_json(capsys, ["config", "show", "-c", str(path), "--json"])

    assert code == 0
    assert document["appearance"]["theme"] == "dark"
    assert err == ""


def test_data_dir_override(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """--data-dir переопределяет dictionaries.data_dir, включая пути с пробелами."""
    data_dir = tmp_path / "словари и данные"

    code, document, _ = run_json(capsys, ["config", "show", "--data-dir", str(data_dir), "--json"])

    assert code == 0
    assert document["dictionaries"]["data_dir"] == str(data_dir)


def test_data_dir_override_wins_over_file(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Явный --data-dir побеждает значение из файла, соседние параметры сохраняются."""
    from_file = tmp_path / "из файла"
    from_cli = tmp_path / "из cli"
    path = write_json(
        tmp_path / "config.json",
        DEFAULT_JSON
        | {
            "dictionaries": {"data_dir": str(from_file), "check_for_updates": False},
            "appearance": {"theme": "dark"},
        },
    )
    before = path.read_bytes()

    code, document, err = run_json(
        capsys, ["config", "show", "-c", str(path), "--data-dir", str(from_cli), "--json"]
    )

    assert code == 0
    assert document["dictionaries"]["data_dir"] == str(from_cli)
    assert document["dictionaries"]["check_for_updates"] is False
    assert document["appearance"]["theme"] == "dark"
    assert document["display"] == DEFAULT_JSON["display"]
    assert err == ""
    assert path.read_bytes() == before


def test_data_dir_override_rejects_relative(capsys: pytest.CaptureFixture[str]) -> None:
    """Относительный --data-dir отвергается с кодом 1."""
    code, document, _ = run_json(capsys, ["config", "show", "--data-dir", "relative", "--json"])

    assert code == 1
    assert document["error"]["parameter"] == "dictionaries.data_dir"


def test_validate_success_json(capsys: pytest.CaptureFixture[str]) -> None:
    """config validate --json возвращает valid и конфигурацию."""
    code, document, err = run_json(capsys, ["config", "validate", "--json"])

    assert code == 0
    assert document == {"valid": True, "config": default_config().to_mapping()}
    assert err == ""


def test_validate_success_human(capsys: pytest.CaptureFixture[str]) -> None:
    """В человеческом режиме печатается сообщение об успехе."""
    code = main(["config", "validate"])

    captured = capsys.readouterr()
    assert code == 0
    assert captured.out.strip() == "конфигурация корректна"


def test_validate_error_exit_one(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """config validate на битом файле даёт код 1 и объяснение."""
    path = tmp_path / "config.json"
    path.write_text("{битый json", encoding="utf-8")

    code = main(["config", "validate", "-c", str(path)])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "ошибка конфигурации" in captured.err
    assert "Traceback" not in captured.err


def test_validate_error_json_document(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Ошибка в JSON-режиме — единственный документ в stdout."""
    path = write_json(
        tmp_path / "config.json", DEFAULT_JSON | {"schema_version": unsupported_version()}
    )

    code, document, err = run_json(capsys, ["config", "validate", "-c", str(path), "--json"])

    assert code == 1
    assert document["error"]["kind"] == "schema_version_unsupported"
    assert document["error"]["parameter"] == "schema_version"
    assert document["error"]["message"]
    assert err == ""


def test_duplicate_key_error_survives_json_mode(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Повторяющийся ключ даёт один документ ошибки, а не трассировку стека."""
    path = tmp_path / "config.json"
    path.write_text('{"display": {"padding": 2, "padding": 1}}', encoding="utf-8")

    code, document, err = run_json(capsys, ["config", "validate", "-c", str(path), "--json"])

    assert code == 1
    assert document["error"]["kind"] == "invalid_json"
    assert document["error"]["parameter"] == str(path)
    assert "padding" in document["error"]["message"]
    assert err == ""


def test_deeply_nested_error_survives_json_mode(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Чрезмерная вложенность даёт документ ошибки, а не трассировку стека."""
    path = tmp_path / "config.json"
    # Глубина с запасом выше предела декодера любой поддерживаемой версии: 3.15
    # разбирает документ, который прежние версии отвергали по пределу рекурсии.
    path.write_text("[" * 200000 + "]" * 200000, encoding="utf-8")

    code, document, err = run_json(capsys, ["config", "validate", "-c", str(path), "--json"])

    assert code == 1
    assert document["error"]["kind"] == "invalid_json"
    assert err == ""


def test_missing_config_file_exit_one(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    """Отсутствующий файл — код 1 и причина в stderr."""
    path = tmp_path / "нет.json"

    code = main(["config", "show", "-c", str(path)])

    captured = capsys.readouterr()
    assert code == 1
    assert "не найден" in captured.err
    assert "Traceback" not in captured.err


def test_error_message_does_not_repeat_parameter(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """В человекочитаемом сообщении имя параметра появляется ровно один раз."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON | {"display": {"padding": 99.0}})

    code = main(["config", "validate", "-c", str(path)])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.err.count("display.padding") == 1


def test_unknown_command_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Неизвестная команда даёт код 2, русское содержание ошибки и не печатает стек."""
    code = main([UNKNOWN_COMMAND])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert captured.err
    assert "Traceback" not in captured.err
    assert "ошибка: аргумент <команда>: недопустимое значение" in captured.err
    # Форма перечисления вариантов зависит от версии argparse; проверяется содержание.
    assert "допустимо:" in captured.err
    assert "config" in captured.err.split("допустимо:", 1)[1]
    assert UNKNOWN_COMMAND in captured.err


def test_unknown_nested_command_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Неизвестное действие внутри команды проверяется по русскому содержанию ошибки."""
    code = main(["config", UNKNOWN_COMMAND])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "ошибка: аргумент <действие>: недопустимое значение" in captured.err
    choices = captured.err.split("допустимо:", 1)[1]
    assert "show" in choices
    assert "validate" in choices
    assert UNKNOWN_COMMAND in captured.err


def test_missing_command_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Отсутствие команды — ошибка использования с русским текстом, код 2."""
    code = main([])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "ошибка: не указаны обязательные аргументы: <команда>" in captured.err


def test_missing_nested_command_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Отсутствие действия внутри команды — ошибка использования с русским текстом."""
    code = main(["config"])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "ошибка: не указаны обязательные аргументы: <действие>" in captured.err


def test_unknown_argument_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Неизвестный аргумент — русская диагностика с сохранением имени аргумента."""
    code = main(["config", "show", "--nope"])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "ошибка: неизвестные аргументы: --nope" in captured.err


def test_missing_flag_value_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Пропущенное значение флага — русская диагностика с машинным именем флага."""
    code = main(["config", "show", "-c"])

    captured = capsys.readouterr()
    assert code == 2
    assert captured.out == ""
    assert "ошибка: аргумент -c/--config: ожидается одно значение" in captured.err


def test_explicit_value_on_boolean_flag_is_localized(capsys: pytest.CaptureFixture[str]) -> None:
    """Явное значение у булева флага сообщается по-русски, имя флага не переводится."""
    code = main(["config", "show", "--json=false"])

    captured = capsys.readouterr()
    assert code == 2
    assert "ошибка: аргумент --json: явное значение 'false' не допускается" in captured.err


def test_choice_value_with_separator_is_localized(capsys: pytest.CaptureFixture[str]) -> None:
    """Значение с текстом разделителя остаётся в своём захвате."""
    code = main(["no (choose from x)"])

    captured = capsys.readouterr()
    assert code == 2
    assert (
        "ошибка: аргумент <команда>: недопустимое значение 'no (choose from x)' (допустимо: "
        in captured.err
    )
    # Кавычки вокруг вариантов зависят от версии argparse: проверяется само содержание.
    assert "config" in captured.err.split("допустимо: ", 1)[1]


def test_choice_value_with_structural_separator_is_localized(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Разделитель структуры внутри значения не сдвигает границы диагностики."""
    code = main(["foo: invalid choice: bar"])

    captured = capsys.readouterr()
    assert code == 2
    assert (
        "ошибка: аргумент <команда>: недопустимое значение "
        "'foo: invalid choice: bar' (допустимо: " in captured.err
    )
    assert "config" in captured.err.split("допустимо: ", 1)[1]


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        pytest.param(
            "argument <команда>: invalid choice: 'x' (choose from 'show', 'validate')",
            "аргумент <команда>: недопустимое значение 'x' (допустимо: 'show', 'validate')",
            id="regular",
        ),
        pytest.param(
            "argument <команда>: invalid choice: 'a (choose from b' (choose from 'c')",
            "аргумент <команда>: недопустимое значение 'a (choose from b' (допустимо: 'c')",
            id="value-with-separator",
        ),
        pytest.param(
            "argument <команда>: invalid choice: 'a: invalid choice: b' (choose from 'c')",
            "аргумент <команда>: недопустимое значение 'a: invalid choice: b' (допустимо: 'c')",
            id="value-with-structural-separator",
        ),
        pytest.param(
            "argument <команда>: invalid choice: 'a\\'b' (choose from 'c')",
            "аргумент <команда>: недопустимое значение 'a\\'b' (допустимо: 'c')",
            id="value-with-escaped-quote",
        ),
        pytest.param(
            "argument x: invalid choice: '' (choose from 'a')",
            "аргумент x: недопустимое значение '' (допустимо: 'a')",
            id="empty-value",
        ),
        pytest.param(
            "argument : invalid choice: 'v' (choose from 'a')",
            "argument : invalid choice: 'v' (choose from 'a')",
            id="empty-argument",
        ),
        pytest.param(
            "argument x: invalid choice: 'v' (choose from )",
            "argument x: invalid choice: 'v' (choose from )",
            id="empty-choices",
        ),
        pytest.param(
            "argument x: 'v' (choose from 'a')",
            "argument x: 'v' (choose from 'a')",
            id="missing-separators",
        ),
        pytest.param(
            "argument x: invalid choice: 'v (choose from 'a')",
            "argument x: invalid choice: 'v (choose from 'a')",
            id="unterminated-value",
        ),
        pytest.param(
            "argument x: invalid choice: v (choose from c",
            "argument x: invalid choice: v (choose from c",
            id="no-closing-paren",
        ),
        pytest.param(
            "argument x: invalid choice: v (choose from c)\n",
            "argument x: invalid choice: v (choose from c)\n",
            id="trailing-newline",
        ),
    ],
)
def test_usage_message_localization(message: str, expected: str) -> None:
    """Разбор формата не меняет захваты, а нераспознанное сообщение возвращается как есть."""
    assert _localize_usage_message(message) == expected


def test_long_unrecognized_message_is_returned_unchanged() -> None:
    """Длинный вход без закрывающей скобки не распознаётся и возвращается без изменений."""
    message = "argument " + "a: invalid choice: b (choose from c" * 200

    assert _localize_usage_message(message) == message


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param([UNKNOWN_COMMAND], id="unknown-command"),
        pytest.param(["config", UNKNOWN_COMMAND], id="unknown-action"),
        pytest.param(["config", "show", "--nope"], id="unknown-argument"),
        pytest.param([], id="missing-command"),
    ],
)
def test_usage_error_does_not_dispatch(argv: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """Ошибка разбора завершает вызов кодом 2 и не доходит до выполнения команды."""
    from anki_toolkit.cli import main as cli_main

    def fail(*_args: object, **_kwargs: object) -> int:
        raise AssertionError("команда выполняется после ошибки разбора")

    monkeypatch.setattr(cli_main, "_run", fail)

    assert main(argv) == 2


def test_usage_error_process_exit_code(tmp_path: Path) -> None:
    """Процесс ``python -m anki_toolkit`` завершается с кодом ошибки использования."""
    result = run_cli_subprocess([UNKNOWN_COMMAND], cwd=tmp_path)

    assert result.returncode == 2, result.stderr
    assert "Traceback" not in result.stderr
    assert "ошибка: аргумент <команда>: недопустимое значение" in result.stderr


def test_control_sequences_are_escaped_in_usage_errors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Управляющие символы в аргументах экранируются и не доходят до терминала."""
    code = main(["config", "show", "--\x1b[2J"])

    captured = capsys.readouterr()
    assert code == 2
    assert "\x1b" not in captured.err
    assert "\\x1b" in captured.err


def test_control_sequences_are_escaped_in_config_errors(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Управляющие символы в ключе файла экранируются в человекочитаемой диагностике."""
    path = write_json(tmp_path / "config.json", {"\x1b[2J": 1})

    code = main(["config", "validate", "-c", str(path)])

    captured = capsys.readouterr()
    assert code == 1
    assert "\x1b" not in captured.err
    assert "\\x1b" in captured.err


def test_cli_override_repairs_invalid_file_value(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Корректный --data-dir заменяет некорректный путь из файла, а не падает на нём."""
    path = write_json(tmp_path / "config.json", {"dictionaries": {"data_dir": "relative/dir"}})
    data_dir = tmp_path / "data"

    code, document, err = run_json(
        capsys, ["config", "show", "-c", str(path), "--data-dir", str(data_dir), "--json"]
    )

    assert code == 0
    assert document["dictionaries"]["data_dir"] == str(data_dir)
    assert err == ""
