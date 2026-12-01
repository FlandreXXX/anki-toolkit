"""Тесты чтения и атомарного сохранения файла конфигурации."""

from __future__ import annotations

import json
import sys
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

from .helpers import DEFAULT_JSON, write_json


def test_roundtrip_save_then_load(tmp_path: Path) -> None:
    """Пункт 4: save → load сохраняет смысл, файл — валидный JSON."""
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
    """Пункт 3: словарь и JSON-файл с теми же значениями дают одинаковую модель."""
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
    """Пункт 8: отсутствующий файл отличается от нечитаемого и битого."""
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
    """Пункт 8: ошибка доступа даёт kind file_unreadable."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)

    def deny(*_args: object, **_kwargs: object) -> str:
        raise PermissionError("нет доступа")

    monkeypatch.setattr(Path, "read_text", deny)

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "file_unreadable"


def test_broken_json_kind(tmp_path: Path) -> None:
    """Пункт 8: битый JSON даёт kind invalid_json."""
    path = tmp_path / "config.json"
    path.write_text('{"schema_version": 1,,}', encoding="utf-8")

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"
    assert captured.value.parameter == str(path)


def test_huge_integer_is_invalid_json(tmp_path: Path) -> None:
    """Целое сверх предела CPython даёт invalid_json, а не необработанный ValueError."""
    path = tmp_path / "config.json"
    digits = sys.get_int_max_str_digits() + 1
    path.write_text('{"schema_version": ' + "9" * digits + "}", encoding="utf-8")

    with pytest.raises(ConfigFileError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_json"
    assert captured.value.parameter == str(path)


def test_root_not_object(tmp_path: Path) -> None:
    """Не объект в корне JSON — ошибка значения."""
    path = write_json(tmp_path / "config.json", [1, 2, 3])

    with pytest.raises(ConfigValueError) as captured:
        load_config_file(path)

    assert captured.value.kind == "invalid_value"


def test_schema_version_error_leaves_file_untouched(tmp_path: Path) -> None:
    """Пункт 7: версия схемы 2 не изменяет файл и существующие данные."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON | {"schema_version": 2})
    before = path.read_bytes()

    with pytest.raises(ConfigSchemaVersionError):
        load_config_file(path)

    assert path.read_bytes() == before


def test_schema_version_two_file_with_new_keys(tmp_path: Path) -> None:
    """Файл схемы v2 с новыми ключами даёт ошибку версии, а не неизвестного ключа."""
    path = write_json(
        tmp_path / "config.json",
        DEFAULT_JSON | {"schema_version": 2, "renderer": {"scale": 2}},
    )
    before = path.read_bytes()

    with pytest.raises(ConfigSchemaVersionError) as captured:
        load_config_file(path)

    assert captured.value.kind == "schema_version_unsupported"
    assert captured.value.parameter == "schema_version"
    assert path.read_bytes() == before


def test_save_failure_keeps_previous_content(tmp_path: Path) -> None:
    """Пункт 9: неудачная запись не портит ранее сохранённый файл."""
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


def test_paths_with_spaces_and_unicode(tmp_path: Path) -> None:
    """Пункт 10: пути с пробелами и Unicode работают для data_dir и файла."""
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
    """Пункт 9: некорректная модель не доходит до файла, прежние данные целы."""
    path = write_json(tmp_path / "config.json", DEFAULT_JSON)
    before = path.read_bytes()
    broken = replace(default_config(), schema_version=2)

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
