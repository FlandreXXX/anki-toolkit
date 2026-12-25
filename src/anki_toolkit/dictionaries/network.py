"""Ограниченная загрузка метаданных и архивов по HTTPS."""

import base64
import errno
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from collections.abc import Buffer, Callable
from contextlib import AbstractContextManager, closing, suppress
from enum import StrEnum
from ipaddress import ip_address
from pathlib import Path
from select import select
from threading import BoundedSemaphore, Lock
from typing import IO, Any, NoReturn, Protocol, cast
from urllib.parse import quote, urljoin, urlsplit

from anki_toolkit.core.errors import Message

from . import proxy as proxy_policy
from .archive import CHUNK
from .model import DictionaryError, ErrorKind, Operation, Progress
from .processes import reap as _reap_processes
from .processes import stop as _stop

TIMEOUT = 8.0
HEADER_TIMEOUT = 20.0
DEADLINE = 60.0
REDIRECTS = 5
_POLL = 0.05
_DNS_SLOTS = BoundedSemaphore(4)
_DNS_QUERY = """
import json, socket, sys
sys.stderr.buffer.write(b"ready")
sys.stderr.flush()
try:
    data = socket.getaddrinfo(sys.argv[1], int(sys.argv[2]), type=socket.SOCK_STREAM)
except OSError as error:
    print(json.dumps({"error": error.errno, "type": type(error).__name__}))
else:
    print(json.dumps({"addresses": data}))
"""
_CONNECT_PENDING = {
    errno.EALREADY,
    errno.EINPROGRESS,
    errno.EWOULDBLOCK,
    getattr(errno, "WSAEWOULDBLOCK", errno.EWOULDBLOCK),
}
_PENDING: set[subprocess.Popen[bytes]] = set()
_PENDING_LOCK = Lock()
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


class _ProxyFailure(StrEnum):
    CONNECT = "connect"
    CONNECT_TIMEOUT = "connect_timeout"
    AUTH = "authentication"
    TUNNEL = "tunnel"
    TUNNEL_TIMEOUT = "tunnel_timeout"


_PROXY_MESSAGES = {
    _ProxyFailure.CONNECT: _PROXY_CONNECT,
    _ProxyFailure.CONNECT_TIMEOUT: _PROXY_CONNECT_TIMEOUT,
    _ProxyFailure.AUTH: _PROXY_AUTH,
    _ProxyFailure.TUNNEL: _PROXY_TUNNEL,
    _ProxyFailure.TUNNEL_TIMEOUT: _PROXY_TUNNEL_TIMEOUT,
}


class _ProxyError(DictionaryError):
    def __init__(self, failure: _ProxyFailure) -> None:
        super().__init__(ErrorKind.NETWORK, _PROXY_MESSAGES[failure])
        self.failure = failure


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


class _Outstanding(TimeoutError):
    """Слот остаётся у процесса до подтверждённого выхода."""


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


_WINDOWS_QUERY = """
try {
    [Net.Dns]::GetHostAddresses($env:TOOLKIT_DNS_HOST) | ForEach-Object { $_.IPAddressToString }
} catch {
    $failure = $_.Exception.GetBaseException()
    if ($failure -is [Net.Sockets.SocketException]) { exit $failure.NativeErrorCode }
    exit 1
}
"""


def _query(host: str, port: int, deadline: float, operation: Operation) -> list[_AddressInfo]:
    candidates = [getattr(sys, "executable", None)]
    if sys.platform.startswith("linux") and Path("/proc/self/exe").resolve().name.startswith(
        "python"
    ):
        candidates.append("/proc/self/exe")
    for executable in dict.fromkeys(candidates):
        if not executable or not Path(executable).is_absolute():
            continue
        try:
            return _query_process(executable, host, port, deadline, operation)
        except _UnusableInterpreter:
            continue
    return _system_query(host, port, deadline, operation)


def _system_query(
    host: str, port: int, deadline: float, operation: Operation
) -> list[_AddressInfo]:
    try:
        ip_address(host)
    except ValueError:
        pass
    else:
        return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)
    args = _resolver_command(host)
    output = _run_resolver(args, deadline, operation, env={**os.environ, "TOOLKIT_DNS_HOST": host})
    return _system_addresses(output, port)


def _resolver_command(host: str) -> list[str]:
    if sys.platform == "win32":
        import ctypes

        folder = ctypes.create_unicode_buffer(32768)
        if not ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder)):
            raise OSError(_RESOLVER)
        shell = Path(folder.value) / "WindowsPowerShell/v1.0/powershell.exe"
        return [str(shell), "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_QUERY]
    if sys.platform == "darwin":
        return ["/usr/bin/dscacheutil", "-q", "host", "-a", "name", host]
    if sys.platform.startswith("linux"):
        return ["/usr/bin/getent", "ahosts", "--", host]
    raise OSError(_RESOLVER)


def _address_token(line: bytes) -> bytes:
    if sys.platform == "darwin":
        key, _, line = line.partition(b": ")
        if key.strip() not in (b"ip_address", b"ipv6_address"):
            return b""
    fields = line.split(maxsplit=1)
    return fields[0] if fields else b""


def _system_addresses(output: bytes, port: int) -> list[_AddressInfo]:
    addresses: list[_AddressInfo] = []
    for line in output.splitlines():
        token = _address_token(line)
        if not token:
            continue
        try:
            ip = ip_address(token.decode("ascii"))
        except ValueError:
            raise OSError(_RESOLVER) from None
        address = (str(ip), port) if ip.version == 4 else (str(ip), port, 0, 0)
        row = (
            socket.AF_INET if ip.version == 4 else socket.AF_INET6,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            address,
        )
        if row not in addresses:
            addresses.append(row)
    return addresses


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
    except ValueError:
        raise _UnusableInterpreter from None
    if not isinstance(document, dict):
        raise _UnusableInterpreter
    if "error" in document:
        code = document["error"]
        if type(code) is not int:
            code = None
        error_type = socket.gaierror if document.get("type") == "gaierror" else OSError
        raise error_type(code, _RESOLVER)
    rows = document.get("addresses")
    if not isinstance(rows, list):
        raise _UnusableInterpreter
    return [_dns_address(row) for row in rows]


def _reap() -> None:
    for _ in _reap_processes(_PENDING, _PENDING_LOCK):
        _DNS_SLOTS.release()


def _wait_process(
    process: subprocess.Popen[bytes],
    operation: Operation,
    deadline: float,
    startup: float,
    signal: IO[bytes] | None,
) -> None:
    while process.poll() is None:
        operation.check()
        now = time.monotonic()
        if now >= deadline:
            raise TimeoutError
        if (
            signal is not None
            and now >= startup
            and os.fstat(signal.fileno()).st_size != len(b"ready")
        ):
            raise _UnusableInterpreter
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=min(deadline - now, _POLL))
    operation.check()
    if time.monotonic() >= deadline:
        raise TimeoutError
    if process.returncode:
        if signal is not None:
            raise _UnusableInterpreter
        raise socket.gaierror(process.returncode, _RESOLVER)
    if signal is not None:
        signal.seek(0)
        if signal.read(6) != b"ready":
            raise _UnusableInterpreter


def _run_resolver(
    args: list[str],
    deadline: float,
    operation: Operation,
    *,
    executable: str | None = None,
    env: dict[str, str] | None = None,
) -> bytes:
    operation.check()
    started = time.monotonic()
    if started >= deadline:
        raise TimeoutError
    startup = started + min(1.0, (deadline - started) / 2)
    # Отдельный файл не оставляет поток чтения PIPE в Windows после отмены.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as startup_signal:
        try:
            process = subprocess.Popen(
                args,
                executable=executable,
                env=env,
                cwd=Path(executable).resolve().parent if executable else None,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=startup_signal,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, ValueError):
            if executable:
                raise _UnusableInterpreter from None
            raise
        try:
            _wait_process(
                process, operation, deadline, startup, startup_signal if executable else None
            )
            output.seek(0)
            return output.read()
        finally:
            if not _stop(process):
                with _PENDING_LOCK:
                    _PENDING.add(process)
                # До подтверждения выхода нельзя запускать следующий вариант в этом слоте.
                raise _Outstanding


def _query_process(
    executable: str, host: str, port: int, deadline: float, operation: Operation
) -> list[_AddressInfo]:
    output = _run_resolver(
        ["./python", "-I", "-S", "-c", _DNS_QUERY, host, str(port)],
        deadline,
        operation,
        executable=executable,
    )
    return _dns_output(output)


def _resolve(host: str, port: int, deadline: float, operation: Operation) -> list[_AddressInfo]:
    while True:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _network(_DNS_SLOT) from TimeoutError()
        _reap()
        if _DNS_SLOTS.acquire(timeout=min(remaining, _POLL)):
            break
    release = True
    try:
        operation.check()
        if time.monotonic() >= deadline:
            raise _network(_DNS_SLOT) from TimeoutError()
        try:
            return _query(host, port, deadline, operation)
        except TimeoutError as error:
            if isinstance(error, _Outstanding):
                release = False
                if isinstance(error.__context__, (DictionaryError, KeyboardInterrupt, SystemExit)):
                    raise error.__context__ from None
            raise _network(_DNS_FAILED) from error
        except OSError as error:
            raise _network(_RESOLVER) from error
    finally:
        if release:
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
    timeout_error: Callable[[], DictionaryError],
    failure_error: Callable[[], DictionaryError],
) -> socket.socket:
    last_error: OSError | None = None
    for family, kind, protocol, _, address in addresses:
        operation.check()
        if time.monotonic() >= deadline:
            raise timeout_error()
        try:
            sock = socket.socket(family, kind, protocol)
        except OSError as error:
            last_error = error
            continue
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
        raise timeout_error() from last_error
    raise failure_error() from last_error


def _send_all(
    sock: socket.socket,
    data: bytes,
    deadline: float,
    operation: Operation,
) -> None:
    sock.setblocking(False)
    view = memoryview(data)
    while view:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _ProxyError(_ProxyFailure.TUNNEL_TIMEOUT)
        try:
            sent = sock.send(view)
        except (BlockingIOError, InterruptedError):
            select([], [sock], [], min(remaining, _POLL))
            continue
        except OSError as error:
            raise _ProxyError(_ProxyFailure.TUNNEL) from error
        if sent == 0:
            raise _ProxyError(_ProxyFailure.TUNNEL)
        view = view[sent:]


def _recv_exact(
    sock: socket.socket,
    count: int,
    deadline: float,
    operation: Operation,
) -> bytes:
    data = bytearray()
    while len(data) < count:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _ProxyError(_ProxyFailure.TUNNEL_TIMEOUT)
        try:
            chunk = sock.recv(count - len(data))
        except (BlockingIOError, InterruptedError):
            select([sock], [], [], min(remaining, _POLL))
            continue
        except OSError as error:
            raise _ProxyError(_ProxyFailure.TUNNEL) from error
        if not chunk:
            raise _ProxyError(_ProxyFailure.TUNNEL)
        data.extend(chunk)
    return bytes(data)


def _authority(address: str, port: int) -> str:
    return f"[{address}]:{port}" if ":" in address else f"{address}:{port}"


def _recv_headers(sock: socket.socket, deadline: float, operation: Operation, limit: int) -> bytes:
    data = bytearray()
    while not data.endswith(b"\r\n\r\n"):
        if len(data) >= limit:
            raise _ProxyError(_ProxyFailure.TUNNEL)
        data.extend(
            _recv_exact(
                sock,
                1,
                deadline,
                operation,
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
    )
    remaining = 8192
    while True:
        raw = _recv_headers(sock, deadline, operation, remaining)
        remaining -= len(raw)
        status_line = raw.split(b"\r\n", 1)[0]
        match = re.fullmatch(rb"HTTP/1\.[01] (\d{3}) [\t\x20-\x7e\x80-\xff]*", status_line)
        if not match:
            raise _ProxyError(_ProxyFailure.TUNNEL)
        status = int(match[1])
        if 100 <= status < 200 and status != 101:
            continue
        if status == 407:
            raise _ProxyError(_ProxyFailure.AUTH)
        if not 200 <= status < 300:
            raise _ProxyError(_ProxyFailure.TUNNEL)
        return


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
    )
    reply = _recv_exact(
        sock,
        2,
        deadline,
        operation,
    )
    if reply[0] != 5:
        raise _ProxyError(_ProxyFailure.TUNNEL)
    if reply[1] == 2:
        if proxy.username is None:
            raise _ProxyError(_ProxyFailure.AUTH)
        user = proxy.username.encode("utf-8")
        password = (proxy.password or "").encode("utf-8")
        _send_all(
            sock,
            bytes((1, len(user))) + user + bytes((len(password),)) + password,
            deadline,
            operation,
        )
        auth = _recv_exact(
            sock,
            2,
            deadline,
            operation,
        )
        if auth[0] != 1 or auth[1] != 0:
            raise _ProxyError(_ProxyFailure.AUTH)
    elif reply[1] != 0:
        raise _ProxyError(_ProxyFailure.AUTH)


def _socks5_target(target: str) -> tuple[bytes, int]:
    try:
        return socket.inet_pton(socket.AF_INET, target), 1
    except OSError:
        pass
    try:
        return socket.inet_pton(socket.AF_INET6, target), 4
    except OSError as error:
        raise _ProxyError(_ProxyFailure.TUNNEL) from error


def _socks5_connect(
    sock: socket.socket, target: str, port: int, deadline: float, operation: Operation
) -> None:
    packed, atyp = _socks5_target(target)
    _send_all(
        sock,
        bytes((5, 1, 0, atyp)) + packed + port.to_bytes(2, "big"),
        deadline,
        operation,
    )
    head = _recv_exact(
        sock,
        4,
        deadline,
        operation,
    )
    if head[:3] != b"\x05\x00\x00":
        raise _ProxyError(_ProxyFailure.TUNNEL)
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
        )[0]
        remaining = length + 2
    else:
        raise _ProxyError(_ProxyFailure.TUNNEL)
    _recv_exact(
        sock,
        remaining,
        deadline,
        operation,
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
    proxy = proxy_policy.select(host, port, deadline=deadline, operation=operation)
    if proxy is None:
        return _connect_addresses(
            addresses,
            deadline,
            operation,
            timeout_error=lambda: _network(_CONNECTION_TIMEOUT),
            failure_error=lambda: _network(_CONNECTION),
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


def _proxy_addresses(
    proxy: proxy_policy.Proxy, deadline: float, operation: Operation
) -> list[_AddressInfo]:
    try:
        proxy_addresses = _resolve(proxy.host, proxy.port, deadline, operation)
    except DictionaryError as error:
        if error.kind != ErrorKind.NETWORK:
            raise
        if isinstance(error.__cause__, TimeoutError):
            raise _network("Истекло время разрешения DNS прокси.") from error
        raise _network("Не удалось разрешить имя прокси.") from error
    if not proxy_addresses:
        raise _network("DNS не вернул адресов прокси.")
    return proxy_addresses


def _connect_proxy_address(
    proxy_address: _AddressInfo,
    target_address: _SocketAddress,
    port: int,
    proxy: proxy_policy.Proxy,
    attempt_deadline: float,
    operation: Operation,
) -> socket.socket:
    sock = _connect_addresses(
        [proxy_address],
        attempt_deadline,
        operation,
        timeout_error=lambda: _ProxyError(_ProxyFailure.CONNECT_TIMEOUT),
        failure_error=lambda: _ProxyError(_ProxyFailure.CONNECT),
    )
    try:
        remaining = attempt_deadline - time.monotonic()
        if remaining <= 0:
            raise _ProxyError(_ProxyFailure.TUNNEL_TIMEOUT)
        sock.settimeout(remaining)
        _tunnel(sock, str(target_address[0]), port, proxy, attempt_deadline, operation)
    except BaseException:
        sock.close()
        raise
    return sock


def _proxy_failure(error: DictionaryError) -> _ProxyFailure | None:
    return error.failure if isinstance(error, _ProxyError) else None


def _proxy_timeout_can_try_next(
    failure: _ProxyFailure | None, index: int, count: int, deadline: float
) -> bool:
    return (
        failure in {_ProxyFailure.CONNECT_TIMEOUT, _ProxyFailure.TUNNEL_TIMEOUT}
        and index + 1 < count
        and time.monotonic() < deadline
    )


def _record_proxy_address_error(
    error: DictionaryError,
    failure: _ProxyFailure | None,
    last_connect_error: DictionaryError | None,
    last_tunnel_error: DictionaryError | None,
) -> tuple[DictionaryError | None, DictionaryError | None]:
    if failure is _ProxyFailure.CONNECT:
        return error, last_tunnel_error
    if failure is _ProxyFailure.TUNNEL:
        return last_connect_error, error
    raise error


def _raise_proxy_deadline(
    last_tunnel_error: DictionaryError | None,
    last_connect_error: DictionaryError | None,
) -> NoReturn:
    if last_tunnel_error is not None:
        raise _network(_PROXY_TUNNEL_TIMEOUT) from last_tunnel_error
    if last_connect_error is not None:
        raise last_connect_error
    raise _network(_PROXY_CONNECT_TIMEOUT)


def _connect_target_through_proxy_addresses(
    proxy_addresses: list[_AddressInfo],
    target_address: _SocketAddress,
    port: int,
    proxy: proxy_policy.Proxy,
    deadline: float,
    operation: Operation,
    last_connect_error: DictionaryError | None,
    last_tunnel_error: DictionaryError | None,
) -> tuple[socket.socket | None, DictionaryError | None, DictionaryError | None]:
    for index, proxy_address in enumerate(proxy_addresses):
        operation.check()
        now = time.monotonic()
        if now >= deadline:
            _raise_proxy_deadline(last_tunnel_error, last_connect_error)
        remaining = len(proxy_addresses) - index
        attempt_deadline = deadline - (deadline - now) * (remaining - 1) / remaining
        try:
            return (
                _connect_proxy_address(
                    proxy_address,
                    target_address,
                    port,
                    proxy,
                    attempt_deadline,
                    operation,
                ),
                last_connect_error,
                last_tunnel_error,
            )
        except DictionaryError as error:
            failure = _proxy_failure(error)
            if _proxy_timeout_can_try_next(failure, index, len(proxy_addresses), deadline):
                if failure is _ProxyFailure.TUNNEL_TIMEOUT:
                    last_tunnel_error = error
                else:
                    last_connect_error = error
                continue
            last_connect_error, last_tunnel_error = _record_proxy_address_error(
                error, failure, last_connect_error, last_tunnel_error
            )
    return None, last_connect_error, last_tunnel_error


def _connect_through_proxy(
    proxy: proxy_policy.Proxy,
    addresses: list[_AddressInfo],
    port: int,
    deadline: float,
    operation: Operation,
) -> socket.socket:
    proxy_addresses = _proxy_addresses(proxy, deadline, operation)
    last_connect_error: DictionaryError | None = None
    last_tunnel_error: DictionaryError | None = None
    for _, _, _, _, target_address in addresses:
        sock, last_connect_error, last_tunnel_error = _connect_target_through_proxy_addresses(
            proxy_addresses,
            target_address,
            port,
            proxy,
            deadline,
            operation,
            last_connect_error,
            last_tunnel_error,
        )
        if sock is not None:
            return sock
    raise last_tunnel_error or last_connect_error or _network(_PROXY_TUNNEL)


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
    _header_deadline: float | None = None

    def handshake(self, started: float, operation: Operation) -> None:
        self._started = started
        self._operation = operation
        self._header_deadline = None
        socket_self = cast(Any, self)
        socket_self.setblocking(False)
        self._retry(socket_self.do_handshake, time.monotonic() + _budget(started))

    def _retry[T](self, step: Callable[[], T], deadline: float) -> T:
        while True:
            self._operation.check()
            _budget(self._started)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _budget(self._started)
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
        deadline = self._header_deadline
        if deadline is None:
            deadline = time.monotonic() + _budget(self._started)
        return self._retry(lambda: receive(buffer, nbytes, flags), deadline)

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


def _wrap_tls_socket(
    context: ssl.SSLContext, transport: socket.socket, server_hostname: str
) -> tuple[ssl.SSLSocket, Callable[..., None] | None]:
    inner = getattr(context, "_ctx", None)
    if inner is not None:
        socket_class = getattr(inner, "sslsocket_class", None)
        api = sys.modules.get(type(context).__module__)
        configure = cast(
            Callable[[ssl.SSLContext], AbstractContextManager[None]] | None,
            getattr(api, "_configure_context", None),
        )
        verify = cast(Callable[..., None] | None, getattr(api, "_verify_peercerts", None))
        lock = getattr(context, "_ctx_lock", None)
        if (
            isinstance(socket_class, type)
            and socket_class.do_handshake is ssl.SSLSocket.do_handshake
            and lock is not None
            and callable(configure)
            and callable(verify)
        ):
            # truststore 0.10.4 проверяет сертификат до отложенного TLS handshake.
            with cast(AbstractContextManager[None], lock), configure(inner):
                wrapped = inner.wrap_socket(
                    transport, server_hostname=server_hostname, do_handshake_on_connect=False
                )
            return wrapped, verify
    return (
        context.wrap_socket(
            transport, server_hostname=server_hostname, do_handshake_on_connect=False
        ),
        None,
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
                sock, verify_peer = _wrap_tls_socket(self._tls_context, transport, self.host)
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
                if verify_peer is not None:
                    try:
                        verify_peer(sock, server_hostname=self.host)
                    except Exception:
                        sock.close()
                        raise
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


def _read_response(connection: _PublicHTTPS) -> http.client.HTTPResponse:
    sock = connection.sock
    if isinstance(sock, _TimedMixin):
        sock._header_deadline = min(
            time.monotonic() + HEADER_TIMEOUT, connection._started + DEADLINE
        )
    try:
        return connection.getresponse()
    except TimeoutError as error:
        raise _network(_HTTP_TIMEOUT) from error
    except (OSError, http.client.HTTPException) as error:
        raise _network(_HTTP_READ) from error
    finally:
        if isinstance(sock, _TimedMixin):
            sock._header_deadline = None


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
        if not re.fullmatch(r"\d{1,12}", length, re.ASCII):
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
