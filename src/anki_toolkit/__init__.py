"""Публичный интерфейс пакета: версия и ключевые имена конфигурации."""

from anki_toolkit._version import __version__
from anki_toolkit.core.config import (
    SCHEMA_VERSION,
    AppearanceConfig,
    Config,
    DictionariesConfig,
    DisplayConfig,
    PitchAccentConfig,
    default_config,
    load_config_file,
    save_config_file,
)
from anki_toolkit.core.errors import (
    ConfigError,
    ConfigFileError,
    ConfigFileNotFoundError,
    ConfigSchemaVersionError,
    ConfigUnknownKeyError,
    ConfigValueError,
)

__all__ = [
    "SCHEMA_VERSION",
    "AppearanceConfig",
    "Config",
    "ConfigError",
    "ConfigFileError",
    "ConfigFileNotFoundError",
    "ConfigSchemaVersionError",
    "ConfigUnknownKeyError",
    "ConfigValueError",
    "DictionariesConfig",
    "DisplayConfig",
    "PitchAccentConfig",
    "__version__",
    "default_config",
    "load_config_file",
    "save_config_file",
]
