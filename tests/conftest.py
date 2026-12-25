"""Изоляция сетевых тестов от прокси-настроек машины запуска."""

import os
from collections.abc import Iterator, Mapping
from threading import BoundedSemaphore

import pytest

from anki_toolkit.dictionaries import archive as archive_module
from anki_toolkit.dictionaries import proxy

_PROXY_VARIABLES = frozenset({"http_proxy", "https_proxy", "all_proxy", "no_proxy"})
_ORIGINAL_RUN_LIMITED = proxy._run_limited


def _proxy_environment_names(environment: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(name for name in environment if name.casefold() in _PROXY_VARIABLES)


def _mac_settings(command, deadline, operation):
    if command == ["/usr/sbin/scutil", "-d", "--proxy"]:
        return "<dictionary> {}"
    return _ORIGINAL_RUN_LIMITED(command, deadline, operation)


@pytest.fixture(autouse=True)
def _isolate_host_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _proxy_environment_names(os.environ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(proxy, "_windows_settings", proxy._Settings)
    monkeypatch.setattr(proxy, "_run_limited", _mac_settings)
    monkeypatch.setattr(proxy, "_SETTINGS_SLOTS", BoundedSemaphore(4))


@pytest.fixture(autouse=True)
def _isolate_archive_validators() -> Iterator[None]:
    archive_module._bank_row.cache_clear()
    yield
    archive_module._bank_row.cache_clear()
