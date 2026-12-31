"""Модель конфигурации: значения по умолчанию, слияние, валидация, загрузка и сохранение."""

from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import stat
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from anki_toolkit.core.errors import (
    ConfigFileError,
    ConfigFileNotFoundError,
    ConfigSchemaVersionError,
    ConfigUnknownKeyError,
    ConfigValueError,
    Message,
)
from anki_toolkit.core.speech import Band, Compressor, Profile

SCHEMA_VERSION: int = 1
FREQUENCY_RULES = "frequency.rules"

# Предел размера файла конфигурации: защита от чтения гигантского файла целиком.
MAX_CONFIG_BYTES: int = 1024 * 1024

_COLOR_RE = re.compile(r"#[0-9a-fA-F]{6}")
_THEMES = frozenset({"inherit", "light", "dark"})
_UNKNOWN_KEY_MESSAGE = "неизвестный ключ конфигурации"
_PROFILE_FIELDS = frozenset(field.name for field in fields(Profile))
_BAND_FIELDS = frozenset(field.name for field in fields(Band))
_COMPRESSOR_FIELDS = frozenset(field.name for field in fields(Compressor))
DISPLAY_RANGES = MappingProxyType(
    {
        "outline_width": (0.0, 8.0),
        "corner_radius": (0.0, 24.0),
        "padding": (0.0, 32.0),
        "font_scale": (0.5, 3.0),
    }
)
AUDIO_RANGES = MappingProxyType(
    {
        "port": (1, 65535),
        "threads": (0, 1024),
        "timeout": (1, 3600),
        "cache_mib": (1, 1048576),
    }
)

# Единственный владелец схемы: состав ключей и значения по умолчанию заданы здесь один раз,
# поэтому проверка неизвестных ключей и слияние опираются на эту же структуру. Вложенные
# словари защищены от изменения: mappingproxy не даёт изменить канонические значения.
DEFAULT_MAPPING: Mapping[str, Any] = MappingProxyType(
    {
        "schema_version": SCHEMA_VERSION,
        "pitch_accent": MappingProxyType({"enabled": True}),
        "dictionaries": MappingProxyType({"data_dir": None, "check_for_updates": True}),
        "display": MappingProxyType(
            {
                "high_tone_color": "#d66796",
                "low_tone_color": "#708bd4",
                "outline_width": 2.5,
                "corner_radius": 6.0,
                "padding": 10.0,
                "font_scale": 1.0,
            }
        ),
        "frequency": MappingProxyType({"rules": (), "overwrite": False}),
        "audio": MappingProxyType(
            {
                "enabled": True,
                "endpoint": None,
                "executable": None,
                "port": 10101,
                "device": "cpu",
                "threads": 0,
                "timeout": 180,
                "cache_mib": 512,
                "profiles": None,
                "word_profile": None,
                "sentence_profile": None,
            }
        ),
        "appearance": MappingProxyType({"theme": "inherit"}),
    }
)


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
class FrequencyRule:
    collection: str
    model: str
    name: str
    schema: str
    source: str
    targets: tuple[str, ...]
    prefix: str | None
    deck: str | None = None
    reading: str | None = None
    pos: str | None = None

    @property
    def key(self) -> str:
        return f"{self.deck}:{self.model}"

    @property
    def hints(self) -> tuple[str, ...]:
        return tuple(field for field in (self.reading, self.pos) if field)

    def to_mapping(self) -> dict[str, Any]:
        data = asdict(self)
        for key in ("deck", "reading", "pos"):
            if data[key] is None:
                del data[key]
        data["targets"] = list(self.targets)
        return data


@dataclass(frozen=True, slots=True)
class FrequencyConfig:
    rules: tuple[FrequencyRule, ...] = ()
    overwrite: bool = False


def _valid_rule_targets(
    fields: list[Any], prefix: Any, hints: tuple[Any, ...], source: Any
) -> bool:
    if (not fields and prefix is None) or len(set(fields)) != len(fields) or source in fields:
        return False
    return all(v is None or (isinstance(v, str) and v.strip() and v not in fields) for v in hints)


def _valid_deck(value: object) -> bool:
    return (
        isinstance(value, str)
        and re.fullmatch(r"[1-9]\d{0,18}", value, re.ASCII) is not None
        and int(value) <= 2**63 - 1
    )


def _rule(raw: Any) -> FrequencyRule:
    invalid = ConfigValueError(
        "Проверьте тип заметки, поля и префикс тега.", parameter=FREQUENCY_RULES
    )
    if not isinstance(raw, dict):
        raise invalid
    raw = raw.copy()
    raw.pop("context", None)
    names = set(FrequencyRule.__dataclass_fields__)
    unknown = sorted(set(raw) - names, key=_safe_text)
    if unknown:
        raise ConfigUnknownKeyError(
            _UNKNOWN_KEY_MESSAGE, parameter=f"{FREQUENCY_RULES}.{_safe_text(unknown[0])}"
        )
    if set(raw) | {"deck", "pos", "reading"} != names:
        raise invalid
    deck = raw.get("deck")
    if deck is not None and not _valid_deck(deck):
        raise invalid
    hints = raw.get("reading"), raw.get("pos")
    fields = raw["targets"]
    if not isinstance(fields, list) or any(not isinstance(v, str) or not v.strip() for v in fields):
        raise invalid
    for key in ("collection", "model", "name", "schema", "source"):
        if not isinstance(raw[key], str) or not raw[key].strip():
            raise invalid
    prefix = raw["prefix"]
    if prefix is not None and not _tag_prefix(prefix):
        raise invalid
    if not _valid_rule_targets(fields, prefix, hints, raw["source"]):
        raise invalid
    return FrequencyRule(
        raw["collection"],
        raw["model"],
        raw["name"],
        raw["schema"],
        raw["source"],
        tuple(fields),
        raw["prefix"],
        deck,
        *hints,
    )


def _tag_prefix(value: object) -> bool:
    if not isinstance(value, str):
        return False
    return all(
        segment
        and ":" not in segment
        and segment.isprintable()
        and not any(char.isspace() for char in segment)
        for segment in value.split("::")
    )


def _frequency(data: Mapping[str, Any]) -> FrequencyConfig:
    rows = data["rules"]
    if not isinstance(rows, (list, tuple)):
        raise ConfigValueError("Ожидался список правил.", parameter=FREQUENCY_RULES)
    rules = tuple(map(_rule, rows))
    if len({(r.collection, r.deck, r.model) for r in rules}) != len(rules):
        raise ConfigValueError("Правило для типа заметки уже есть.", parameter=FREQUENCY_RULES)
    return FrequencyConfig(rules, _bool(data["overwrite"], "frequency.overwrite"))


@dataclass(frozen=True, slots=True)
class AudioConfig:
    endpoint: str | None
    executable: str | None
    port: int
    device: str
    threads: int
    timeout: int
    profiles: dict[str, Profile] | None = None
    word_profile: str | None = None
    sentence_profile: str | None = None
    cache_mib: int = 512
    enabled: bool = True

    def to_mapping(self) -> dict[str, Any]:
        data = asdict(self)
        for profile in (data["profiles"] or {}).values():
            profile["eq"] = list(profile["eq"])
        return data

    def profile(self, mode: str, name: str | None = None) -> Profile:
        if mode not in ("word", "sentence"):
            raise ValueError("Укажите режим word или sentence")
        if name is None:
            name = self.word_profile if mode == "word" else self.sentence_profile
        if name is None:
            return Profile()
        if not isinstance(name, str) or name not in (self.profiles or {}):
            raise ValueError("Нет такого профиля озвучивания")
        return (self.profiles or {})[name]


def _profiles(raw: Any) -> dict[str, Profile] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not all(isinstance(k, str) and k.strip() for k in raw):
        raise ValueError("Ожидается объект с непустыми именами профилей")
    result = {}
    for name, values in raw.items():
        path = f"audio.profiles.{name}"
        _reject_unknown_fields(values, _PROFILE_FIELDS, path)
        if isinstance(values, dict):
            _reject_unknown_fields(
                values.get("compressor"), _COMPRESSOR_FIELDS, f"{path}.compressor"
            )
            bands = values.get("eq")
            if isinstance(bands, (list, tuple)):
                for index, band in enumerate(bands):
                    _reject_unknown_fields(band, _BAND_FIELDS, f"{path}.eq[{index}]")
        result[name] = Profile().updated(values)
    return result


def _reject_unknown_fields(value: Any, allowed: frozenset[str], parameter: str) -> None:
    if not isinstance(value, dict):
        return
    unknown = sorted((key for key in value if key not in allowed), key=_safe_text)
    if unknown:
        raise ConfigUnknownKeyError(
            _UNKNOWN_KEY_MESSAGE, parameter=f"{parameter}.{_safe_text(unknown[0])}"
        )


def _audio(data: Mapping[str, Any]) -> AudioConfig:
    for key, (low, high) in AUDIO_RANGES.items():
        value = data[key]
        if type(value) is not int or not low <= value <= high:
            raise ConfigValueError(
                f"ожидается целое число от {low} до {high}", parameter=f"audio.{key}"
            )
    if data["device"] not in ("cpu", "gpu"):
        raise ConfigValueError("ожидается cpu или gpu", parameter="audio.device")
    _bool(data["enabled"], "audio.enabled")
    endpoint = _endpoint(data["endpoint"])
    _data_dir(data["executable"], "audio.executable")
    try:
        profiles = _profiles(data["profiles"])
    except ValueError as exc:
        raise ConfigValueError(str(exc), parameter="audio.profiles") from exc
    result = AudioConfig(**{**data, "endpoint": endpoint, "profiles": profiles})
    for key, mode in (("word_profile", "word"), ("sentence_profile", "sentence")):
        try:
            result.profile(mode, getattr(result, key))
        except ValueError as exc:
            raise ConfigValueError(str(exc), parameter=f"audio.{key}") from exc
    return result


def _endpoint(value: Any) -> str | None:
    if value is None:
        return None
    try:
        if not isinstance(value, str) or not re.fullmatch(
            r"https?://[a-z0-9.\[\]:-]+", value, re.IGNORECASE
        ):
            raise ValueError
        url = urlsplit(value)
        host = url.hostname
        if not host or url.port == 0 or value.endswith(":"):
            raise ValueError
    except ValueError as exc:
        raise ConfigValueError(
            "ожидается адрес http(s)://хост[:порт]", parameter="audio.endpoint"
        ) from exc
    if url.scheme == "http" and not _loopback(host):
        raise ConfigValueError("для адреса вне loopback нужен HTTPS", parameter="audio.endpoint")
    return value


def _loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return canonical_ip_address(host).is_loopback
    except ValueError:
        return False


def canonical_ip_address(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Единое представление адреса: IPv4-mapped IPv6 сводится к IPv4."""
    address = ipaddress.ip_address(host)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


@dataclass(frozen=True, slots=True)
class Config:
    """Полная конфигурация.

    Валидность гарантируется на границе ``from_mapping()``: именно она проверяет данные и
    возвращает модель. Прямое конструирование и ``dataclasses.replace()`` проверку не
    выполняют, поэтому собранная в обход модели конфигурация отклоняется при сохранении.
    """

    schema_version: int
    pitch_accent: PitchAccentConfig
    dictionaries: DictionariesConfig
    display: DisplayConfig
    appearance: AppearanceConfig
    frequency: FrequencyConfig = FrequencyConfig()
    audio: AudioConfig = AudioConfig(**DEFAULT_MAPPING["audio"])

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], *, source: str = "<memory>") -> Config:
        """Собрать конфигурацию: версия схемы, значения по умолчанию, переопределения, проверка."""
        if not isinstance(data, Mapping):
            raise ConfigValueError(
                Message(
                    "корневое значение источника {source} должно быть объектом", {"source": source}
                )
            )
        # Версия проверяется первой: файл чужой схемы почти наверняка несёт новые ключи.
        version = _schema_version(data)
        merged = _merge(DEFAULT_MAPPING, data)
        _reject_unknown(merged, DEFAULT_MAPPING, prefix="")

        pitch_accent = _section(merged, "pitch_accent")
        dictionaries = _section(merged, "dictionaries")
        display = _section(merged, "display")
        appearance = _section(merged, "appearance")

        return cls(
            schema_version=version,
            audio=_audio(_section(merged, "audio")),
            frequency=_frequency(_section(merged, "frequency")),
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
                outline_width=_number(
                    display["outline_width"],
                    "display.outline_width",
                    *DISPLAY_RANGES["outline_width"],
                ),
                corner_radius=_number(
                    display["corner_radius"],
                    "display.corner_radius",
                    *DISPLAY_RANGES["corner_radius"],
                ),
                padding=_number(display["padding"], "display.padding", *DISPLAY_RANGES["padding"]),
                font_scale=_number(
                    display["font_scale"], "display.font_scale", *DISPLAY_RANGES["font_scale"]
                ),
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
            "audio": self.audio.to_mapping(),
            "appearance": {"theme": self.appearance.theme},
            "frequency": {
                "rules": [r.to_mapping() for r in self.frequency.rules],
                "overwrite": self.frequency.overwrite,
            },
        }


def default_config() -> Config:
    """Конфигурация из встроенных значений по умолчанию."""
    return Config.from_mapping({})


def load_config_file(
    path: Path, *, overrides: Mapping[str, Any] | None = None, explicit: set[str] | None = None
) -> Config:
    """Прочитать конфигурацию из файла. Ничего не создаёт и не изменяет.

    ``overrides`` — значения с более высоким приоритетом, чем файл (явные флаги CLI).
    Они накладываются на данные файла до валидации, поэтому корректное переопределение
    исправляет некорректное значение нижнего приоритета, как и обещает порядок применения.
    """
    try:
        # Размер проверяется до чтения: гигантский файл не должен исчерпывать память.
        size = path.stat().st_size
    except FileNotFoundError as error:
        raise ConfigFileNotFoundError("файл конфигурации не найден", parameter=str(path)) from error
    except OSError as error:
        raise ConfigFileError(
            f"файл конфигурации не читается ({error})",
            kind="file_unreadable",
            parameter=str(path),
        ) from error
    if size > MAX_CONFIG_BYTES:
        raise ConfigFileError(
            f"файл конфигурации больше {MAX_CONFIG_BYTES} байт",
            kind="invalid_json",
            parameter=str(path),
        )

    try:
        # utf-8-sig: файл, сохранённый «Блокнотом» с BOM, остаётся читаемым.
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as error:
        raise ConfigFileNotFoundError("файл конфигурации не найден", parameter=str(path)) from error
    except UnicodeDecodeError as error:
        # Файл доступен, но его байты — не UTF-8: некорректное содержимое, а не отказ доступа.
        raise ConfigFileError(
            f"файл конфигурации содержит некорректный JSON ({error})",
            kind="invalid_json",
            parameter=str(path),
        ) from error
    except OSError as error:
        raise ConfigFileError(
            f"файл конфигурации не читается ({error})",
            kind="file_unreadable",
            parameter=str(path),
        ) from error

    try:
        data = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except _DuplicateKeyError as error:
        # Повторяющееся имя ключа неоднозначно: последнее значение молча вытеснило бы
        # предыдущее ещё до валидации, поэтому файл отклоняется целиком.
        raise ConfigFileError(
            f"файл конфигурации содержит повторяющийся ключ: {error.key}",
            kind="invalid_json",
            parameter=str(path),
        ) from error
    except (ValueError, RecursionError) as error:
        # ValueError шире JSONDecodeError: предел длины целого в CPython срабатывает
        # уже после разбора; RecursionError означает чрезмерную вложенность; NaN и Infinity
        # отвергает parse_constant. Всё это относится к разбору файла.
        raise ConfigFileError(
            f"файл конфигурации содержит некорректный JSON ({error})",
            kind="invalid_json",
            parameter=str(path),
        ) from error

    if not isinstance(data, dict):
        raise ConfigValueError(
            "корневое значение файла должно быть JSON-объектом", parameter=str(path)
        )
    if explicit is not None:
        explicit.update(
            f"{group}.{key}"
            for group, values in data.items()
            if isinstance(values, dict)
            for key in values
        )
    if overrides is not None:
        data = _merge(data, overrides)
    return Config.from_mapping(data, source=str(path))


def save_config_file(path: Path, config: Config) -> None:
    """Атомарно записать конфигурацию: временный файл в том же каталоге, затем замена."""
    # Повторная валидация отсекает некорректную модель до любых операций с файлом.
    # Обращение к секциям повреждённой модели падает раньше проверки, поэтому и этот
    # отказ приводится к документированной иерархии, а не выходит как AttributeError.
    try:
        payload = Config.from_mapping(config.to_mapping()).to_mapping()
    except (AttributeError, TypeError) as error:
        raise ConfigValueError(f"модель конфигурации повреждена ({error})") from error
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    # Символическая ссылка не заменяется сама: иначе её цель осталась бы со старыми
    # настройками, а настроенный путь превратился бы в обычный файл.
    if path.is_symlink():
        path = path.resolve()
    target_mode = _existing_mode(path)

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
        # mkstemp создаёт файл с правами 0600; режим существующего файла сохраняется,
        # иначе группа или другие процессы потеряли бы доступ к конфигурации.
        if target_mode is not None:
            Path(temp_path).chmod(target_mode)
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            # Дескриптор передан потоку: закрывать его вручную больше не нужно.
            handle = None
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        Path(temp_path).replace(path)
        temp_path = None
        _sync_directory(parent)
    except (OSError, ValueError) as error:
        raise ConfigFileError(
            f"не удалось сохранить конфигурацию ({error})",
            kind="file_unreadable",
            parameter=str(path),
        ) from error
    finally:
        _release_temp_file(handle, temp_path)


def _existing_mode(path: Path) -> int | None:
    """Режим прав существующего файла; None — сохранять чужой режим нечего или нельзя."""
    if os.name != "posix":
        # В Windows os.chmod меняет только признак «только чтение»: копировать его
        # в временный файл значило бы сломать собственную замену.
        return None
    try:
        return stat.S_IMODE(path.stat().st_mode)
    except OSError:
        return None


def _sync_directory(directory: Path) -> None:
    """Синхронизировать запись каталога: без этого успешная замена теряется при сбое."""
    if os.name != "posix":
        # Каталог Windows не открывается дескриптором для fsync.
        return
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _release_temp_file(handle: int | None, temp_path: str | None) -> None:
    """Освободить дескриптор и временный файл, не скрывая первичную причину отказа."""
    failures: list[str] = []
    if handle is not None:
        # fdopen не состоялся — дескриптор остался наш, иначе файл не удалить.
        try:
            os.close(handle)
        except OSError as error:
            failures.append(f"дескриптор не закрыт ({error})")
    if temp_path is not None:
        # Удаление выполняется независимо от исхода закрытия дескриптора.
        try:
            Path(temp_path).unlink(missing_ok=True)
        except OSError as error:
            failures.append(f"временный файл не удалён ({error})")
    primary = sys.exc_info()[1]
    if failures and primary is not None:
        # Примечание сохраняет диагностику очистки, не подменяя исходное исключение.
        primary.add_note("отказ очистки: " + "; ".join(failures))


class _DuplicateKeyError(ValueError):
    """Повторяющееся имя ключа в JSON-объекте."""

    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def _reject_json_constant(name: str) -> Any:
    """Отклонить NaN и Infinity: в JSON таких констант нет, и разбор файла уже неверен."""
    raise ValueError(f"недопустимая константа JSON {name}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Собрать объект, отклоняя повторяющиеся имена ключей на любом уровне."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKeyError(key)
        result[key] = value
    return result


def _merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Рекурсивно наложить переопределения на базовые значения."""
    # Копия нужна, чтобы вложенные словари не разделялись между вызовами.
    result: dict[str, Any] = {
        key: _merge(value, {}) if isinstance(value, Mapping) else value
        for key, value in base.items()
    }
    for key, value in override.items():
        current = result.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            result[key] = _merge(current, value)
        else:
            result[key] = value
    return result


def _reject_unknown(section: Mapping[str, Any], schema: Mapping[str, Any], *, prefix: str) -> None:
    """Неизвестный ключ на любом уровне — ошибка валидации."""
    # key=_safe_text: ключи могут быть любого типа, и предельно большое целое не должно
    # подменять типизированный отказ несовместимым ValueError при переводе в строку.
    unknown = sorted(set(section) - set(schema), key=_safe_text)
    if unknown:
        key = _safe_text(unknown[0])
        raise ConfigUnknownKeyError(
            _UNKNOWN_KEY_MESSAGE, parameter=f"{prefix}.{key}" if prefix else key
        )
    # Обход вложенных секций: владелец допустимых ключей у каждого уровня — сама схема,
    # поэтому её ключи всегда строки и перевода с защитой не требуют.
    for key, allowed in schema.items():
        value = section.get(key)
        if isinstance(allowed, Mapping) and isinstance(value, Mapping):
            _reject_unknown(value, allowed, prefix=f"{prefix}.{key}" if prefix else key)


def _schema_version(data: Mapping[str, Any]) -> int:
    """Прочитать и проверить версию схемы до слияния и проверки ключей."""
    if "schema_version" not in data:
        return SCHEMA_VERSION
    version = data["schema_version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConfigValueError("версия схемы должна быть целым числом", parameter="schema_version")
    if version != SCHEMA_VERSION:
        raise ConfigSchemaVersionError(
            Message(
                "версия схемы {actual} не поддерживается, ожидается {expected}",
                {"actual": _safe_text(version), "expected": SCHEMA_VERSION},
            ),
            parameter="schema_version",
        )
    return version


def _safe_text(value: object) -> str:
    """Текст значения для диагностики: предельно большое целое не переводится в строку."""
    try:
        return str(value)
    except ValueError:
        # Предел CPython на перевод целого в строку не должен подменять типизированный
        # отказ несовместимым ValueError: значение просто не показывается целиком.
        return "с непредставимым значением"


def _section(data: Mapping[str, Any], name: str) -> Mapping[str, Any]:
    value = data[name]
    if not isinstance(value, Mapping):
        raise ConfigValueError("секция должна быть объектом", parameter=name)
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
            Message(
                "значение должно быть в диапазоне от {low} до {high}", {"low": low, "high": high}
            ),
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


def _data_dir(value: Any, parameter: str = "dictionaries.data_dir") -> str | None:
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
    "AudioConfig",
    "Config",
    "DictionariesConfig",
    "DisplayConfig",
    "PitchAccentConfig",
    "default_config",
    "load_config_file",
    "save_config_file",
]
