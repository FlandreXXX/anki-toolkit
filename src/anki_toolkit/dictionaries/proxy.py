"""Системные и окружные прокси для словарного HTTPS-транспорта."""

import ctypes
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from ipaddress import ip_address, ip_network
from typing import Literal
from urllib.parse import unquote, urlsplit

from .model import DictionaryError, ErrorKind

_LOCAL = "<local>"

type ProxyScheme = Literal["http", "socks5"]


@dataclass(frozen=True, slots=True)
class Proxy:
    scheme: ProxyScheme
    host: str
    port: int
    username: str | None = field(default=None, repr=False)
    password: str | None = field(default=None, repr=False)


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


@dataclass(frozen=True, slots=True)
class _Settings:
    https: str | None = field(default=None, repr=False)
    exceptions: tuple[str, ...] = ()
    automatic: bool = False


def _windows_settings() -> _Settings:
    if sys.platform != "win32":
        return _Settings()

    class Config(ctypes.Structure):
        _fields_ = [
            ("detect", ctypes.c_int),
            ("pac", ctypes.c_void_p),
            ("proxy", ctypes.c_void_p),
            ("bypass", ctypes.c_void_p),
        ]

    config = Config()
    winhttp = ctypes.WinDLL("winhttp", use_last_error=True)
    if not winhttp.WinHttpGetIEProxyConfigForCurrentUser(ctypes.byref(config)):
        code = ctypes.get_last_error()
        if code == 2:  # ERROR_FILE_NOT_FOUND: параметры ещё не задавались.
            return _Settings()
        raise OSError(code)
    try:
        raw = ctypes.wstring_at(config.proxy) if config.proxy else ""
        bypass = ctypes.wstring_at(config.bypass) if config.bypass else ""
        return _windows_policy(raw, bypass, bool(config.detect or config.pac))
    finally:
        for pointer in (config.pac, config.proxy, config.bypass):
            if pointer:
                ctypes.windll.kernel32.GlobalFree(ctypes.c_void_p(pointer))


def _windows_policy(raw: str, bypass: str, automatic: bool) -> _Settings:
    route = raw or None
    if "=" in raw and "://" not in raw.split("=", 1)[0]:
        routes = {}
        for part in raw.split(";"):
            name, _, value = part.partition("=")
            routes[name.strip().lower()] = value.strip()
        route = routes.get("https")
        if route is None and "socks" in routes:
            automatic = True  # Версия SOCKS в системной настройке не указана.
    return _Settings(route, tuple(bypass.split(";")), automatic)


def _mac_policy(output: str) -> _Settings:
    values = {}
    exceptions = []
    for line in output.splitlines():
        key, sep, value = line.strip().partition(" : ")
        if sep:
            if key.isdecimal():
                exceptions.append(value)
            else:
                values[key] = value
    if "<dictionary>" not in output:
        raise ValueError
    if values.get("ExcludeSimpleHostnames") == "1":
        exceptions.append(_LOCAL)
    route = None
    if values.get("HTTPSEnable") == "1":
        host = values.get("HTTPSProxy", "")
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        route = f"{host}:{values.get('HTTPSPort', '80')}"
    automatic = any(
        values.get(key) == "1" for key in ("ProxyAutoConfigEnable", "ProxyAutoDiscoveryEnable")
    )
    return _Settings(
        route, tuple(exceptions), automatic or (route is None and values.get("SOCKSEnable") == "1")
    )


def _settings() -> _Settings:
    if sys.platform == "darwin":
        return _mac_policy(_mac_settings())
    return _windows_settings()


def _mac_settings() -> str:
    return subprocess.check_output(
        ["/usr/sbin/scutil", "--proxy"], text=True, timeout=1, stderr=subprocess.DEVNULL
    )


def _in_subnet(host: str, pattern: str) -> bool:
    try:
        return ip_address(host) in ip_network(pattern, strict=False)
    except ValueError:
        return False


def _system_bypass(host: str, port: int, exceptions: tuple[str, ...]) -> bool:
    name = host.lower().rstrip(".")
    for item in exceptions:
        pattern, expected = _split_host_port(item.strip().lower())
        if expected is not None and expected != port:
            continue
        if pattern == _LOCAL and "." not in name and ":" not in name:
            return True
        if "/" in pattern and _in_subnet(name, pattern):
            return True
        if pattern and fnmatchcase(name, pattern.rstrip(".")):
            return True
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
        if not candidate or candidate == _LOCAL:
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
    if not host or "%" in host:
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
        (username is not None and not 1 <= len(username.encode("utf-8")) <= 255)
        or (password is not None and not 1 <= len(password.encode("utf-8")) <= 255)
    ):
        raise _invalid()
    return username, password


def _parse(raw: str) -> Proxy:
    text = raw.strip()
    if not text or any(c.isspace() or not c.isprintable() for c in text):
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
    if path not in {"", "/"} or query or fragment or parsed.netloc.endswith(":") or "\\" in text:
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
    no_proxy = environment.get("no")
    try:
        if no_proxy and _bypass(host, port, no_proxy):
            return None
        if raw is None or not no_proxy:
            settings = _settings()
            if not no_proxy and _system_bypass(host, port, settings.exceptions):
                return None
            if raw is None:
                if settings.automatic:
                    raise _unsupported()
                raw = settings.https
    except (OSError, ValueError, subprocess.SubprocessError):
        raise DictionaryError(
            ErrorKind.NETWORK, "Не удалось определить настройки прокси."
        ) from None
    return _parse(raw) if raw is not None else None
