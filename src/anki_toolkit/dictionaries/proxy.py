"""Системные и окружные прокси для словарного HTTPS-транспорта."""

import os
import sys
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal
from urllib.parse import unquote, urlsplit

from .model import DictionaryError, ErrorKind

type ProxyScheme = Literal["http", "socks5"]


@dataclass(frozen=True, slots=True)
class Proxy:
    scheme: ProxyScheme
    host: str
    port: int
    username: str | None = None
    password: str | None = None


def _invalid() -> DictionaryError:
    return DictionaryError(ErrorKind.NETWORK, "Некорректные настройки прокси.")


def _unsupported() -> DictionaryError:
    return DictionaryError(ErrorKind.NETWORK, "Прокси этого типа не поддерживается.")


def _environment(environment: Mapping[str, str] | None = None) -> dict[str, str]:
    """Переменные окружения по правилам urllib: нижний регистр важнее, HTTP_PROXY не для CGI."""
    values = os.environ if environment is None else environment
    proxies: dict[str, str] = {}
    for name, value in values.items():
        if len(name) > 6 and name.lower().endswith("_proxy") and value:
            proxies[name[:-6].lower()] = value
    if "REQUEST_METHOD" in values:
        proxies.pop("http", None)
    for name, value in values.items():
        if len(name) > 6 and name.endswith("_proxy"):
            key = name[:-6].lower()
            if value:
                proxies[key] = value
            else:
                proxies.pop(key, None)
    return proxies


def _system_proxies() -> dict[str, str]:
    """Прокси операционной системы без переменных окружения (Windows/macOS)."""
    if sys.platform not in {"win32", "darwin"}:
        return {}
    environment = _environment()
    return {
        key: value
        for key, value in urllib.request.getproxies().items()
        if key not in environment and value
    }


def _system() -> dict[str, str]:
    return _system_proxies()


def _system_bypass(host: str) -> bool:
    """Системный список исключений только при отсутствии NO_PROXY в окружении."""
    try:
        return bool(urllib.request.proxy_bypass(host))
    except (OSError, ValueError):
        return False


def _split_host_port(item: str) -> tuple[str, int | None]:
    if item.startswith("["):
        closing = item.find("]")
        if closing == -1:
            return item, None
        host = item[1:closing]
        rest = item[closing + 1 :]
        if not rest:
            return host, None
        if rest.startswith(":") and rest[1:].isdigit():
            return host, int(rest[1:])
        return item, None
    if item.count(":") == 1:
        host, port = item.split(":", 1)
        if port.isdigit():
            return host, int(port)
    return item, None


def _bypass(host: str, port: int, value: str) -> bool:
    """Сопоставление NO_PROXY: регистр, ведущая точка, порт, IPv6 в скобках и «*»."""
    name = host.lower().rstrip(".")
    for raw in value.split(","):
        item = raw.strip().lower()
        if not item:
            continue
        if item == "*":
            return True
        candidate, expected_port = _split_host_port(item)
        if expected_port is not None and expected_port != port:
            continue
        candidate = candidate.removeprefix("*.").lstrip(".")
        if not candidate or candidate == "<local>":
            continue
        candidate = candidate.rstrip(".")
        if name == candidate or name.endswith("." + candidate):
            return True
    return False


def _proxy_host(hostname: str | None) -> str:
    if not hostname:
        raise _invalid()
    try:
        host = hostname.encode("idna").decode("ascii").removesuffix(".")
    except UnicodeError:
        raise _invalid() from None
    if not host:
        raise _invalid()
    return host


def _proxy_port(port: int | None, scheme: ProxyScheme) -> int:
    if port == 0:
        raise _invalid()
    if port is not None:
        return port
    return 1080 if scheme == "socks5" else 80


def _proxy_credentials(
    username: str | None, password: str | None, scheme: ProxyScheme
) -> tuple[str | None, str | None]:
    if username is not None:
        username = unquote(username)
        password = "" if password is None else unquote(password)
    elif password is not None:
        raise _invalid()
    if scheme == "socks5" and (
        (username is not None and len(username.encode("utf-8")) > 255)
        or (password is not None and len(password.encode("utf-8")) > 255)
    ):
        raise _invalid()
    return username, password


def _parse(raw: str) -> Proxy:
    text = raw.strip()
    if not text:
        raise _invalid()
    try:
        parsed = urlsplit(text if "://" in text else "//" + text)
        scheme = (parsed.scheme or "http").lower()
        hostname = parsed.hostname
        port = parsed.port
        username = parsed.username
        password = parsed.password
        path, query, fragment = parsed.path, parsed.query, parsed.fragment
    except ValueError:
        # Исходная строка прокси может содержать пароль: её не помещаем в причину.
        raise _invalid() from None
    if scheme == "socks5h":
        raise DictionaryError(
            ErrorKind.NETWORK, "Прокси с удалённым разрешением DNS не поддерживается."
        )
    if scheme not in {"http", "socks5"}:
        raise _unsupported()
    if path not in {"", "/"} or query or fragment:
        raise _invalid()
    proxy_scheme: ProxyScheme = "socks5" if scheme == "socks5" else "http"
    host = _proxy_host(hostname)
    username, password = _proxy_credentials(username, password, proxy_scheme)
    return Proxy(proxy_scheme, host, _proxy_port(port, proxy_scheme), username, password)


def select(host: str, port: int) -> Proxy | None:
    """Выбрать прокси для HTTPS-назначения или вернуть None для прямого соединения.

    Приоритет: HTTPS_PROXY, затем ALL_PROXY из окружения; иначе системный HTTPS-прокси.
    HTTP_PROXY для HTTPS не применяется. NO_PROXY из окружения важнее системных
    исключений; без него действует системный bypass (Windows ProxyOverride, macOS).
    """
    environment = _environment()
    raw = environment.get("https") or environment.get("all")
    if raw is None:
        raw = _system().get("https")
    if not raw:
        return None
    no_proxy = environment.get("no")
    bypass = _bypass(host, port, no_proxy) if no_proxy is not None else _system_bypass(host)
    if bypass:
        return None
    return _parse(raw)
