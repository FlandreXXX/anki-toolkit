"""Системные и окружные прокси для словарного HTTPS-транспорта."""

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from ipaddress import ip_address, ip_network
from pathlib import Path
from threading import BoundedSemaphore, Lock
from typing import Literal
from urllib.parse import unquote, urlsplit

from .model import DictionaryError, ErrorKind, Operation
from .processes import POLL as _POLL
from .processes import reap as _reap_processes
from .processes import stop as _stop

_LOCAL = "<local>"
_SETTINGS_TIMEOUT = 8.0
_MAC_SECTIONS = frozenset({"__SCOPED__", "__SERVICES__", "__SUPPLEMENTAL__"})
_MAC_KEYS = frozenset(
    {
        "HTTPSEnable",
        "HTTPSProxy",
        "HTTPSPort",
        "ProxyAutoConfigEnable",
        "ProxyAutoDiscoveryEnable",
        "SOCKSEnable",
    }
)
_SETTINGS_SLOTS = BoundedSemaphore(4)
_PENDING: set[subprocess.Popen[str]] = set()
_PENDING_LOCK = Lock()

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
    pac: bool = False
    wpad: bool = False
    socks: bool = False
    detect_wpad: bool = False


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
        return _windows_policy(raw, bypass, detect=bool(config.detect), pac=bool(config.pac))
    finally:
        for pointer in (config.pac, config.proxy, config.bypass):
            if pointer:
                ctypes.windll.kernel32.GlobalFree(ctypes.c_void_p(pointer))


def _windows_policy(
    raw: str,
    bypass: str,
    *,
    detect: bool = False,
    pac: bool = False,
    wpad: bool = False,
) -> _Settings:
    route = raw or None
    socks = False
    if "=" in raw and "://" not in raw.split("=", 1)[0]:
        routes = {}
        for part in raw.split(";"):
            name, _, value = part.partition("=")
            routes[name.strip().lower()] = value.strip()
        route = routes.get("https")
        if route is None and "socks" in routes:
            socks = True  # Версия SOCKS в системной настройке не указана.
    detect_wpad = detect and not pac and route is None and not socks
    return _Settings(route, tuple(bypass.split(";")), pac, wpad and detect_wpad, socks, detect_wpad)


_WINDOWS_WPAD_QUERY = r"""
$source = @'
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
public static class ToolkitWinHttpWpad {
    [DllImport("winhttp", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool WinHttpDetectAutoProxyConfigUrl(uint flags, out IntPtr url);
    [DllImport("kernel32", SetLastError = true)]
    private static extern IntPtr GlobalFree(IntPtr memory);
    public static bool Detect() {
        IntPtr url = IntPtr.Zero;
        bool found = WinHttpDetectAutoProxyConfigUrl(3, out url);
        int error = Marshal.GetLastWin32Error();
        try {
            if (found) {
                if (url == IntPtr.Zero)
                    throw new InvalidOperationException("WinHTTP did not return a PAC URL.");
                return true;
            }
            if (error == 12180) return false;
            throw new Win32Exception(error);
        } finally {
            if (url != IntPtr.Zero) GlobalFree(url);
        }
    }
}
'@
Add-Type -TypeDefinition $source
[Console]::WriteLine([ToolkitWinHttpWpad]::Detect().ToString())
"""


def _windows_powershell() -> str:
    if sys.platform != "win32":
        raise OSError("Путь системного PowerShell доступен только в Windows.")
    folder = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder)):
        raise OSError(ctypes.get_last_error())
    return str(Path(folder.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def _windows_wpad(deadline: float, operation: Operation) -> bool:
    """Ограниченно проверить фактическую WPAD-политику через WinHTTP."""
    if sys.platform != "win32":
        return False
    output = _run_limited(
        [
            _windows_powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            _WINDOWS_WPAD_QUERY,
        ],
        deadline,
        operation,
    ).strip()
    if output == "True":
        return True
    if output == "False":
        return False
    raise OSError("Не удалось определить политику WPAD.")


def _mac_entries(output: str) -> Iterator[tuple[tuple[str, ...], str, str]]:
    stack = [""]
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if line.startswith("<dictionary>"):
            stack = [""]
            continue
        if line == "}":
            if len(stack) > 1:
                stack.pop()
            continue
        key, sep, value = line.partition(" : ")
        if not sep:
            continue
        value = value.strip()
        yield tuple(stack), key, value
        if value.endswith("{"):
            stack.append(key)


@dataclass(slots=True)
class _MacScope:
    values: dict[str, str] = field(default_factory=dict)
    exceptions: list[str] = field(default_factory=list)
    simple: bool = False


def _mac_route(settings: _Settings) -> tuple[str | None, bool, bool, bool]:
    return settings.https, settings.pac, settings.wpad, settings.socks


def _mac_policy(output: str, *, use_route: bool = True, use_bypass: bool = True) -> _Settings:
    if "<dictionary>" not in output:
        raise ValueError
    values, exceptions, scopes = _mac_scan(output)
    settings = _settings_from_mac(values, exceptions)
    _mac_validate_scopes(scopes, settings, use_route=use_route, use_bypass=use_bypass)
    return settings


def _mac_scan(output: str) -> tuple[dict[str, str], list[str], dict[tuple[str, str], _MacScope]]:
    values: dict[str, str] = {}
    exceptions: list[str] = []
    scopes: dict[tuple[str, str], _MacScope] = {}
    for path, key, value in _mac_entries(output):
        _mac_collect(path, key, value, values, exceptions, scopes)
    return values, exceptions, scopes


def _mac_collect(
    path: tuple[str, ...],
    key: str,
    value: str,
    values: dict[str, str],
    exceptions: list[str],
    scopes: dict[tuple[str, str], _MacScope],
) -> None:
    if path == ("",):
        if key not in _MAC_SECTIONS and not value.endswith("{"):
            values[key] = value
        return
    if path == ("", "ExceptionsList") and key.isdecimal():
        exceptions.append(value)
        return
    if path[0] == "" and len(path) > 1 and path[1] in _MAC_SECTIONS:
        _mac_collect_scope(path, key, value, scopes)


def _mac_collect_scope(
    path: tuple[str, ...],
    key: str,
    value: str,
    scopes: dict[tuple[str, str], _MacScope],
) -> None:
    section = path[1]
    if len(path) == 2:
        if value.endswith("{"):
            scopes.setdefault((section, key), _MacScope())
        return
    if len(path) not in (3, 4):
        return
    scope = scopes.setdefault((section, path[2]), _MacScope())
    if len(path) == 4:
        if path[3] == "ExceptionsList" and key.isdecimal():
            scope.exceptions.append(value)
        return
    if value.endswith("{"):
        return
    if key == "ExcludeSimpleHostnames":
        scope.simple = value == "1"
    elif key in _MAC_KEYS:
        scope.values[key] = value


def _mac_scope_settings(scope: _MacScope) -> _Settings:
    values = dict(scope.values)
    if scope.simple:
        values["ExcludeSimpleHostnames"] = "1"
    return _settings_from_mac(values, list(scope.exceptions))


def _mac_validate_scopes(
    scopes: dict[tuple[str, str], _MacScope],
    settings: _Settings,
    *,
    use_route: bool,
    use_bypass: bool,
) -> None:
    route = _mac_route(settings)
    bypass = frozenset(settings.exceptions)
    for scope in scopes.values():
        scoped = _mac_scope_settings(scope)
        if _mac_route(scoped) == (None, False, False, False):
            continue
        if use_route and _mac_route(scoped) != route:
            raise _unsupported()
        if use_bypass and frozenset(scoped.exceptions) != bypass:
            raise _unsupported()


def _settings_from_mac(values: dict[str, str], exceptions: list[str]) -> _Settings:
    if values.get("ExcludeSimpleHostnames") == "1":
        exceptions.append(_LOCAL)
    route = None
    if values.get("HTTPSEnable") == "1":
        host = values.get("HTTPSProxy", "")
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        route = f"{host}:{values.get('HTTPSPort', '80')}"
    pac = values.get("ProxyAutoConfigEnable") == "1"
    wpad = values.get("ProxyAutoDiscoveryEnable") == "1"
    socks = route is None and values.get("SOCKSEnable") == "1"
    return _Settings(route, tuple(exceptions), pac, wpad, socks)


def _settings(
    deadline: float,
    operation: Operation,
    *,
    use_route: bool = True,
    use_bypass: bool = True,
) -> _Settings:
    operation.check()
    if time.monotonic() >= deadline:
        raise TimeoutError
    if sys.platform == "darwin":
        settings = _mac_policy(
            _mac_settings(deadline, operation), use_route=use_route, use_bypass=use_bypass
        )
    else:
        settings = _windows_settings()
        if use_route and settings.detect_wpad:
            settings = replace(settings, wpad=_windows_wpad(deadline, operation))
    operation.check()
    if time.monotonic() >= deadline:
        raise TimeoutError
    return settings


def _mac_settings(deadline: float, operation: Operation) -> str:
    return _run_limited(["/usr/sbin/scutil", "-d", "--proxy"], deadline, operation)


def _run_limited(command: list[str], deadline: float, operation: Operation) -> str:
    _acquire_settings_slot(deadline, operation)
    release = True
    try:
        operation.check()
        if time.monotonic() >= deadline:
            raise TimeoutError
        with tempfile.TemporaryFile("w+") as output:
            process = subprocess.Popen(
                command,
                stdout=output,
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                while process.poll() is None:
                    operation.check()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    with suppress(subprocess.TimeoutExpired):
                        process.wait(timeout=min(remaining, _POLL))
                if process.returncode:
                    raise subprocess.CalledProcessError(process.returncode, command)
            finally:
                if process.returncode is None and not _stop(process):
                    with _PENDING_LOCK:
                        _PENDING.add(process)
                    release = False
            output.seek(0)
            return output.read()
    finally:
        if release:
            _SETTINGS_SLOTS.release()


def _acquire_settings_slot(deadline: float, operation: Operation) -> None:
    while True:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        _reap_settings()
        if _SETTINGS_SLOTS.acquire(timeout=min(remaining, _POLL)):
            return


def _reap_settings() -> None:
    for _ in _reap_processes(_PENDING, _PENDING_LOCK):
        _SETTINGS_SLOTS.release()


def _in_subnet(host: str, pattern: str) -> bool:
    try:
        return ip_address(host) in ip_network(pattern, strict=False)
    except ValueError:
        return False


def _same_ip(host: str, candidate: str) -> bool:
    try:
        return ip_address(host) == ip_address(candidate)
    except ValueError:
        return False


def _idna_name(value: str) -> str | None:
    try:
        return value.encode("idna").decode("ascii")
    except UnicodeError:
        return None


def _system_bypass_entry(name: str, port: int, item: str) -> bool:
    pattern, expected = _split_host_port(item.strip().lower())
    if expected is not None and expected != port:
        return False
    if pattern == _LOCAL and "." not in name and ":" not in name:
        return True
    if "/" in pattern and _in_subnet(name, pattern):
        return True
    if _same_ip(name, pattern):
        return True
    pattern = _idna_name(pattern)
    return pattern is not None and fnmatchcase(name, pattern.rstrip("."))


def _system_bypass(host: str, port: int, exceptions: tuple[str, ...]) -> bool:
    encoded_name = _idna_name(host)
    if encoded_name is None:
        return False
    name = encoded_name.lower().rstrip(".")
    return any(_system_bypass_entry(name, port, item) for item in exceptions)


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


def _bypass_entry(name: str, port: int, raw: str) -> bool:
    item = raw.strip().lower()
    if not item:
        return False
    if item == "*":
        return True
    candidate, expected_port = _split_host_port(item)
    if expected_port is not None and expected_port != port:
        return False
    candidate = candidate.removeprefix("*.").lstrip(".")
    if not candidate or candidate == _LOCAL:
        return False
    candidate = candidate.rstrip(".")
    if _same_ip(name, candidate):
        return True
    candidate = _idna_name(candidate)
    return candidate is not None and (name == candidate or name.endswith("." + candidate))


def _bypass(host: str, port: int, value: str) -> bool:
    """Сопоставление NO_PROXY: регистр, ведущая точка, порт, IPv6 в скобках и «*»."""
    encoded_name = _idna_name(host)
    if encoded_name is None:
        return False
    name = encoded_name.lower().rstrip(".")
    return any(_bypass_entry(name, port, raw) for raw in value.split(","))


def _proxy_host(hostname: str | None) -> str:
    if not hostname:
        raise _invalid()
    try:
        host = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise _invalid() from None
    if not host or host == "." or host.endswith("..") or "%" in host:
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


def _system_route(settings: _Settings) -> str | None:
    if settings.pac:
        raise _unsupported()
    if settings.https is not None:
        return settings.https
    if settings.wpad or settings.socks:
        raise _unsupported()
    return None


def _deadline(deadline: float | None) -> float:
    return time.monotonic() + _SETTINGS_TIMEOUT if deadline is None else deadline


def configured(
    *, deadline: float | None = None, operation: Operation | None = None
) -> Proxy | None:
    """Выбрать прокси без учёта исключений конкретного назначения."""
    operation = operation or Operation()
    deadline = _deadline(deadline)
    environment = _environment()
    raw = environment.get("https") or environment.get("all")
    try:
        if raw is None:
            raw = _system_route(_settings(deadline, operation, use_bypass=False))
            operation.check()
    except TimeoutError:
        raise DictionaryError(ErrorKind.NETWORK, "Истекло время загрузки.") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise DictionaryError(
            ErrorKind.NETWORK, "Не удалось определить настройки прокси."
        ) from None
    return _parse(raw) if raw is not None else None


def select(
    host: str, port: int, *, deadline: float | None = None, operation: Operation | None = None
) -> Proxy | None:
    """Выбрать прокси для HTTPS-назначения или вернуть None для прямого соединения.

    Приоритет: HTTPS_PROXY, затем ALL_PROXY из окружения; иначе системный HTTPS-прокси.
    HTTP_PROXY для HTTPS не применяется. NO_PROXY из окружения важнее системных
    исключений; без него действует системный bypass (Windows ProxyOverride, macOS).
    Ручной системный HTTPS-прокси используется и при включённом автоопределении WPAD;
    явный PAC и WPAD без ручного системного HTTPS-прокси отклоняются.
    """
    operation = operation or Operation()
    deadline = _deadline(deadline)
    environment = _environment()
    raw = environment.get("https") or environment.get("all")
    no_proxy = environment.get("no")
    try:
        if no_proxy and _bypass(host, port, no_proxy):
            return None
        if raw is None or not no_proxy:
            settings = _settings(
                deadline, operation, use_route=raw is None, use_bypass=not no_proxy
            )
            if raw is None:
                raw = _system_route(settings)
            if not no_proxy and _system_bypass(host, port, settings.exceptions):
                return None
            operation.check()
    except TimeoutError:
        raise DictionaryError(ErrorKind.NETWORK, "Истекло время загрузки.") from None
    except (OSError, ValueError, subprocess.SubprocessError):
        raise DictionaryError(
            ErrorKind.NETWORK, "Не удалось определить настройки прокси."
        ) from None
    return _parse(raw) if raw is not None else None
