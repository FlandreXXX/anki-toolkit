"""Ограниченная загрузка метаданных и архивов по HTTPS."""

import http.client
import re
import socket
import ssl
import time
from concurrent.futures import Future, wait
from contextlib import closing, suppress
from ipaddress import ip_address
from threading import BoundedSemaphore, Event, Thread
from typing import IO, Protocol
from urllib.parse import quote, urljoin, urlsplit

from .archive import CHUNK
from .model import DictionaryError, ErrorKind, Operation, Progress

TIMEOUT = 8.0
DEADLINE = 60.0
REDIRECTS = 5
_POLL = 0.05
_DNS_SLOTS = BoundedSemaphore(4)

type _AddressInfo = tuple[
    socket.AddressFamily,
    socket.SocketKind,
    int,
    str,
    tuple[str, int] | tuple[str, int, int, int] | tuple[int, bytes],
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
        # Не разрешаем одноуровневые имена, к которым резолвер может прибавить локальный суффикс.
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
    operation.check()
    if not _DNS_SLOTS.acquire(blocking=False):
        raise OSError("Исчерпан лимит одновременных запросов DNS.")
    result: Future[list[_AddressInfo]] = Future()

    def resolve() -> None:
        try:
            result.set_result(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except BaseException as error:
            result.set_exception(error)
        finally:
            _DNS_SLOTS.release()

    # Системный резолвер может пережить отмену. Слот остаётся занят до его завершения.
    try:
        Thread(target=resolve, daemon=True).start()
    except BaseException:
        _DNS_SLOTS.release()
        raise
    while True:
        operation.check()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Истекло время разрешения DNS.")
        if wait((result,), timeout=min(remaining, _POLL)).done:
            operation.check()
            return result.result()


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
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Истекло время подключения.")
        sock = socket.socket(family, kind, protocol)
        try:
            sock.settimeout(remaining)
            sock.connect(address)
        except OSError as error:
            last_error = error
            sock.close()
        else:
            return sock
    raise last_error or OSError("DNS не вернул адресов")


class _PublicHTTPS(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, *, timeout: float, operation: Operation) -> None:
        super().__init__(host, port, timeout=timeout)
        self._connect_timeout = timeout
        self._operation = operation

    def connect(self) -> None:
        transport = _connect_public(self.host, self.port, self._connect_timeout, self._operation)
        try:
            context = ssl.create_default_context()
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            self.sock = context.wrap_socket(transport, server_hostname=self.host)
        except BaseException:
            transport.close()
            raise


def _budget(started: float) -> float:
    """Оставшееся время операции; истёкший бюджет не превращается в бесконечное ожидание."""
    remaining = DEADLINE - (time.monotonic() - started)
    if remaining <= 0:
        raise DictionaryError(ErrorKind.NETWORK, "Истекло время загрузки.")
    return min(TIMEOUT, remaining)


class PublicTransport:
    def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None:
        started = time.monotonic()
        live: list[socket.socket] = []
        failure: list[BaseException] = []
        finished = Event()

        def transfer() -> None:
            try:
                self._transfer(url, target, limit, started, operation, live)
            except BaseException as error:
                failure.append(error)
            finally:
                finished.set()

        thread = Thread(target=transfer, daemon=True)
        thread.start()
        # Единый абсолютный предел: ожидание ограничено сверху, а не суммой тайм-аутов
        # отдельных блокирующих операций. По истечении срока сокет закрывается,
        # поэтому медленная передача заголовков не продлевает операцию.
        # Любое прерывание, включая KeyboardInterrupt, сначала снимает передачу,
        # иначе рабочий поток продолжит писать в target после отмены команды.
        try:
            while not finished.wait(_POLL):
                operation.check()
                if time.monotonic() - started > DEADLINE:
                    raise DictionaryError(ErrorKind.NETWORK, "Истекло время загрузки.")
        except BaseException:
            _abort(live, finished, thread)
            raise
        if failure:
            raise failure[0]
        _budget(started)

    def _transfer(
        self,
        url: str,
        target: IO[bytes],
        limit: int,
        started: float,
        operation: Operation,
        live: list[socket.socket],
    ) -> None:
        try:
            for hop in range(REDIRECTS + 1):
                operation.check()
                host, port, path = _https_parts(url)
                connection = _PublicHTTPS(host, port, timeout=_budget(started), operation=operation)
                with closing(connection):
                    connection.connect()
                    sock = connection.sock
                    if sock is None:
                        raise OSError("Соединение не установлено.")
                    live[:] = [sock]
                    # Отмена во время рукопожатия: сокет уже опубликован, запрос не отправляем.
                    operation.check()
                    sock.settimeout(_budget(started))
                    connection.request(
                        "GET",
                        path,
                        headers={"User-Agent": "anki-toolkit", "Accept-Encoding": "identity"},
                    )
                    with connection.getresponse() as response:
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
                                ErrorKind.NETWORK, f"Сервер вернул HTTP {response.status}."
                            )
                        _receive(response, target, limit, started, operation)
                        return
        except (OSError, http.client.HTTPException, UnicodeError) as error:
            raise DictionaryError(
                ErrorKind.NETWORK, "Не удалось получить ответ по HTTPS."
            ) from error


def _abort(live: list[socket.socket], finished: Event, thread: Thread) -> None:
    """Снять блокирующее чтение и дождаться завершения рабочего потока."""
    for sock in live:
        with suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
        with suppress(OSError):
            sock.close()
    finished.wait(TIMEOUT)
    thread.join(_POLL)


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
