"""Тесты чтения и атомарного сохранения файла конфигурации."""

from __future__ import annotations

import json
import os
import sys
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

import pytest

from anki_toolkit import Config, default_config, load_config_file, save_config_file
from anki_toolkit.core.config import DictionariesConfig
from anki_toolkit.core.errors import (
    ConfigFileError,
    ConfigFileNotFoundError,
    ConfigSchemaVersionError,
    ConfigValueError,
)

from .helpers import DEFAULT_JSON, unsupported_version, write_json


def test_roundtrip_save_then_load(tmp_path: Path) -> None:
    """save → load сохраняет смысл, файл — валидный JSON."""
    path = tmp_path / "config.json"
    original = Config.from_mapping(
        {
            "pitch_accent": {"enabled": False},
            "dictionaries": {"data_dir": str(tmp_path / "словари")},
            "display": {"high_tone_color": "#AABBCC", "padding": 6.5},
            "appearance": {"theme": "dark"},
        }
    )

    save_config_file(path, original)

    assert load_config_file(path) == original
    assert json.loads(path.read_text(encoding="utf-8")) == original.to_mapping()
    # Цвет нормализован при валидации, поэтому в файле уже нижний регистр.
    assert json.loads(path.read_text(encoding="utf-8"))["display"]["high_tone_color"] == "#aabbcc"


def test_dict_and_file_give_same_model(tmp_path: Path) -> None:
    """Словарь и JSON-файл с теми же значениями дают одинаковую модель."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)

    assert load_config_file(path) == Config.from_mapping(DEFAULT_JSON) == default_config()


def test_file_with_bom_loads(tmp_path: Path) -> None:
    """Файл, сохранённый «Блокнотом» с BOM, читается как обычный UTF-8."""
    path = tmp_path / "config.json"
    path.write_text('{"appearance": {"theme": "dark"}}', encoding="utf-8-sig")

    loaded = load_config_file(path)

    assert loaded.appearance.theme == "dark"
    assert loaded == Config.from_mapping({"appearance": {"theme": "dark"}})


def test_file_without_bom_still_loads(tmp_path: Path) -> None:
    """Файл без BOM продолжает читаться, и сохранение не добавляет BOM."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)
    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")

    assert load_config_file(path) == default_config()


def test_save_writes_no_bom(tmp_path: Path) -> None:
    """Сохранённый файл остаётся UTF-8 без BOM, даже если читался файл с BOM."""
    path = tmp_path / "config.json"
    path.write_text('{"appearance": {"theme": "dark"}}', encoding="utf-8-sig")

    save_config_file(path, load_config_file(path))

    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
    assert load_config_file(path).appearance.theme == "dark"


def test_missing_file_raises_not_found(tmp_path: Path) -> None:
    """Отсутствующий файл отличается от нечитаемого и битого."""
    path = tmp_path / "нет.json"

    with pytest.raises(ConfigFileNotFoundError) as captured:
        load_config_file(path)

    assert captured.value.kind == "file_not_found"
    assert not path.exists()


def test_load_does_not_create_parent_dirs(tmp_path: Path) -> None:
    """Загрузка отсутствующего файла не создаёт каталогов."""
    path = tmp_path / "нет" / "каталога" / "config.json"

    with pytest.raises(ConfigFileNotFoundError):
        load_config_file(path)

    assert not (tmp_path / "нет").exists()


def test_unreadable_file_kind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ошибка доступа даёт kind file_unreadable."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)

    def deny(*_args: object, **_kwargs: object) -> str:
        raise PermissionError("нет доступа")

    monkeypatch.setattr(Path, "read_text", deny)

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "file_unreadable"


def test_broken_json_kind(tmp_path: Path) -> None:
    """Битый JSON даёт kind invalid_json."""
    path = tmp_path / "config.json"
    path.write_text('{"schema_version": 1,,}', encoding="utf-8")

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"
    assert captured.value.parameter == str(path)


def test_huge_integer_is_invalid_json(tmp_path: Path) -> None:
    """Целое сверх предела CPython даёт invalid_json, а не необработанный ValueError."""
    path = tmp_path / "config.json"
    path.write_text('{"schema_version": ' + "9" * 642 + "}", encoding="utf-8")
    original = sys.get_int_max_str_digits()
    try:
        # Предел задаётся самим тестом: значение из окружения может быть отключено (0).
        sys.set_int_max_str_digits(641)
        with pytest.raises(ConfigFileError) as captured:
            load_config_file(path)
    finally:
        # Восстановление состояния делает сценарий независимым от порядка тестов.
        sys.set_int_max_str_digits(original)

    assert captured.value.kind == "invalid_json"
    assert captured.value.parameter == str(path)


def test_deeply_nested_json_is_invalid_json(tmp_path: Path) -> None:
    """Чрезмерная вложенность даёт invalid_json, а не необработанный RecursionError."""
    # Глубина с запасом выше предела декодера любой поддерживаемой версии: 3.15
    # разбирает документ, который прежние версии отвергали по пределу рекурсии.
    path = tmp_path / "config.json"
    path.write_text("[" * 200000 + "]" * 200000, encoding="utf-8")

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"
    assert captured.value.parameter == str(path)
    assert path.read_text(encoding="utf-8") == "[" * 200000 + "]" * 200000


@pytest.mark.parametrize(
    "document",
    [
        pytest.param('{"display": {"padding": 2, "padding": 1}}', id="nested"),
        pytest.param('{"appearance": {"theme": "dark"}, "appearance": {}}', id="root-section"),
        pytest.param(
            '{"display": {"high_tone_color": "#f06292", "high_tone_color": 5}}', id="bad-last"
        ),
    ],
)
def test_duplicate_keys_are_rejected(tmp_path: Path, document: str) -> None:
    """Повторяющееся имя ключа на любом уровне отклоняется, файл остаётся нетронутым."""
    path = tmp_path / "config.json"
    path.write_text(document, encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"
    assert captured.value.parameter == str(path)
    assert "повторяющийся ключ" in captured.value.message
    assert path.read_bytes() == before


def test_duplicate_key_reports_name(tmp_path: Path) -> None:
    """Диагностика повторяющегося ключа называет само имя."""
    path = tmp_path / "config.json"
    path.write_text('{"display": {"padding": 2, "padding": 1}}', encoding="utf-8")

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert "padding" in captured.value.message


def test_root_not_object(tmp_path: Path) -> None:
    """Не объект в корне JSON — ошибка значения."""
    path = write_json(tmp_path / "config.json", [1, 2, 3])

    with pytest.raises(ConfigValueError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_value"


def test_unsupported_schema_version_leaves_file_untouched(tmp_path: Path) -> None:
    """Неподдерживаемая версия схемы не изменяет файл, а проверяется до ключей."""
    path = write_json(
        tmp_path / "config.json",
        DEFAULT_JSON | {"schema_version": unsupported_version(), "renderer": {"scale": 2}},
    )
    before = path.read_bytes()

    with pytest.raises(ConfigSchemaVersionError) as captured:
        load_config_file(path)

    assert captured.value.kind == "schema_version_unsupported"
    assert captured.value.parameter == "schema_version"
    assert path.read_bytes() == before


def test_save_failure_keeps_previous_content(tmp_path: Path) -> None:
    """Неудачная запись не портит ранее сохранённый файл."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)
    before = path.read_bytes()

    # Сохранение в отсутствующий каталог: прежний файл остаётся нетронутым.
    missing = tmp_path / "нет каталога" / "config.json"
    with pytest.raises(ConfigFileError):
        save_config_file(missing, default_config())
    assert not missing.parent.exists()

    assert path.read_bytes() == before

    # Сбой записи после создания временного файла тоже не трогает цель.
    def fail_replace(*_args: object, **_kwargs: object) -> None:
        raise OSError("диск недоступен")

    monkeypatch_target = path.parent / "config.json"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("os.replace", fail_replace)
        with pytest.raises(ConfigFileError):
            save_config_file(monkeypatch_target, Config.from_mapping({"display": {"padding": 1.0}}))

    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


def test_save_into_missing_dir_reports_unreadable(tmp_path: Path) -> None:
    """Отсутствующий родительский каталог — ошибка file_unreadable, каталог не создаётся."""
    path = tmp_path / "нет" / "config.json"

    with pytest.raises(ConfigFileError) as captured:
        save_config_file(path, default_config())

    assert captured.value.kind == "file_unreadable"
    assert not (tmp_path / "нет").exists()


def test_save_reports_denied_parent_as_file_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Отказ доступа к родительскому каталогу даёт ConfigFileError, а не PermissionError."""
    path = tmp_path / "config.json"

    def deny(*_args: object, **_kwargs: object) -> bool:
        raise PermissionError("нет доступа")

    monkeypatch.setattr(Path, "is_dir", deny)

    with pytest.raises(ConfigFileError) as captured:
        save_config_file(path, default_config())

    assert captured.value.kind == "file_unreadable"
    assert not path.exists()


def test_cleanup_failure_keeps_primary_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Отказ удаления временного файла не подменяет первичную причину и виден в ней."""

    def fail_replace(*_args: object, **_kwargs: object) -> None:
        raise OSError("замена запрещена")

    def fail_unlink(*_args: object, **_kwargs: object) -> None:
        raise OSError("удаление запрещено")

    monkeypatch.setattr("os.replace", fail_replace)
    monkeypatch.setattr(Path, "unlink", fail_unlink)

    with pytest.raises(ConfigFileError) as captured:
        save_config_file(tmp_path / "config.json", default_config())

    assert captured.value.kind == "file_unreadable"
    assert "замена запрещена" in captured.value.message
    cleanup_note = "\n".join(getattr(captured.value, "__notes__", []))
    assert "удаление запрещено" in cleanup_note


def test_cleanup_attempts_unlink_after_close_failure(tmp_path: Path) -> None:
    """Отказ закрытия дескриптора не отменяет попытку удаления временного файла."""
    unlink_calls: list[Path] = []
    opened: list[int] = []

    def fail_fdopen(fd: int, *_args: object, **_kwargs: object) -> None:
        opened.append(fd)
        raise OSError("открытие потока не удалось")

    def fail_close(*_args: object, **_kwargs: object) -> None:
        raise OSError("закрытие запрещено")

    def tracking_unlink(self: Path, missing_ok: bool = False) -> None:
        unlink_calls.append(self)
        # ОС законно отказывает в удалении, пока дескриптор не закрыт.
        raise OSError("временный файл занят")

    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("os.fdopen", fail_fdopen)
            patch.setattr("os.close", fail_close)
            patch.setattr(Path, "unlink", tracking_unlink)
            with pytest.raises(ConfigFileError) as captured:
                save_config_file(tmp_path / "config.json", default_config())
    finally:
        # Имитация снята, но восстановление функций не освобождает настоящий дескриптор
        # и временный файл: оба принадлежат сценарию и закрываются явно.
        for fd in opened:
            with suppress(OSError):
                os.close(fd)
        for leftover in tmp_path.iterdir():
            leftover.unlink()

    assert "открытие потока не удалось" in captured.value.message
    assert unlink_calls, "удаление временного файла не выполнялось"
    cleanup_note = "\n".join(getattr(captured.value, "__notes__", []))
    assert "закрытие запрещено" in cleanup_note
    assert not list(tmp_path.iterdir())


def test_save_leaves_no_temp_files(tmp_path: Path) -> None:
    """После успешного сохранения временных файлов не остаётся."""
    path = tmp_path / "config.json"

    save_config_file(path, default_config())

    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


def test_save_replaces_existing_file_atomically(tmp_path: Path) -> None:
    """Повторное сохранение заменяет содержимое целиком."""
    path = tmp_path / "config.json"
    save_config_file(path, default_config())
    save_config_file(path, Config.from_mapping({"appearance": {"theme": "light"}}))

    assert load_config_file(path).appearance.theme == "light"


def test_save_through_symlink_updates_target(tmp_path: Path) -> None:
    """Сохранение по символической ссылке обновляет её цель, а не отвязывает ссылку."""
    target = tmp_path / "real.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "link.json"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("символические ссылки недоступны без специальных прав")

    save_config_file(link, Config.from_mapping({"appearance": {"theme": "dark"}}))

    assert link.is_symlink()
    assert load_config_file(target).appearance.theme == "dark"
    assert link.resolve() == target


@pytest.mark.skipif(os.name != "posix", reason="режим прав POSIX не проверяется на Windows")
def test_save_preserves_existing_file_mode(tmp_path: Path) -> None:
    """Режим прав существующего файла сохраняется, доступ группы не пропадает."""
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o640)

    save_config_file(path, Config.from_mapping({"appearance": {"theme": "dark"}}))

    assert path.stat().st_mode & 0o777 == 0o640


def test_load_rejects_too_large_file(tmp_path: Path) -> None:
    """Файл сверх предела размера отвергается до чтения и разбора."""
    from anki_toolkit.core.config import MAX_CONFIG_BYTES

    path = tmp_path / "config.json"
    path.write_bytes(b"{}" + b" " * (MAX_CONFIG_BYTES + 1))

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"


def test_malformed_utf8_is_invalid_json(tmp_path: Path) -> None:
    """Недоступный для декодирования UTF-8 — повреждённое содержимое, а не отказ доступа."""
    path = tmp_path / "config.json"
    path.write_bytes(b'{"appearance": {"theme": "\xff\xfe"}}')

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_non_json_constants_are_invalid_json(tmp_path: Path, constant: str) -> None:
    """NaN и Infinity стандартный разбор допускает молча: файл отвергается как битый JSON."""
    path = tmp_path / "config.json"
    path.write_text(f'{{"display": {{"padding": {constant}}}}}', encoding="utf-8")

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"


def test_load_applies_overrides_before_validation(tmp_path: Path) -> None:
    """Переопределение с более высоким приоритетом исправляет некорректное значение файла."""
    path = write_json(tmp_path / "config.json", {"dictionaries": {"data_dir": "relative/dir"}})

    loaded = load_config_file(
        path, overrides={"dictionaries": {"data_dir": str(tmp_path / "data")}}
    )

    assert loaded.dictionaries.data_dir == str(tmp_path / "data")


def test_save_reports_malformed_model_as_config_error(tmp_path: Path) -> None:
    """Модель с секцией неверного типа отвергается документированной ошибкой, не AttributeError."""
    broken = replace(default_config(), pitch_accent=None)

    with pytest.raises(ConfigValueError):
        save_config_file(tmp_path / "config.json", broken)


def test_paths_with_spaces_and_unicode(tmp_path: Path) -> None:
    """Пути с пробелами и Unicode работают для data_dir и файла."""
    data_dir = tmp_path / "словари и данные"
    data_dir.mkdir()
    config_dir = tmp_path / "кон фиг"
    path = config_dir / "config.json"
    config = Config.from_mapping({"dictionaries": {"data_dir": str(data_dir)}})

    config_dir.mkdir()
    save_config_file(path, config)
    loaded = load_config_file(path)

    assert loaded.dictionaries.data_dir == str(data_dir)
    assert loaded == config


def test_save_validates_before_writing(tmp_path: Path) -> None:
    """Некорректная модель не доходит до файла, прежние данные целы."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)
    before = path.read_bytes()
    broken = replace(default_config(), schema_version=unsupported_version())

    with pytest.raises(ConfigSchemaVersionError):
        save_config_file(path, broken)

    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


def test_save_with_surrogate_value_keeps_previous_file(tmp_path: Path) -> None:
    """Суррогат в модели даёт ошибку конфигурации, прежний файл и каталог целы."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)
    before = path.read_bytes()
    broken = replace(
        default_config(),
        dictionaries=DictionariesConfig(data_dir="C:\\x\ud800", check_for_updates=True),
    )

    with pytest.raises(ConfigValueError):
        save_config_file(path, broken)

    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


def test_save_surrogate_failure_leaves_no_temp_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Сбой кодирования при записи не оставляет временных файлов и не портит цель."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)
    before = path.read_bytes()

    def fail_write(*_args: object, **_kwargs: object) -> None:
        raise UnicodeEncodeError("utf-8", "x", 0, 1, "суррогат")

    monkeypatch.setattr("os.fdopen", fail_write)

    with pytest.raises(ConfigFileError) as captured:
        save_config_file(path, Config.from_mapping({"appearance": {"theme": "dark"}}))

    assert captured.value.kind == "file_unreadable"
    assert path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json"]


def test_file_removed_between_stat_and_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.json"
    save_config_file(path, default_config())
    read = Path.read_text

    def disappear(target: Path, **options: str) -> str:
        if target == path:
            target.unlink()
        return read(target, encoding=options["encoding"])

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", disappear)
        with pytest.raises(ConfigFileNotFoundError) as failure:
            load_config_file(path)
    assert isinstance(failure.value.__cause__, FileNotFoundError)
    assert not path.exists()
