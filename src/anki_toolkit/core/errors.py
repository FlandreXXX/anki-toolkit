"""Иерархия ошибок конфигурации: машинный код и имя параметра."""

from typing import Any


class ConfigError(Exception):
    """Базовая ошибка конфигурации."""

    kind: str = "config_error"

    def __init__(self, message: str, *, parameter: str | None = None) -> None:
        self.message = message
        self.parameter = parameter
        text = f"{parameter}: {message}" if parameter else message
        super().__init__(text)

    def to_json(self) -> dict[str, Any]:
        """Представление для JSON-режима CLI: параметр отдельно от текста."""
        return {"kind": self.kind, "parameter": self.parameter, "message": self.message}


class ConfigFileNotFoundError(ConfigError):
    """Файл конфигурации не существует."""

    kind: str = "file_not_found"


class ConfigFileError(ConfigError):
    """Файл нельзя прочитать или в нём некорректный JSON; вид задаётся явно."""

    def __init__(self, message: str, *, kind: str, parameter: str | None = None) -> None:
        super().__init__(message, parameter=parameter)
        self.kind = kind


class ConfigSchemaVersionError(ConfigError):
    """Версия схемы не поддерживается."""

    kind: str = "schema_version_unsupported"


class ConfigUnknownKeyError(ConfigError):
    """Неизвестный ключ в конфигурации."""

    kind: str = "unknown_key"


class ConfigValueError(ConfigError):
    """Неверное значение параметра."""

    kind: str = "invalid_value"
