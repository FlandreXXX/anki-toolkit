"""Проверки модели конфигурации: значения по умолчанию, слияние и валидация."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from anki_toolkit import SCHEMA_VERSION, Config, default_config
from anki_toolkit.core.errors import (
    ConfigSchemaVersionError,
    ConfigUnknownKeyError,
    ConfigValueError,
)

from .helpers import DEFAULT_JSON


def test_default_config_is_valid_and_serializes() -> None:
    """Пункт 1: значения по умолчанию валидны и сериализуются."""
    config = default_config()

    assert config.schema_version == SCHEMA_VERSION == 1
    assert config.to_mapping() == DEFAULT_JSON
    assert json.loads(json.dumps(config.to_mapping())) == DEFAULT_JSON


def test_to_mapping_returns_fresh_copy() -> None:
    """Копия из to_mapping не разделяет вложенные структуры с моделью."""
    first = default_config().to_mapping()
    first["display"]["padding"] = 99.0
    first["pitch_accent"]["enabled"] = False

    assert default_config().to_mapping() == DEFAULT_JSON


def test_partial_override_keeps_other_settings() -> None:
    """Пункт 2: частичное переопределение сохраняет остальные настройки."""
    config = Config.from_mapping({"pitch_accent": {"enabled": False}})

    assert config.pitch_accent.enabled is False
    assert config.display == default_config().display
    assert config.dictionaries == default_config().dictionaries
    assert config.appearance == default_config().appearance


def test_nested_override_keeps_sibling_keys() -> None:
    """Переопределение одного ключа внутри секции не сбрасывает соседние."""
    config = Config.from_mapping({"display": {"padding": 10.0}, "appearance": {"theme": "dark"}})

    assert config.display.padding == 10.0
    assert config.display.outline_width == 1.0
    assert config.display.high_tone_color == "#f06292"
    assert config.appearance.theme == "dark"


def test_colors_are_normalized_to_lowercase() -> None:
    """Цвета приводятся к нижнему регистру."""
    config = Config.from_mapping(
        {"display": {"high_tone_color": "#F06292", "low_tone_color": "#42A5F5"}}
    )

    assert config.display.high_tone_color == "#f06292"
    assert config.display.low_tone_color == "#42a5f5"


@pytest.mark.parametrize(
    ("data", "parameter"),
    [
        pytest.param({"pitch_accent": {"enabled": "true"}}, "pitch_accent.enabled", id="str-bool"),
        pytest.param(
            {"dictionaries": {"check_for_updates": 1}},
            "dictionaries.check_for_updates",
            id="int-bool",
        ),
        pytest.param({"display": {"outline_width": True}}, "display.outline_width", id="bool-num"),
        pytest.param({"display": {"padding": "2"}}, "display.padding", id="str-num"),
        pytest.param(
            {"display": {"high_tone_color": "f06292"}},
            "display.high_tone_color",
            id="color-no-hash",
        ),
        pytest.param(
            {"display": {"low_tone_color": "#f0629"}},
            "display.low_tone_color",
            id="color-short",
        ),
        pytest.param(
            {"display": {"high_tone_color": "#gggggg"}},
            "display.high_tone_color",
            id="color-bad-hex",
        ),
        pytest.param({"display": {"outline_width": -0.1}}, "display.outline_width", id="low-width"),
        pytest.param({"display": {"outline_width": 8.1}}, "display.outline_width", id="high-width"),
        pytest.param({"display": {"corner_radius": 24.5}}, "display.corner_radius", id="radius"),
        pytest.param({"display": {"padding": 33.0}}, "display.padding", id="padding"),
        pytest.param({"display": {"font_scale": 0.4}}, "display.font_scale", id="font-low"),
        pytest.param({"display": {"font_scale": 3.5}}, "display.font_scale", id="font-high"),
        pytest.param({"appearance": {"theme": "solarized"}}, "appearance.theme", id="theme"),
        pytest.param({"appearance": {"theme": 1}}, "appearance.theme", id="theme-type"),
        pytest.param({"dictionaries": {"data_dir": 5}}, "dictionaries.data_dir", id="dir-type"),
        pytest.param({"dictionaries": {"data_dir": ""}}, "dictionaries.data_dir", id="dir-empty"),
        pytest.param(
            {"dictionaries": {"data_dir": "relative/path"}},
            "dictionaries.data_dir",
            id="dir-rel",
        ),
    ],
)
def test_invalid_values_report_parameter(data: dict[str, Any], parameter: str) -> None:
    """Пункт 5: неверное значение даёт ошибку с именем параметра."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping(data)

    assert captured.value.parameter == parameter
    assert captured.value.kind == "invalid_value"
    assert parameter in str(captured.value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_numbers_rejected(value: float) -> None:
    """Пункт 5: NaN и бесконечность отвергаются."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"display": {"outline_width": value}})

    assert captured.value.parameter == "display.outline_width"


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(int("9" * 400), id="huge-int"),
        pytest.param(-(int("9" * 400)), id="huge-negative-int"),
        pytest.param(10**400, id="ten-pow-400"),
    ],
)
def test_huge_integers_rejected_without_overflow(value: int) -> None:
    """Гигантское целое даёт ConfigValueError с параметром, а не OverflowError."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"display": {"outline_width": value}})

    assert captured.value.kind == "invalid_value"
    assert captured.value.parameter == "display.outline_width"


def test_surrogate_in_data_dir_rejected() -> None:
    """Суррогат Unicode в пути отвергается валидацией, модель не создаётся."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"dictionaries": {"data_dir": "C:\\x\ud800"}})

    assert captured.value.parameter == "dictionaries.data_dir"
    assert captured.value.kind == "invalid_value"


def test_lone_high_surrogate_in_data_dir_rejected() -> None:
    """Одиночный суррогат в любом месте пути отвергается."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"dictionaries": {"data_dir": "/tmp/\udfff/словари"}})

    assert captured.value.parameter == "dictionaries.data_dir"


def test_schema_version_checked_before_unknown_keys() -> None:
    """Версия схемы проверяется первой: файл v2 с новыми ключами даёт версию, не ключ."""
    with pytest.raises(ConfigSchemaVersionError) as captured:
        Config.from_mapping({"schema_version": 2, "renderer": {"x": 1}})

    assert captured.value.kind == "schema_version_unsupported"
    assert captured.value.parameter == "schema_version"


def test_schema_version_two_without_new_keys() -> None:
    """Версия 2 без новых ключей даёт ту же ошибку версии."""
    with pytest.raises(ConfigSchemaVersionError) as captured:
        Config.from_mapping({"schema_version": 2})

    assert captured.value.kind == "schema_version_unsupported"


def test_unknown_non_string_key_raises_config_error() -> None:
    """Смешанные нестроковые ключи дают ConfigUnknownKeyError, а не TypeError."""
    with pytest.raises(ConfigUnknownKeyError) as captured:
        Config.from_mapping(cast("dict[str, Any]", {1: "x", "b": 2}))

    assert captured.value.kind == "unknown_key"


@pytest.mark.parametrize(
    "data",
    [
        pytest.param({"unknown": 1}, id="root"),
        pytest.param({"display": {"unknown": 1}}, id="display"),
        pytest.param({"pitch_accent": {"unknown": 1}}, id="pitch-accent"),
    ],
)
def test_unknown_key_rejected(data: dict[str, Any]) -> None:
    """Пункт 6: неизвестный ключ в корне и во вложенной секции — ошибка."""
    with pytest.raises(ConfigUnknownKeyError) as captured:
        Config.from_mapping(data)

    assert captured.value.kind == "unknown_key"
    assert captured.value.parameter is not None


def test_schema_version_two_rejected() -> None:
    """Пункт 7: другая версия схемы даёт ConfigSchemaVersionError."""
    with pytest.raises(ConfigSchemaVersionError) as captured:
        Config.from_mapping({"schema_version": 2})

    assert captured.value.kind == "schema_version_unsupported"
    assert captured.value.parameter == "schema_version"


def test_schema_version_type_checked() -> None:
    """Версия схемы должна быть целым числом, а не bool или строкой."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"schema_version": "1"})

    assert captured.value.parameter == "schema_version"


def test_data_dir_accepts_absolute_path(tmp_path: Path) -> None:
    """Абсолютный путь принимается, существование каталога не требуется."""
    # Путь строится от tmp_path: жёсткий Windows-путь не абсолютен на Linux.
    data_dir = str(tmp_path / "нет такого каталога")
    config = Config.from_mapping({"dictionaries": {"data_dir": data_dir}})

    assert config.dictionaries.data_dir == data_dir
    assert not (tmp_path / "нет такого каталога").exists()


def test_data_dir_rejects_nul() -> None:
    """NUL в пути недопустим."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"dictionaries": {"data_dir": "C:/данные\0"}})

    assert captured.value.parameter == "dictionaries.data_dir"


def test_section_must_be_object() -> None:
    """Секция не объект — ошибка значения с именем секции."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"display": "нет"})

    assert captured.value.parameter == "display"


def test_root_must_be_mapping() -> None:
    """Корень не отображение — ошибка значения."""
    with pytest.raises(ConfigValueError):
        Config.from_mapping(cast("dict[str, Any]", ["display"]))
