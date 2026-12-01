"""Модель конфигурации: значения по умолчанию, слияние, валидация, загрузка и сохранение."""

from __future__ import annotations

import copy
import json
import math
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from anki_toolkit.core.errors import (
    ConfigError,
    ConfigFileError,
    ConfigFileNotFoundError,
    ConfigSchemaVersionError,
    ConfigUnknownKeyError,
    ConfigValueError,
)

SCHEMA_VERSION: int = 1

_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")
_THEMES = frozenset({"inherit", "light", "dark"})
_ROOT_KEYS = frozenset({"schema_version", "pitch_accent", "dictionaries", "display", "appearance"})
_PITCH_ACCENT_KEYS = frozenset({"enabled"})
_DICTIONARIES_KEYS = frozenset({"data_dir", "check_for_updates"})
_DISPLAY_KEYS = frozenset(
    {
        "high_tone_color",
        "low_tone_color",
        "outline_width",
        "corner_radius",
        "padding",
        "font_scale",
    }
)
_APPEARANCE_KEYS = frozenset({"theme"})

DEFAULT_MAPPING: Mapping[str, Any] = {
    "schema_version": SCHEMA_VERSION,
    "pitch_accent": {"enabled": True},
    "dictionaries": {"data_dir": None, "check_for_updates": True},
    "display": {
        "high_tone_color": "#f06292",
        "low_tone_color": "#42a5f5",
        "outline_width": 1.0,
        "corner_radius": 4.0,
        "padding": 2.0,
        "font_scale": 1.0,
    },
    "appearance": {"theme": "inherit"},
}


@dataclass(frozen=True, slots=True)
class PitchAccentConfig:
    """Настройки тоновой раскраски."""

    enabled: bool


@dataclass(frozen=True, slots=True)
class DictionariesConfig:
    """Настройки словарей."""

    data_dir: str | None
    check_for_updates: bool


@dataclass(frozen=True, slots=True)
class DisplayConfig:
    """Цвета и метрики отображения."""

    high_tone_color: str
    low_tone_color: str
    outline_width: float
    corner_radius: float
    padding: float
    font_scale: float


@dataclass(frozen=True, slots=True)
class AppearanceConfig:
    """Тема оформления."""

    theme: str


@dataclass(frozen=True, slots=True)
class Config:
    """Полная валидная конфигурация."""

    schema_version: int
    pitch_accent: PitchAccentConfig
    dictionaries: DictionariesConfig
    display: DisplayConfig
    appearance: AppearanceConfig

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], *, source: str = "<memory>") -> Config:
        """Собрать конфигурацию: версия схемы, значения по умолчанию, переопределения, проверка."""
        if not isinstance(data, Mapping):
            raise ConfigValueError(f"корневое значение источника {source} должно быть объектом")
        # Версия проверяется первой: файл чужой схемы почти наверняка несёт новые ключи.
        version = _schema_version(data)
        merged = _merge(DEFAULT_MAPPING, data)
        _reject_unknown(merged, _ROOT_KEYS, prefix="")

        pitch_accent = _section(merged, "pitch_accent")
        _reject_unknown(pitch_accent, _PITCH_ACCENT_KEYS, prefix="pitch_accent")
        dictionaries = _section(merged, "dictionaries")
        _reject_unknown(dictionaries, _DICTIONARIES_KEYS, prefix="dictionaries")
        display = _section(merged, "display")
        _reject_unknown(display, _DISPLAY_KEYS, prefix="display")
        appearance = _section(merged, "appearance")
        _reject_unknown(appearance, _APPEARANCE_KEYS, prefix="appearance")

        return cls(
            schema_version=version,
            pitch_accent=PitchAccentConfig(
                enabled=_bool(pitch_accent["enabled"], "pitch_accent.enabled"),
            ),
            dictionaries=DictionariesConfig(
                data_dir=_data_dir(dictionaries["data_dir"]),
                check_for_updates=_bool(
                    dictionaries["check_for_updates"],
                    "dictionaries.check_for_updates",
                ),
            ),
            display=DisplayConfig(
                high_tone_color=_color(display["high_tone_color"], "display.high_tone_color"),
                low_tone_color=_color(display["low_tone_color"], "display.low_tone_color"),
                outline_width=_number(display["outline_width"], "display.outline_width", 0.0, 8.0),
                corner_radius=_number(display["corner_radius"], "display.corner_radius", 0.0, 24.0),
                padding=_number(display["padding"], "display.padding", 0.0, 32.0),
                font_scale=_number(display["font_scale"], "display.font_scale", 0.5, 3.0),
            ),
            appearance=AppearanceConfig(
                theme=_theme(appearance["theme"], "appearance.theme"),
            ),
        )

    def to_mapping(self) -> dict[str, Any]:
        """Свежая копия конфигурации, пригодная для JSON."""
        return {
            "schema_version": self.schema_version,
            "pitch_accent": {"enabled": self.pitch_accent.enabled},
            "dictionaries": {
                "data_dir": self.dictionaries.data_dir,
                "check_for_updates": self.dictionaries.check_for_updates,
            },
            "display": {
                "high_tone_color": self.display.high_tone_color,
                "low_tone_color": self.display.low_tone_color,
                "outline_width": self.display.outline_width,
                "corner_radius": self.display.corner_radius,
                "padding": self.display.padding,
                "font_scale": self.display.font_scale,
            },
            "appearance": {"theme": self.appearance.theme},
        }


def default_config() -> Config:
    """Конфигурация из встроенных значений по умолчанию."""
    return Config.from_mapping({})


def load_config_file(path: Path) -> Config:
    """Прочитать конфигурацию из файла. Ничего не создаёт и не изменяет."""
    try:
        # utf-8-sig: файл, сохранённый «Блокнотом» с BOM, остаётся читаемым.
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as error:
        raise ConfigFileNotFoundError(
            f"файл конфигурации не найден: {path}", parameter=str(path)
        ) from error
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigFileError(
            f"файл конфигурации не читается: {path} ({error})",
            kind="file_unreadable",
            parameter=str(path),
        ) from error

    try:
        data = json.loads(text)
    except ValueError as error:
        # ValueError шире JSONDecodeError: предел длины целого в CPython срабатывает
        # уже после разбора и тоже означает непригодный JSON.
        raise ConfigFileError(
            f"файл конфигурации содержит некорректный JSON: {path} ({error})",
            kind="invalid_json",
            parameter=str(path),
        ) from error

    if not isinstance(data, dict):
        raise ConfigValueError(
            f"корневое значение файла {path} должно быть JSON-объектом", parameter=str(path)
        )
    return Config.from_mapping(data, source=str(path))


def save_config_file(path: Path, config: Config) -> None:
    """Атомарно записать конфигурацию: временный файл в том же каталоге, затем замена."""
    # Повторная валидация отсекает некорректную модель до любых операций с файлом.
    payload = Config.from_mapping(config.to_mapping()).to_mapping()
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    parent = path.parent
    handle: int | None = None
    temp_path: str | None = None
    try:
        # Проверка внутри охраняемого блока: is_dir() пробрасывает отказ доступа
        # к родительскому каталогу, а вызывающий ждёт ConfigFileError, не PermissionError.
        if not parent.is_dir():
            raise ConfigFileError(
                f"каталог конфигурации не существует: {parent}",
                kind="file_unreadable",
                parameter=str(path),
            )
        handle, temp_path = tempfile.mkstemp(dir=parent, prefix=f".{path.name}.", suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            # Дескриптор передан потоку: закрывать его вручную больше не нужно.
            handle = None
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        Path(temp_path).replace(path)
        temp_path = None
    except (OSError, UnicodeEncodeError, ValueError) as error:
        raise ConfigFileError(
            f"не удалось сохранить конфигурацию: {path} ({error})",
            kind="file_unreadable",
            parameter=str(path),
        ) from error
    finally:
        if handle is not None:
            # fdopen не состоялся — дескриптор остался наш, иначе файл не удалить.
            os.close(handle)
        if temp_path is not None:
            Path(temp_path).unlink(missing_ok=True)


def _merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Рекурсивно наложить переопределения на базовые значения."""
    # Копия нужна, чтобы вложенные словари не разделялись между вызовами.
    result: dict[str, Any] = copy.deepcopy(dict(base))
    for key, value in override.items():
        current = result.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            result[key] = _merge(current, value)
        else:
            result[key] = value
    return result


def _reject_unknown(section: Mapping[str, Any], allowed: frozenset[str], *, prefix: str) -> None:
    """Неизвестный ключ на любом уровне — ошибка валидации."""
    # key=str: ключи могут быть любого типа, сравнение не должно падать с TypeError.
    unknown = sorted(set(section) - allowed, key=str)
    if unknown:
        key = unknown[0]
        name = f"{prefix}.{key}" if prefix else str(key)
        raise ConfigUnknownKeyError(f"неизвестный ключ конфигурации: {name}", parameter=name)


def _schema_version(data: Mapping[str, Any]) -> int:
    """Прочитать и проверить версию схемы до слияния и проверки ключей."""
    if "schema_version" not in data:
        return SCHEMA_VERSION
    version = data["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConfigValueError("версия схемы должна быть целым числом", parameter="schema_version")
    if version != SCHEMA_VERSION:
        raise ConfigSchemaVersionError(
            f"версия схемы {version} не поддерживается, ожидается {SCHEMA_VERSION}",
            parameter="schema_version",
        )
    return version


def _section(data: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = data[name]
    if not isinstance(value, Mapping):
        raise ConfigValueError(f"секция должна быть объектом: {name}", parameter=name)
    return value


def _bool(value: Any, parameter: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigValueError("ожидается значение true или false", parameter=parameter)
    return value


def _number(value: Any, parameter: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ConfigValueError("ожидается число", parameter=parameter)
    try:
        number = float(value)
    except (OverflowError, ValueError):
        # Гигантское целое не переводится в float — это неверное значение, а не сбой.
        raise ConfigValueError("число должно быть конечным", parameter=parameter) from None
    if not math.isfinite(number):
        raise ConfigValueError("число должно быть конечным", parameter=parameter)
    if not low <= number <= high:
        raise ConfigValueError(
            f"значение должно быть в диапазоне от {low} до {high}",
            parameter=parameter,
        )
    return number


def _color(value: Any, parameter: str) -> str:
    if not isinstance(value, str):
        raise ConfigValueError("ожидается строка с цветом #rrggbb", parameter=parameter)
    if not _COLOR_RE.fullmatch(value):
        raise ConfigValueError("цвет должен иметь вид #rrggbb", parameter=parameter)
    return value.lower()


def _theme(value: Any, parameter: str) -> str:
    if not isinstance(value, str):
        raise ConfigValueError("ожидается название темы", parameter=parameter)
    if value not in _THEMES:
        raise ConfigValueError(
            "тема должна быть одной из: inherit, light, dark", parameter=parameter
        )
    return value


def _data_dir(value: Any) -> str | None:
    parameter = "dictionaries.data_dir"
    if value is None:
        return None
    if not isinstance(value, str):
        raise ConfigValueError("ожидается абсолютный путь или null", parameter=parameter)
    if not value:
        raise ConfigValueError("путь не должен быть пустым", parameter=parameter)
    if "\0" in value:
        raise ConfigValueError("путь не должен содержать NUL", parameter=parameter)
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        # Суррогаты не переживают печать и запись файла — отказ на входе.
        raise ConfigValueError(
            "путь должен быть корректной строкой UTF-8", parameter=parameter
        ) from None
    if not Path(value).is_absolute():
        raise ConfigValueError("путь должен быть абсолютным", parameter=parameter)
    return value


__all__ = [
    "SCHEMA_VERSION",
    "AppearanceConfig",
    "Config",
    "ConfigError",
    "DictionariesConfig",
    "DisplayConfig",
    "PitchAccentConfig",
    "default_config",
    "load_config_file",
    "save_config_file",
]
