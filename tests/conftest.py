"""Изоляция сетевых тестов от прокси-настроек машины запуска."""

import pytest

from anki_toolkit.dictionaries import proxy

_PROXY_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


@pytest.fixture(autouse=True)
def _isolate_host_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(proxy, "_windows_settings", proxy._Settings)
    monkeypatch.setattr(proxy, "_mac_settings", lambda *_: "<dictionary> {}")
