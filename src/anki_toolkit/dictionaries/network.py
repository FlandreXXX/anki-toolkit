"""Ограниченная загрузка метаданных и архивов по HTTPS."""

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
from typing import IO, Protocol, cast
from urllib.parse import quote, urljoin, urlsplit

from anki_toolkit.core.errors import Message

from .archive import CHUNK
from .model import DictionaryError, ErrorKind, Operation, Progress

TIMEOUT = 8.0
DEADLINE = 60.0
REDIRECTS = 5
_POLL = 0.05
_DNS_SLOTS = BoundedSemaphore(4)
_DNS_QUERY = """
import json, socket, sys
print(json.dumps(socket.getaddrinfo(sys.argv[1], int(sys.argv[2]), type=socket.SOCK_STREAM)))
"""
_CONNECT_PENDING = {
    errno.EALREADY,
    errno.EINPROGRESS,
    errno.EWOULDBLOCK,
    getattr(errno, "WSAEWOULDBLOCK", errno.EWOULDBLOCK),
}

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


def _unsafe() -> DictionaryError:
    return DictionaryError(ErrorKind.UNSAFE_URL, "Допускаются только публичные HTTPS-адреса.")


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
    except (ValueError, UnicodeError) as error:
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


def _resolve(host: str, port: int, deadline: float, operation: Operation) -> list[_AddressInfo]:
    while True:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Истекло время ожидания свободного слота DNS.")
        if _DNS_SLOTS.acquire(timeout=min(remaining, _POLL)):
            break
    # Системный getaddrinfo нельзя переносимо прервать в потоке.
    try:
        operation.check()
        if time.monotonic() >= deadline:
            raise TimeoutError("Истекло время ожидания свободного слота DNS.")
        # Относительный argv[0] указывает CPython каталог для поиска стандартной библиотеки.
        with subprocess.Popen(
            ["./python", "-I", "-S", "-c", _DNS_QUERY, host, str(port)],
            executable=sys.executable,
            cwd=Path(sys.executable).resolve().parent,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            try:
                while True:
                    operation.check()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Истекло время разрешения DNS.")
                    try:
                        output, _ = process.communicate(timeout=min(remaining, _POLL))
                    except subprocess.TimeoutExpired:
                        continue
                    break
                operation.check()
                if time.monotonic() >= deadline:
                    raise TimeoutError("Истекло время разрешения DNS.")
                if process.returncode:
                    raise OSError("Системному резолверу не удалось получить адреса.")
                return cast(
                    "list[_AddressInfo]",
                    [
                        (family, kind, proto, name, tuple(address))
                        for family, kind, proto, name, address in json.loads(output)
                    ],
                )
            finally:
                if process.returncode is None:
                    process.kill()
                    process.communicate()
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
                raise TimeoutError("Истекло время подключения.")
            _, ready, failed = select([], [sock], [sock], min(remaining, _POLL))
            if ready or failed:
                result = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                break
    if result:
        raise OSError(result, "Не удалось подключиться к адресу.")
    operation.check()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Истекло время подключения.")
    sock.settimeout(remaining)


def _connect_public(host: str, port: int, timeout: float, operation: Operation) -> socket.socket:
    # Суффикс точки запрещает подстановку поискового домена. Подключение использует
    # конкретный проверенный sockaddr, поэтому второго DNS-разрешения между проверкой и TCP нет.
    try:
        ip_address(host)
    except ValueError:
        host += "."
    deadline = time.monotonic() + timeout
    addresses = _resolve(host, port, deadline, operation)
    for _, _, _, _, address in addresses:
        _require_public(str(address[0]))
    last_error: OSError | None = None
    for family, kind, protocol, _, address in addresses:
        operation.check()
        if time.monotonic() >= deadline:
            raise TimeoutError("Истекло время подключения.")
        sock = socket.socket(family, kind, protocol)
        try:
            _connect(sock, address, deadline, operation)
        except OSError as error:
            last_error = error
            sock.close()
        except BaseException:
            sock.close()
            raise
        else:
            return sock
    raise last_error or OSError("DNS не вернул адресов")


def _budget(started: float) -> float:
    """Оставшееся время операции; истёкший бюджет не превращается в бесконечное ожидание."""
    remaining = DEADLINE - (time.monotonic() - started)
    if remaining <= 0:
        raise DictionaryError(ErrorKind.NETWORK, "Истекло время загрузки.")
    return min(TIMEOUT, remaining)


class _TimedTLS(ssl.SSLSocket):
    """Неблокирующий TLS с ожиданием, ограниченным для http.client и его буфера чтения."""

    _started: float
    _operation: Operation

    def handshake(self, started: float, operation: Operation) -> None:
        self._started = started
        self._operation = operation
        self.setblocking(False)
        self._retry(self.do_handshake, time.monotonic() + _budget(started))

    def _retry[T](self, step: Callable[[], T], deadline: float) -> T:
        while True:
            self._operation.check()
            _budget(self._started)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Истекло время операции TLS.")
            try:
                return step()
            except ssl.SSLWantReadError:
                select([self], [], [], min(_POLL, remaining))
            except ssl.SSLWantWriteError:
                select([], [self], [], min(_POLL, remaining))

    def recv_into(self, buffer: Buffer, nbytes: int | None = None, flags: int = 0) -> int:
        # HTTPResponse читает через socket.makefile(), который вызывает именно recv_into().
        receive = super().recv_into
        return self._retry(
            lambda: receive(buffer, nbytes, flags), time.monotonic() + _budget(self._started)
        )

    def sendall(self, data: Buffer, flags: int = 0) -> None:
        deadline = time.monotonic() + _budget(self._started)
        send = self.send
        with memoryview(data).cast("B") as view:
            sent = 0
            while sent < len(view):
                sent += self._retry(lambda offset=sent: send(view[offset:], flags), deadline)


class _PublicHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, *, started: float, operation: Operation) -> None:
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.sslsocket_class = _TimedTLS
        super().__init__(host, port, context=context)
        self._tls_context = context
        self._started = started
        self._operation = operation

    def connect(self) -> None:
        with closing(
            _connect_public(self.host, self.port, _budget(self._started), self._operation)
        ) as transport:
            sock = cast(
                _TimedTLS,
                self._tls_context.wrap_socket(
                    transport, server_hostname=self.host, do_handshake_on_connect=False
                ),
            )
            self.sock = sock
            sock.handshake(self._started, self._operation)


class PublicTransport:
    def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None:
        started = time.monotonic()
        try:
            for hop in range(REDIRECTS + 1):
                operation.check()
                _budget(started)
                host, port, path = _https_parts(url)
                with closing(
                    _PublicHTTPS(host, port, started=started, operation=operation)
                ) as connection:
                    connection.connect()
                    operation.check()
                    _budget(started)
                    connection.request(
                        "GET",
                        path,
                        headers={"User-Agent": "anki-toolkit", "Accept-Encoding": "identity"},
                    )
                    with connection.getresponse() as response:
                        operation.check()
                        _budget(started)
                        if response.status in {301, 302, 303, 307, 308}:
                            location = response.getheader("Location")
                            if not location or hop == REDIRECTS:
                                raise DictionaryError(
                                    ErrorKind.NETWORK, "Цепочка перенаправлений недопустима."
                                )
                            if "\\" in location or any(
                                not char.isprintable() or char.isspace() for char in location
                            ):
                                raise _unsafe()
                            url = urljoin(url, location)
                            validate_url(url)
                            continue
                        if response.status != 200:
                            raise DictionaryError(
                                ErrorKind.NETWORK,
                                Message(
                                    "Сервер вернул HTTP {status}.", {"status": response.status}
                                ),
                            )
                        _receive(response, target, limit, started, operation)
                break
            operation.check()
            _budget(started)
        except (OSError, http.client.HTTPException, UnicodeError) as error:
            raise DictionaryError(
                ErrorKind.NETWORK, "Не удалось получить ответ по HTTPS."
            ) from error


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
