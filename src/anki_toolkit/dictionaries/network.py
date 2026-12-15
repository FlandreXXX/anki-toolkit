"""Ограниченная загрузка метаданных и архивов по HTTPS."""

import base64
import errno
import http.client
import json
import re
import socket
import ssl
import subprocess
import sys
import time
from collections.abc import Buffer, Callable
from contextlib import closing
from ipaddress import ip_address
from pathlib import Path
from select import select
from threading import BoundedSemaphore
from typing import IO, Any, Protocol, cast
from urllib.parse import quote, urljoin, urlsplit

from anki_toolkit.core.errors import Message

from . import proxy as proxy_policy
from .archive import CHUNK
from .model import DictionaryError, ErrorKind, Operation, Progress

TIMEOUT = 8.0
DEADLINE = 60.0
REDIRECTS = 5
_POLL = 0.05
_DNS_SLOTS = BoundedSemaphore(4)
_DNS_QUERY = """
import json, socket, sys
try:
    data = socket.getaddrinfo(sys.argv[1], int(sys.argv[2]), type=socket.SOCK_STREAM)
except OSError:
    print(json.dumps({"error": True}))
else:
    print(json.dumps({"addresses": data}))
"""
_CONNECT_PENDING = {
    errno.EALREADY,
    errno.EINPROGRESS,
    errno.EWOULDBLOCK,
    getattr(errno, "WSAEWOULDBLOCK", errno.EWOULDBLOCK),
}
_DNS_TIMEOUTS = {
    "Истекло время ожидания свободного слота DNS.",
    "Истекло время разрешения DNS.",
}
_WSA_IO_PENDING = 997
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_INFINITE = 0xFFFFFFFF
# Сообщения этапов без параметров совпадают с литералами native.json.
_DNS_SLOT = "Истекло время ожидания свободного слота DNS."
_DNS_FAILED = "Истекло время разрешения DNS."
_RESOLVER = "Системному резолверу не удалось получить адреса."
_DNS_EMPTY = "DNS не вернул адресов"
_CONNECTION = "Не удалось подключиться к адресу."
_CONNECTION_TIMEOUT = "Истекло время подключения."
_TLS_HANDSHAKE = "Не удалось установить TLS-соединение."
_TLS_CERTIFICATE = "Не удалось проверить сертификат или имя сервера."
_TLS_TIMEOUT = "Истекло время операции TLS."
_HTTP_SEND = "Не удалось отправить HTTP-запрос."
_HTTP_READ = "Не удалось прочитать HTTP-ответ."
_HTTP_TIMEOUT = "Истекло время ожидания HTTP-ответа."
_BODY_TIMEOUT = "Истекло время чтения ответа."
_NETWORK_UNKNOWN = "Не удалось выполнить сетевой запрос."
_PROXY_CONNECT = "Не удалось подключиться к прокси."
_PROXY_CONNECT_TIMEOUT = "Истекло время подключения к прокси."
_PROXY_AUTH = "Прокси отклонил аутентификацию."
_PROXY_TUNNEL = "Не удалось установить туннель через прокси."
_PROXY_TUNNEL_TIMEOUT = "Истекло время установления туннеля через прокси."

type _SocketAddress = tuple[str, int] | tuple[str, int, int, int] | tuple[int, bytes]
type _AddressInfo = tuple[
    socket.AddressFamily,
    socket.SocketKind,
    int,
    str,
    _SocketAddress,
]


class Transport(Protocol):
    def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None: ...


class _UnusableInterpreter(Exception):
    """Путь из sys.executable не запускает ожидаемый DNS worker."""


def _unsafe() -> DictionaryError:
    return DictionaryError(ErrorKind.UNSAFE_URL, "Допускаются только публичные HTTPS-адреса.")


def _network(message: str) -> DictionaryError:
    return DictionaryError(ErrorKind.NETWORK, message)


def _https_parts(url: str) -> tuple[str, int, str]:
    try:
        if not url or "\\" in url or any(not char.isprintable() or char.isspace() for char in url):
            raise _unsafe()
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or "%" in parsed.hostname
        ):
            raise _unsafe()
        host = parsed.hostname.encode("idna").decode("ascii").removesuffix(".")
        # При разрешении одноуровневого имени DNS может подставить локальный суффикс.
        if "." not in host and ":" not in host:
            raise _unsafe()
        path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
        if parsed.query:
            path += "?" + quote(parsed.query, safe="/?%:@!$&'()*+,;=-._~")
        port = parsed.port
        if port == 0:
            raise _unsafe()
        return host, 443 if port is None else port, path
    except ValueError as error:
        raise _unsafe() from error


def validate_url(url: str) -> None:
    host, _, _ = _https_parts(url)
    if ":" in host or all(char in "0123456789." for char in host):
        try:
            _require_public(host)
        except ValueError as error:
            raise _unsafe() from error


def _require_public(address: str) -> None:
    ip = ip_address(address)
    if (
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or getattr(ip, "ipv4_mapped", None) is not None
    ):
        raise _unsafe()


def _interpreters() -> list[str]:
    candidates: list[str] = []
    executable = getattr(sys, "executable", None)
    if isinstance(executable, str) and executable:
        candidates.append(executable)
    if sys.platform != "win32":
        try:
            self_executable = str(Path("/proc/self/exe").readlink())
        except OSError:
            self_executable = ""
        if self_executable and self_executable not in candidates:
            candidates.append(self_executable)
    return candidates


def _query(host: str, port: int, deadline: float, operation: Operation) -> list[_AddressInfo]:
    unusable: _UnusableInterpreter | None = None
    for executable in _interpreters():
        try:
            return _query_process(executable, host, port, deadline, operation)
        except _UnusableInterpreter as error:
            unusable = error
    if sys.platform == "win32":
        return _query_windows(host, port, deadline, operation)
    raise OSError(_RESOLVER) from unusable


def _dns_address(row: object) -> _AddressInfo:
    if not isinstance(row, list) or len(row) != 5:
        raise _UnusableInterpreter
    family, kind, protocol, name, address = row
    if (
        not isinstance(family, int)
        or not isinstance(kind, int)
        or not isinstance(protocol, int)
        or not isinstance(name, str)
        or not isinstance(address, list)
        or not 2 <= len(address) <= 4
        or not isinstance(address[0], str)
        or not isinstance(address[1], int)
    ):
        raise _UnusableInterpreter
    return cast("_AddressInfo", (family, kind, protocol, name, tuple(address)))


def _dns_output(output: bytes) -> list[_AddressInfo]:
    try:
        document = json.loads(output)
    except ValueError as error:
        raise _UnusableInterpreter from error
    rows = document
    if isinstance(document, dict):
        if document.get("error"):
            raise OSError(_RESOLVER)
        rows = document.get("addresses")
    if not isinstance(rows, list):
        raise _UnusableInterpreter
    return [_dns_address(row) for row in rows]


def _wait_process(process: subprocess.Popen[bytes], deadline: float, operation: Operation) -> bytes:
    while True:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(_DNS_FAILED)
        try:
            output, _ = process.communicate(timeout=min(remaining, _POLL))
        except subprocess.TimeoutExpired:
            continue
        operation.check()
        if time.monotonic() >= deadline:
            raise TimeoutError(_DNS_FAILED)
        return output


def _query_process(
    executable: str, host: str, port: int, deadline: float, operation: Operation
) -> list[_AddressInfo]:
    path = Path(executable)
    try:
        available = path.is_file()
    except (OSError, ValueError):
        available = False
    if not available:
        raise _UnusableInterpreter
    try:
        # Относительный argv[0] указывает CPython каталог для поиска стандартной библиотеки.
        process = subprocess.Popen(
            ["./python", "-I", "-S", "-c", _DNS_QUERY, host, str(port)],
            executable=executable,
            cwd=path.resolve().parent,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, ValueError) as error:
        raise _UnusableInterpreter from error
    try:
        output = _wait_process(process, deadline, operation)
        if process.returncode:
            raise _UnusableInterpreter
        return _dns_output(output)
    finally:
        if process.returncode is None:
            process.kill()
            process.communicate()


def _query_windows(
    host: str, port: int, deadline: float, operation: Operation
) -> list[_AddressInfo]:
    """Асинхронный системный резолвер Windows без зависимости от sys.executable."""
    if sys.platform != "win32":
        raise OSError(_RESOLVER)
    import ctypes
    from ctypes import wintypes

    class _AddrInfo(ctypes.Structure):
        pass

    _AddrInfo._fields_ = (
        ("ai_flags", ctypes.c_int),
        ("ai_family", ctypes.c_int),
        ("ai_socktype", ctypes.c_int),
        ("ai_protocol", ctypes.c_int),
        ("ai_addrlen", ctypes.c_size_t),
        ("ai_canonname", wintypes.LPWSTR),
        ("ai_addr", ctypes.c_void_p),
        ("ai_blob", ctypes.c_void_p),
        ("ai_bloblen", ctypes.c_size_t),
        ("ai_provider", ctypes.c_void_p),
        ("ai_next", ctypes.POINTER(_AddrInfo)),
    )

    class _Overlapped(ctypes.Structure):
        _fields_ = (
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        )

    p_addrinfo = ctypes.POINTER(_AddrInfo)
    ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
    get = ws2.GetAddrInfoExW
    get.argtypes = (
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(_AddrInfo),
        ctypes.POINTER(p_addrinfo),
        ctypes.c_void_p,
        ctypes.POINTER(_Overlapped),
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE),
    )
    get.restype = ctypes.c_int
    overlapped_result = ws2.GetAddrInfoExOverlappedResult
    overlapped_result.argtypes = (ctypes.POINTER(_Overlapped),)
    overlapped_result.restype = ctypes.c_int
    cancel = ws2.GetAddrInfoExCancel
    cancel.argtypes = (ctypes.POINTER(wintypes.HANDLE),)
    cancel.restype = ctypes.c_int
    free = ws2.FreeAddrInfoExW
    free.argtypes = (p_addrinfo,)
    free.restype = None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_event = kernel.CreateEventW
    create_event.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    create_event.restype = wintypes.HANDLE
    wait = kernel.WaitForSingleObject
    wait.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    wait.restype = wintypes.DWORD
    close_handle = kernel.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL

    hints = _AddrInfo()
    hints.ai_family = socket.AF_UNSPEC
    hints.ai_socktype = socket.SOCK_STREAM
    hints.ai_protocol = socket.IPPROTO_TCP
    result = p_addrinfo()
    overlapped = _Overlapped()
    event = create_event(None, True, False, None)
    if not event:
        raise OSError(ctypes.get_last_error(), _RESOLVER)
    overlapped.hEvent = event
    handle = wintypes.HANDLE()

    try:
        code = get(
            host,
            str(port),
            0,
            None,
            ctypes.byref(hints),
            ctypes.byref(result),
            None,
            ctypes.byref(overlapped),
            None,
            ctypes.byref(handle),
        )
        if code == _WSA_IO_PENDING:
            code = _windows_wait(
                wait,
                event,
                handle,
                cancel,
                overlapped_result,
                overlapped,
                deadline,
                operation,
                ctypes,
            )
        if code:
            raise OSError(code, _RESOLVER)
        operation.check()
        return _windows_addresses(result, ctypes)
    finally:
        if result:
            free(result)
        close_handle(event)


def _windows_cancel(cancel, wait, event, handle, ctypes) -> None:
    if cancel(ctypes.byref(handle)) == 0:
        # Документированный контракт: отмена немедленно запускает механизм завершения.
        wait(event, _INFINITE)
    else:
        wait(event, 0)


def _windows_wait(
    wait,
    event,
    handle,
    cancel,
    overlapped_result,
    overlapped,
    deadline: float,
    operation: Operation,
    ctypes,
) -> int:
    while True:
        try:
            operation.check()
        except BaseException:
            _windows_cancel(cancel, wait, event, handle, ctypes)
            raise
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            _windows_cancel(cancel, wait, event, handle, ctypes)
            raise TimeoutError(_DNS_FAILED)
        status = wait(event, max(1, int(min(remaining, _POLL) * 1000)))
        if status == _WAIT_OBJECT_0:
            return overlapped_result(ctypes.byref(overlapped))
        if status == _WAIT_TIMEOUT:
            continue
        _windows_cancel(cancel, wait, event, handle, ctypes)
        raise OSError(ctypes.get_last_error(), _RESOLVER)


def _windows_address(item, ctypes) -> _AddressInfo | None:
    try:
        raw = ctypes.string_at(item.ai_addr, item.ai_addrlen)
    except (OSError, ValueError):
        return None
    address: _SocketAddress
    if item.ai_family == socket.AF_INET and len(raw) >= 8:
        address = (
            socket.inet_ntop(socket.AF_INET, raw[4:8]),
            int.from_bytes(raw[2:4], "big"),
        )
    elif item.ai_family == socket.AF_INET6 and len(raw) >= 28:
        address = (
            socket.inet_ntop(socket.AF_INET6, raw[8:24]),
            int.from_bytes(raw[2:4], "big"),
            int.from_bytes(raw[4:8], "little"),
            int.from_bytes(raw[24:28], "little"),
        )
    else:
        return None
    return cast(
        "_AddressInfo",
        (
            cast("socket.AddressFamily", item.ai_family),
            cast("socket.SocketKind", item.ai_socktype),
            item.ai_protocol,
            item.ai_canonname or "",
            address,
        ),
    )


def _windows_addresses(head, ctypes) -> list[_AddressInfo]:
    addresses: list[_AddressInfo] = []
    node = head
    while node:
        item = node.contents
        parsed = _windows_address(item, ctypes)
        if parsed is not None:
            addresses.append(parsed)
        node = item.ai_next
    return addresses


def _resolve(host: str, port: int, deadline: float, operation: Operation) -> list[_AddressInfo]:
    while True:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _network(_DNS_SLOT)
        if _DNS_SLOTS.acquire(timeout=min(remaining, _POLL)):
            break
    try:
        operation.check()
        if time.monotonic() >= deadline:
            raise _network(_DNS_SLOT)
        try:
            return _query(host, port, deadline, operation)
        except DictionaryError:
            raise
        except TimeoutError as error:
            message = str(error)
            raise _network(message if message in _DNS_TIMEOUTS else _DNS_FAILED) from error
        except OSError as error:
            raise _network(_RESOLVER) from error
    finally:
        _DNS_SLOTS.release()


def _connect(
    sock: socket.socket, address: _SocketAddress, deadline: float, operation: Operation
) -> None:
    sock.setblocking(False)
    result = sock.connect_ex(address)
    if result in _CONNECT_PENDING:
        # shutdown не прерывает незавершённое подключение переносимым образом.
        while True:
            operation.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(_CONNECTION_TIMEOUT)
            _, ready, failed = select([], [sock], [sock], min(remaining, _POLL))
            if ready or failed:
                result = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                break
    if result:
        raise OSError(result, _CONNECTION)
    operation.check()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(_CONNECTION_TIMEOUT)
    sock.settimeout(remaining)


def _connect_addresses(
    addresses: list[_AddressInfo],
    deadline: float,
    operation: Operation,
    *,
    timeout_message: str,
    failure_message: str,
) -> socket.socket:
    last_error: OSError | None = None
    for family, kind, protocol, _, address in addresses:
        operation.check()
        if time.monotonic() >= deadline:
            raise _network(timeout_message)
        sock = socket.socket(family, kind, protocol)
        try:
            _connect(sock, address, deadline, operation)
        except DictionaryError:
            sock.close()
            raise
        except OSError as error:
            last_error = error
            sock.close()
        except BaseException:
            sock.close()
            raise
        else:
            return sock
    if isinstance(last_error, TimeoutError):
        raise _network(timeout_message)
    raise _network(failure_message)


def _send_all(
    sock: socket.socket,
    data: bytes,
    deadline: float,
    operation: Operation,
    *,
    timeout_message: str,
    failure_message: str,
) -> None:
    sock.setblocking(False)
    view = memoryview(data)
    while view:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _network(timeout_message)
        try:
            sent = sock.send(view)
        except (BlockingIOError, InterruptedError):
            select([], [sock], [], min(remaining, _POLL))
            continue
        except OSError as error:
            raise _network(failure_message) from error
        if sent == 0:
            raise _network(failure_message)
        view = view[sent:]


def _recv_exact(
    sock: socket.socket,
    count: int,
    deadline: float,
    operation: Operation,
    *,
    timeout_message: str,
    failure_message: str,
) -> bytes:
    data = bytearray()
    while len(data) < count:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _network(timeout_message)
        try:
            chunk = sock.recv(count - len(data))
        except (BlockingIOError, InterruptedError):
            select([sock], [], [], min(remaining, _POLL))
            continue
        except OSError as error:
            raise _network(failure_message) from error
        if not chunk:
            raise _network(failure_message)
        data.extend(chunk)
    return bytes(data)


def _authority(address: str, port: int) -> str:
    return f"[{address}]:{port}" if ":" in address else f"{address}:{port}"


def _recv_headers(sock: socket.socket, deadline: float, operation: Operation) -> bytes:
    data = bytearray()
    while not data.endswith(b"\r\n\r\n"):
        if len(data) >= 8192:
            raise _network(_PROXY_TUNNEL)
        data.extend(
            _recv_exact(
                sock,
                1,
                deadline,
                operation,
                timeout_message=_PROXY_TUNNEL_TIMEOUT,
                failure_message=_PROXY_TUNNEL,
            )
        )
    return bytes(data)


def _http_tunnel(
    sock: socket.socket,
    target: str,
    port: int,
    proxy: proxy_policy.Proxy,
    deadline: float,
    operation: Operation,
) -> None:
    authority = _authority(target, port)
    lines = [f"CONNECT {authority} HTTP/1.1", f"Host: {authority}"]
    if proxy.username is not None:
        credentials = f"{proxy.username}:{proxy.password or ''}".encode()
        token = base64.b64encode(credentials).decode("ascii")
        lines.append(f"Proxy-Authorization: Basic {token}")
    _send_all(
        sock,
        ("\r\n".join(lines) + "\r\n\r\n").encode("ascii"),
        deadline,
        operation,
        timeout_message=_PROXY_TUNNEL_TIMEOUT,
        failure_message=_PROXY_TUNNEL,
    )
    raw = _recv_headers(sock, deadline, operation)
    status_line = raw.split(b"\r\n", 1)[0]
    parts = status_line.split()
    if len(parts) < 2 or not parts[0].startswith(b"HTTP/") or not parts[1].isdigit():
        raise _network(_PROXY_TUNNEL)
    status = int(parts[1])
    if status == 407:
        raise _network(_PROXY_AUTH)
    if not 200 <= status < 300:
        raise _network(_PROXY_TUNNEL)


def _socks5_auth(
    sock: socket.socket,
    proxy: proxy_policy.Proxy,
    deadline: float,
    operation: Operation,
) -> None:
    methods = b"\x00\x02" if proxy.username is not None else b"\x00"
    _send_all(
        sock,
        bytes((5, len(methods))) + methods,
        deadline,
        operation,
        timeout_message=_PROXY_TUNNEL_TIMEOUT,
        failure_message=_PROXY_TUNNEL,
    )
    reply = _recv_exact(
        sock,
        2,
        deadline,
        operation,
        timeout_message=_PROXY_TUNNEL_TIMEOUT,
        failure_message=_PROXY_TUNNEL,
    )
    if reply[0] != 5:
        raise _network(_PROXY_TUNNEL)
    if reply[1] == 2:
        if proxy.username is None:
            raise _network(_PROXY_AUTH)
        user = proxy.username.encode("utf-8")
        password = (proxy.password or "").encode("utf-8")
        _send_all(
            sock,
            bytes((1, len(user))) + user + bytes((len(password),)) + password,
            deadline,
            operation,
            timeout_message=_PROXY_TUNNEL_TIMEOUT,
            failure_message=_PROXY_TUNNEL,
        )
        auth = _recv_exact(
            sock,
            2,
            deadline,
            operation,
            timeout_message=_PROXY_TUNNEL_TIMEOUT,
            failure_message=_PROXY_TUNNEL,
        )
        if auth[0] != 1 or auth[1] != 0:
            raise _network(_PROXY_AUTH)
    elif reply[1] != 0:
        raise _network(_PROXY_AUTH)


def _socks5_target(target: str) -> tuple[bytes, int]:
    try:
        return socket.inet_pton(socket.AF_INET, target), 1
    except OSError:
        pass
    try:
        return socket.inet_pton(socket.AF_INET6, target), 4
    except OSError as error:
        raise _network(_PROXY_TUNNEL) from error


def _socks5_connect(
    sock: socket.socket, target: str, port: int, deadline: float, operation: Operation
) -> None:
    packed, atyp = _socks5_target(target)
    _send_all(
        sock,
        bytes((5, 1, 0, atyp)) + packed + port.to_bytes(2, "big"),
        deadline,
        operation,
        timeout_message=_PROXY_TUNNEL_TIMEOUT,
        failure_message=_PROXY_TUNNEL,
    )
    head = _recv_exact(
        sock,
        4,
        deadline,
        operation,
        timeout_message=_PROXY_TUNNEL_TIMEOUT,
        failure_message=_PROXY_TUNNEL,
    )
    if head[0] != 5 or head[1] != 0:
        raise _network(_PROXY_TUNNEL)
    if head[3] == 1:
        remaining = 6
    elif head[3] == 4:
        remaining = 18
    elif head[3] == 3:
        length = _recv_exact(
            sock,
            1,
            deadline,
            operation,
            timeout_message=_PROXY_TUNNEL_TIMEOUT,
            failure_message=_PROXY_TUNNEL,
        )[0]
        remaining = length + 2
    else:
        raise _network(_PROXY_TUNNEL)
    _recv_exact(
        sock,
        remaining,
        deadline,
        operation,
        timeout_message=_PROXY_TUNNEL_TIMEOUT,
        failure_message=_PROXY_TUNNEL,
    )


def _socks5_tunnel(
    sock: socket.socket,
    target: str,
    port: int,
    proxy: proxy_policy.Proxy,
    deadline: float,
    operation: Operation,
) -> None:
    _socks5_auth(sock, proxy, deadline, operation)
    _socks5_connect(sock, target, port, deadline, operation)


def _connect_public(host: str, port: int, timeout: float, operation: Operation) -> socket.socket:
    # Суффикс точки запрещает подстановку поискового домена. Подключение использует
    # конкретный проверенный sockaddr, поэтому второго DNS-разрешения между проверкой и TCP нет.
    deadline = time.monotonic() + timeout
    addresses = _public_addresses(host, port, deadline, operation)
    proxy = proxy_policy.select(host, port)
    if proxy is None:
        return _connect_addresses(
            addresses,
            deadline,
            operation,
            timeout_message=_CONNECTION_TIMEOUT,
            failure_message=_CONNECTION,
        )
    return _connect_through_proxy(proxy, addresses, port, deadline, operation)


def _public_addresses(
    host: str, port: int, deadline: float, operation: Operation
) -> list[_AddressInfo]:
    target = host
    try:
        ip_address(target)
    except ValueError:
        target += "."
    addresses = _resolve(target, port, deadline, operation)
    if not addresses:
        raise _network(_DNS_EMPTY)
    for _, _, _, _, address in addresses:
        _require_public(str(address[0]))
    return addresses


def _connect_through_proxy(
    proxy: proxy_policy.Proxy,
    addresses: list[_AddressInfo],
    port: int,
    deadline: float,
    operation: Operation,
) -> socket.socket:
    proxy_addresses = _resolve(proxy.host, proxy.port, deadline, operation)
    if not proxy_addresses:
        raise _network(_DNS_EMPTY)
    last_error: DictionaryError | None = None
    for _, _, _, _, target_address in addresses:
        sock = _connect_addresses(
            proxy_addresses,
            deadline,
            operation,
            timeout_message=_PROXY_CONNECT_TIMEOUT,
            failure_message=_PROXY_CONNECT,
        )
        try:
            target_ip = str(target_address[0])
            _tunnel(sock, target_ip, port, proxy, deadline, operation)
        except DictionaryError as error:
            sock.close()
            if error.kind == ErrorKind.CANCELLED:
                raise
            last_error = error
        except BaseException:
            sock.close()
            raise
        else:
            return sock
    raise last_error or _network(_PROXY_TUNNEL)


def _tunnel(
    sock: socket.socket,
    target: str,
    port: int,
    proxy: proxy_policy.Proxy,
    deadline: float,
    operation: Operation,
) -> None:
    if proxy.scheme == "http":
        _http_tunnel(sock, target, port, proxy, deadline, operation)
    else:
        _socks5_tunnel(sock, target, port, proxy, deadline, operation)


def _budget(started: float) -> float:
    """Оставшееся время операции; истёкший бюджет не превращается в бесконечное ожидание."""
    remaining = DEADLINE - (time.monotonic() - started)
    if remaining <= 0:
        raise DictionaryError(ErrorKind.NETWORK, "Истекло время загрузки.")
    return min(TIMEOUT, remaining)


def _tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    # Anki подменяет ssl.SSLContext через truststore; его обёртка держит настоящий
    # контекст в _ctx и выбирает класс сокета из него, игнорируя атрибут обёртки.
    inner = getattr(context, "_ctx", None)
    if inner is not None and isinstance(getattr(inner, "sslsocket_class", None), type):
        inner.sslsocket_class = _timed_socket_class(inner.sslsocket_class)
    else:
        context.sslsocket_class = _TimedTLS
    return context


class _TimedMixin:
    """Неблокирующий TLS с ожиданием, ограниченным для http.client и его буфера чтения."""

    _started: float
    _operation: Operation

    def handshake(self, started: float, operation: Operation) -> None:
        self._started = started
        self._operation = operation
        socket_self = cast(Any, self)
        socket_self.setblocking(False)
        self._retry(socket_self.do_handshake, time.monotonic() + _budget(started))

    def _retry[T](self, step: Callable[[], T], deadline: float) -> T:
        while True:
            self._operation.check()
            _budget(self._started)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(_TLS_TIMEOUT)
            try:
                return step()
            except ssl.SSLWantReadError:
                select([cast(Any, self)], [], [], min(_POLL, remaining))
            except ssl.SSLWantWriteError:
                select([], [cast(Any, self)], [], min(_POLL, remaining))

    def recv_into(self, buffer: Buffer, nbytes: int | None = None, flags: int = 0) -> int:
        # HTTPResponse читает через socket.makefile(), который вызывает именно recv_into().
        receive = cast(Any, super()).recv_into
        return self._retry(
            lambda: receive(buffer, nbytes, flags), time.monotonic() + _budget(self._started)
        )

    def sendall(self, data: Buffer, flags: int = 0) -> None:
        deadline = time.monotonic() + _budget(self._started)
        send = cast(Any, self).send
        with memoryview(data).cast("B") as view:
            sent = 0
            while sent < len(view):
                sent += self._retry(lambda offset=sent: send(view[offset:], flags), deadline)


class _TimedTLS(_TimedMixin, ssl.SSLSocket):
    pass


def _timed_socket_class(base: type[ssl.SSLSocket]) -> type[ssl.SSLSocket]:
    if issubclass(base, _TimedMixin):
        return base
    return cast(
        "type[ssl.SSLSocket]",
        type("_TimedTLS", (_TimedMixin, base), {"__module__": __name__}),
    )


class _PublicHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, *, started: float, operation: Operation) -> None:
        context = _tls_context()
        super().__init__(host, port, context=context)
        self._tls_context = context
        self._started = started
        self._operation = operation

    def connect(self) -> None:
        try:
            transport = _connect_public(
                self.host, self.port, _budget(self._started), self._operation
            )
        except DictionaryError:
            raise
        except TimeoutError as error:
            raise _network(_CONNECTION_TIMEOUT) from error
        except OSError as error:
            raise _network(_CONNECTION) from error
        with closing(transport):
            try:
                sock = self._tls_context.wrap_socket(
                    transport, server_hostname=self.host, do_handshake_on_connect=False
                )
            except ssl.SSLCertVerificationError as error:
                raise _network(_TLS_CERTIFICATE) from error
            except OSError as error:
                raise _network(_TLS_HANDSHAKE) from error
            if not isinstance(sock, _TimedMixin):
                sock.close()
                raise _network(_TLS_HANDSHAKE)
            self.sock = sock
            try:
                sock.handshake(self._started, self._operation)
            except DictionaryError:
                raise
            except TimeoutError as error:
                raise _network(_TLS_TIMEOUT) from error
            except ssl.SSLCertVerificationError as error:
                raise _network(_TLS_CERTIFICATE) from error
            except OSError as error:
                raise _network(_TLS_HANDSHAKE) from error


def _send_request(connection: http.client.HTTPSConnection, path: str) -> None:
    try:
        connection.request(
            "GET",
            path,
            headers={"User-Agent": "anki-toolkit", "Accept-Encoding": "identity"},
        )
    except (OSError, http.client.HTTPException) as error:
        raise _network(_HTTP_SEND) from error


def _read_response(connection: http.client.HTTPSConnection) -> http.client.HTTPResponse:
    try:
        return connection.getresponse()
    except TimeoutError as error:
        raise _network(_HTTP_TIMEOUT) from error
    except (OSError, http.client.HTTPException) as error:
        raise _network(_HTTP_READ) from error


def _read_body(
    response: http.client.HTTPResponse,
    target: IO[bytes],
    limit: int,
    started: float,
    operation: Operation,
) -> None:
    try:
        _receive(response, target, limit, started, operation)
    except TimeoutError as error:
        raise _network(_BODY_TIMEOUT) from error
    except (OSError, http.client.HTTPException) as error:
        raise _network(_HTTP_READ) from error


def _redirect_target(url: str, response: http.client.HTTPResponse, allowed: bool) -> str | None:
    if response.status not in {301, 302, 303, 307, 308}:
        return None
    location = response.getheader("Location")
    if not location or not allowed:
        raise DictionaryError(ErrorKind.NETWORK, "Цепочка перенаправлений недопустима.")
    if "\\" in location or any(not char.isprintable() or char.isspace() for char in location):
        raise _unsafe()
    try:
        target = urljoin(url, location)
    except ValueError as error:
        raise _unsafe() from error
    validate_url(target)
    return target


def _fetch_once(
    url: str,
    target: IO[bytes],
    limit: int,
    started: float,
    operation: Operation,
    allowed: bool,
) -> str | None:
    host, port, path = _https_parts(url)
    with closing(_PublicHTTPS(host, port, started=started, operation=operation)) as connection:
        connection.connect()
        operation.check()
        _budget(started)
        _send_request(connection, path)
        response = _read_response(connection)
        with response:
            operation.check()
            _budget(started)
            redirected = _redirect_target(url, response, allowed)
            if redirected is not None:
                return redirected
            if response.status != 200:
                raise DictionaryError(
                    ErrorKind.NETWORK,
                    Message("Сервер вернул HTTP {status}.", {"status": response.status}),
                )
            _read_body(response, target, limit, started, operation)
            return None


class PublicTransport:
    def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None:
        started = time.monotonic()
        try:
            current = url
            for hop in range(REDIRECTS + 1):
                operation.check()
                _budget(started)
                next_url = _fetch_once(current, target, limit, started, operation, hop < REDIRECTS)
                if next_url is None:
                    break
                current = next_url
            operation.check()
            _budget(started)
        except DictionaryError:
            raise
        except (OSError, http.client.HTTPException, UnicodeError) as error:
            raise _network(_NETWORK_UNKNOWN) from error


def _receive(
    response: http.client.HTTPResponse,
    target: IO[bytes],
    limit: int,
    started: float,
    operation: Operation,
) -> None:
    if response.getheader("Content-Encoding", "identity") != "identity":
        raise DictionaryError(ErrorKind.NETWORK, "Сжатое HTTP-содержимое не поддерживается.")
    length = response.getheader("Content-Length")
    expected: int | None = None
    if length is not None:
        if not re.fullmatch(r"[0-9]{1,12}", length):
            raise DictionaryError(ErrorKind.NETWORK, "Некорректный Content-Length.")
        expected = int(length)
        if expected > limit:
            raise DictionaryError(ErrorKind.NETWORK, "Ответ превышает допустимый объём.")
    received = 0
    while True:
        operation.report(Progress("download", received, expected, "bytes"))
        _budget(started)
        data = response.read1(min(CHUNK, limit - received + 1))
        operation.check()
        _budget(started)
        if not data:
            break
        received += len(data)
        if received > limit:
            raise DictionaryError(ErrorKind.NETWORK, "Превышен фактический объём ответа.")
        try:
            target.write(data)
        except OSError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE, "Не удалось сохранить полученные данные."
            ) from error
    # Успех после истечения срока недопустим: проверка идёт и после последнего чтения.
    operation.check()
    _budget(started)
    if expected is not None and received != expected:
        raise DictionaryError(ErrorKind.NETWORK, "Получен неполный ответ.")
