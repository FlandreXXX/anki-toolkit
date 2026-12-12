"""Проверки модели конфигурации: значения по умолчанию, слияние и валидация."""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import pytest

from anki_toolkit import SCHEMA_VERSION, Config, default_config
from anki_toolkit.core.config import DEFAULT_MAPPING
from anki_toolkit.core.errors import (
    ConfigSchemaVersionError,
    ConfigUnknownKeyError,
    ConfigValueError,
)

from .helpers import DEFAULT_JSON, unsupported_version


def test_default_config_is_valid_and_serializes() -> None:
    """Значения по умолчанию валидны и сериализуются в документированный формат."""
    config = default_config()

    assert config.schema_version == SCHEMA_VERSION
    assert config.to_mapping() == DEFAULT_JSON
    assert json.loads(json.dumps(config.to_mapping())) == DEFAULT_JSON


def test_to_mapping_returns_fresh_copy() -> None:
    """Копия из to_mapping не разделяет вложенные структуры с моделью."""
    first = default_config().to_mapping()
    first["display"]["padding"] = 99.0
    first["pitch_accent"]["enabled"] = False

    assert default_config().to_mapping() == DEFAULT_JSON


def test_default_mapping_is_protected_from_mutation() -> None:
    """Канонические значения по умолчанию нельзя изменить, включая вложенные секции."""
    with pytest.raises(TypeError):
        cast("dict[str, Any]", DEFAULT_MAPPING)["display"] = {}
    with pytest.raises(TypeError):
        cast("dict[str, Any]", DEFAULT_MAPPING["display"])["padding"] = 99.0
    with pytest.raises(TypeError):
        del cast("dict[str, Any]", DEFAULT_MAPPING["appearance"])["theme"]

    assert default_config().to_mapping() == DEFAULT_JSON


def test_partial_override_keeps_other_settings() -> None:
    """Частичное переопределение сохраняет остальные настройки."""
    config = Config.from_mapping({"pitch_accent": {"enabled": False}})

    assert config.pitch_accent.enabled is False
    assert config.display == default_config().display
    assert config.dictionaries == default_config().dictionaries
    assert config.appearance == default_config().appearance


def test_nested_override_keeps_sibling_keys() -> None:
    """Переопределение одного ключа внутри секции не сбрасывает соседние."""
    original = default_config().to_mapping()["display"]
    config = Config.from_mapping({"display": {"padding": 13.25}, "appearance": {"theme": "dark"}})

    assert original["padding"] != 13.25
    assert config.to_mapping()["display"] == original | {"padding": 13.25}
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
    """Неверное значение даёт ошибку с именем параметра."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping(data)

    assert captured.value.parameter == parameter
    assert captured.value.kind == "invalid_value"
    assert parameter in str(captured.value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_numbers_rejected(value: float) -> None:
    """NaN и бесконечность отвергаются."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"display": {"outline_width": value}})

    assert captured.value.parameter == "display.outline_width"


@pytest.mark.parametrize(
    ("parameter", "low", "high"),
    [
        ("outline_width", 0.0, 8.0),
        ("corner_radius", 0.0, 24.0),
        ("padding", 0.0, 32.0),
        ("font_scale", 0.5, 3.0),
    ],
)
def test_range_boundaries(parameter: str, low: float, high: float) -> None:
    """Границы диапазона включены, ближайшие значения за ними отвергаются."""
    for value in (low, high):
        config = Config.from_mapping({"display": {parameter: value}})
        assert getattr(config.display, parameter) == value

    for value in (math.nextafter(low, -math.inf), math.nextafter(high, math.inf)):
        with pytest.raises(ConfigValueError) as captured:
            Config.from_mapping({"display": {parameter: value}})
        assert captured.value.kind == "invalid_value"
        assert captured.value.parameter == f"display.{parameter}"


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


def test_current_schema_version_is_accepted() -> None:
    """Текущая версия схемы принимается и сохраняется в модели."""
    config = Config.from_mapping({"schema_version": SCHEMA_VERSION})

    assert config.schema_version == SCHEMA_VERSION
    assert config.to_mapping() == DEFAULT_JSON


@pytest.mark.parametrize(
    "data",
    [
        pytest.param({"schema_version": unsupported_version()}, id="only-version"),
        pytest.param(
            {"schema_version": unsupported_version(), "renderer": {"x": 1}},
            id="with-unknown-keys",
        ),
    ],
)
def test_unsupported_schema_version_rejected_before_keys(data: dict[str, Any]) -> None:
    """Версия проверяется первой: неподдерживаемая схема даёт ошибку версии, а не ключа."""
    with pytest.raises(ConfigSchemaVersionError) as captured:
        Config.from_mapping(data)

    assert captured.value.kind == "schema_version_unsupported"
    assert captured.value.parameter == "schema_version"


def test_unknown_non_string_key_raises_config_error() -> None:
    """Смешанные нестроковые ключи дают ConfigUnknownKeyError, а не TypeError."""
    with pytest.raises(ConfigUnknownKeyError) as captured:
        Config.from_mapping(cast("dict[str, Any]", {1: "x", "b": 2}))

    assert captured.value.kind == "unknown_key"


@pytest.mark.parametrize(
    "data",
    [
        pytest.param({10**5000: 1}, id="root"),
        pytest.param({"display": {10**5000: 1.0}}, id="display"),
        pytest.param({"dictionaries": {10**5000: 1}}, id="dictionaries"),
    ],
)
def test_unrepresentable_key_raises_typed_error(data: dict[Any, Any]) -> None:
    """Ключ-целое сверх предела CPython даёт ConfigUnknownKeyError, а не ValueError."""
    original = sys.get_int_max_str_digits()
    try:
        # Предел задаётся самим тестом: настройка интерпретатора может быть отключена (0).
        sys.set_int_max_str_digits(640)
        with pytest.raises(ConfigUnknownKeyError) as captured:
            Config.from_mapping(cast("dict[str, Any]", data))
    finally:
        # Восстановление делает сценарий независимым от порядка тестов и окружения.
        sys.set_int_max_str_digits(original)

    assert captured.value.kind == "unknown_key"
    assert captured.value.parameter is not None
    assert str(captured.value)


@pytest.mark.parametrize(
    "data",
    [
        pytest.param({"unknown": 1}, id="root"),
        pytest.param({"display": {"unknown": 1}}, id="display"),
        pytest.param({"pitch_accent": {"unknown": 1}}, id="pitch-accent"),
    ],
)
def test_unknown_key_rejected(data: dict[str, Any]) -> None:
    """Неизвестный ключ в корне и во вложенной секции — ошибка."""
    with pytest.raises(ConfigUnknownKeyError) as captured:
        Config.from_mapping(data)

    assert captured.value.kind == "unknown_key"
    assert captured.value.parameter is not None


def test_allowed_keys_follow_the_single_schema() -> None:
    """Допустимые ключи заданы только схемой: второго списка ключей нет."""
    assert Config.from_mapping(DEFAULT_MAPPING).to_mapping() == DEFAULT_JSON

    with pytest.raises(ConfigUnknownKeyError) as captured:
        Config.from_mapping({"display": {"added_key": 1.0}})
    assert captured.value.parameter == "display.added_key"

    # Известный параметр не теряется при преобразованиях: схема, модель и сериализация
    # остаются согласованными, поэтому поддерживаемое значение проходит насквозь.
    config = Config.from_mapping({"display": {"padding": 10.0}})
    assert config.display.padding == 10.0
    assert config.to_mapping()["display"] == DEFAULT_JSON["display"] | {"padding": 10.0}


def test_schema_keys_match_model_serialization() -> None:
    """Ключи схемы совпадают с ключами сериализованной модели на каждом уровне.

    Это и есть гарантия отсутствия второго списка ключей: расширение схемы без правки
    модели, валидации и `to_mapping()` ломает проверку, а не проходит незаметно.
    """
    assert _key_tree(DEFAULT_MAPPING) == _key_tree(default_config().to_mapping())


def _key_tree(mapping: Mapping[str, Any]) -> Any:
    """Дерево имён ключей: лист — имя параметра, вложенный объект — его секция."""
    return {
        key: _key_tree(value) if isinstance(value, Mapping) else None
        for key, value in mapping.items()
    }


def test_schema_version_type_checked() -> None:
    """Версия схемы должна быть целым числом, а не bool или строкой."""
    with pytest.raises(ConfigValueError) as captured:
        Config.from_mapping({"schema_version": "1"})

    assert captured.value.parameter == "schema_version"


def test_unrepresentable_schema_version_raises_typed_error() -> None:
    """Целое, не переводимое в строку, даёт штатную ошибку версии, а не ValueError."""
    original = sys.get_int_max_str_digits()
    try:
        # Предел задаётся самим тестом: настройка интерпретатора может быть отключена (0).
        sys.set_int_max_str_digits(640)
        with pytest.raises(ConfigSchemaVersionError) as captured:
            Config.from_mapping({"schema_version": 10**5000})
    finally:
        # Восстановление делает сценарий независимым от порядка тестов и окружения.
        sys.set_int_max_str_digits(original)

    assert captured.value.kind == "schema_version_unsupported"
    assert captured.value.parameter == "schema_version"
    assert str(captured.value)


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


def test_default_contour_contrast_on_light_and_dark_surfaces() -> None:
    def luminance(rgb: bytes) -> float:
        def channel(value: float) -> float:
            return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

        return sum(
            weight * channel(value / 255)
            for weight, value in zip((0.2126, 0.7152, 0.0722), rgb, strict=True)
        )

    display = default_config().display
    high = bytes.fromhex(display.high_tone_color[1:])
    low = bytes.fromhex(display.low_tone_color[1:])
    for step in range(101):
        color = bytes(round(a + (b - a) * step / 100) for a, b in zip(high, low, strict=True))
        for background in ("f5f5f7", "423e35", "fff8e1"):
            dark, light = sorted((luminance(color), luminance(bytes.fromhex(background))))
            assert (light + 0.05) / (dark + 0.05) >= 3
