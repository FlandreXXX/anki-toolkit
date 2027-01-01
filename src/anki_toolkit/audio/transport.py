"""Раздельные каналы API и публичных загрузок."""

import contextlib
import errno
import hashlib
import json
import re
import select
import socket
import ssl
import string
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException, HTTPSConnection, IncompleteRead
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from typing import Any, cast
from urllib.error import HTTPError
from urllib.parse import quote, urljoin, urlsplit, urlunparse
from urllib.request import (
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    Request,
    build_opener,
    proxy_bypass,
)
from uuid import uuid4

from anki_toolkit.core.config import canonical_ip_address

CHUNK = 1024**2
LIMIT = 128 * 1024**2
MODEL_LIMIT = 2 * 1024**3
DOWNLOAD_BUDGET = 1800.0
UPLOAD_BUDGET = 300.0
SOCKET_POLL_INTERVAL = 0.05
MAX_REDIRECTS = 10
MAX_REPEATS = 4
DETAIL_LIMIT = 500
ERROR_BODY_LIMIT = 4096
LOOPBACK_HOST = "127.0.0.1"
HTTP_SCHEME = "http"
CONNECT_PROBE_TIMEOUT = 0.5
LOCALHOST_TIMEOUT = 5.0
DNS_WORKERS = 4
LIMIT_ERROR = "Превышено ограничение объёма или времени загрузки"
API_ERROR = "Ожидался JSON AivisSpeech в пределах 128 МиБ"
API_INCOMPLETE = "Ответ API получен не полностью: размер не совпадает с Content-Length"
UNREACHABLE = "Нет соединения. Проверьте адрес, сеть и тайм-аут"
TRUNCATED_MESSAGE = "Файл загружен не полностью"
CANCELLED_MESSAGE = "Операция отменена"
_DIGEST_RE = re.compile(r"[0-9a-fA-F]{64}")
_ASCII_DIGITS_RE = re.compile(r"\d+", re.ASCII)
_DNS_SLOTS = threading.BoundedSemaphore(DNS_WORKERS)
_DNS_QUEUE: SimpleQueue[tuple[Future[Any], str, int]] = SimpleQueue()
_DNS_LOCK = threading.Lock()
_DNS_STARTED = False
_CONNECT_PENDING = frozenset(
    {
        errno.EINPROGRESS,
        errno.EWOULDBLOCK,
        errno.EALREADY,
        getattr(errno, "WSAEWOULDBLOCK", errno.EWOULDBLOCK),
    }
)
_ACTION_LABELS = {
    "add": "установку модели",
    "install": "установку модели",
    "update": "обновление модели",
    "delete": "удаление модели",
    "load": "загрузку модели в память",
    "unload": "выгрузку модели из памяти",
    "list": "получение списка моделей",
    "info": "получение сведений о модели",
    "check": "проверку обновления модели",
    "probe": "проверку API",
    "audio_query": "анализ текста",
    "accent_phrases": "разбор акцента",
    "synthesis": "синтез речи",
    "api": "запрос API",
}
AUDIO_REASONS = frozenset(
    {
        "audioHubChanged",
        "audioHubMetadata",
        "audioCatalogMissing",
        "audioCatalogInvalid",
        "audioHubUnavailable",
        "audioHubHttp",
        "audioDownloadUnavailable",
        "audioDownloadHttp",
        "audioManifestMismatch",
        "audioManifestInvalid",
        "audioPendingModel",
        "audioStyleMissing",
        "audioVoiceUnavailable",
    }
)


class AudioError(Exception):
    def __init__(self, kind: str, message: str, reason: str | None = None):
        super().__init__(message)
        self.kind = kind
        self.reason = reason

    @property
    def reason(self) -> str | None:
        return self._reason

    @reason.setter
    def reason(self, value: str | None) -> None:
        if value is not None and value not in AUDIO_REASONS:
            raise ValueError(f"Неизвестная причина аудиоошибки: {value}")
        self._reason = value


@dataclass(frozen=True)
class Progress:
    stage: str
    completed: int = 0
    total: int | None = None


Notify = Callable[[Progress], None]


def _connect_probe(
    family: int, socktype: int, proto: int, sockaddr: Any, timeout: float = CONNECT_PROBE_TIMEOUT
) -> bool:
    try:
        with socket.socket(family, socktype, proto) as sock:
            sock.settimeout(timeout)
            sock.connect(sockaddr)
    except OSError:
        return False
    return True


def _normalize_peer_ip(family: int, ip: str) -> str:
    if family != socket.AF_INET6:
        return ip
    try:
        return str(canonical_ip_address(ip))
    except ValueError:
        return ip


def _fallback_peer(addresses: list[tuple[int, int, int, str, Any]], port: int) -> tuple[str, int]:
    for _, _, _, ip, _ in addresses:
        if ip == LOOPBACK_HOST:
            return ip, port
    return (addresses[0][3], port) if addresses else (LOOPBACK_HOST, port)


def _localhost_peer(
    port: int, cancel: Event | None = None, deadline: float | None = None
) -> tuple[str, int]:
    """Фактический адрес, к которому подключится localhost в порядке getaddrinfo."""
    limit = time.monotonic() + LOCALHOST_TIMEOUT if deadline is None else deadline
    state = _DeadlineState(limit, cancel)
    try:
        try:
            infos = _resolve_addresses("localhost", port, state)
        except _Deadline:
            raise
        except OSError:
            return LOOPBACK_HOST, port
        addresses: list[tuple[int, int, int, str, Any]] = []
        for family, socktype, proto, _, sockaddr in infos:
            if family not in (socket.AF_INET, socket.AF_INET6) or not sockaddr:
                continue
            ip = _normalize_peer_ip(family, str(sockaddr[0]))
            addresses.append((family, socktype, proto, ip, sockaddr))
        for family, socktype, proto, ip, sockaddr in addresses:
            remaining = state.remaining()
            if _connect_probe(
                family, socktype, proto, sockaddr, min(CONNECT_PROBE_TIMEOUT, remaining)
            ):
                return ip, port
        state.remaining()
        return _fallback_peer(addresses, port)
    except _Deadline as exc:
        raise AudioError("unavailable", UNREACHABLE) from exc


def endpoint_peer(
    endpoint: str, *, cancel: Event | None = None, deadline: float | None = None
) -> tuple[str, int] | None:
    """Адрес и порт локального HTTP API; None для внешних и HTTPS-адресов."""
    try:
        parsed = urlsplit(endpoint)
        host = parsed.hostname
        if parsed.scheme.lower() != HTTP_SCHEME or not host:
            return None
        port = parsed.port or 80
    except ValueError:
        return None
    if host.lower() == "localhost":
        return _localhost_peer(port, cancel=cancel, deadline=deadline)
    try:
        address = canonical_ip_address(host)
    except ValueError:
        return None
    if not address.is_loopback:
        return None
    return str(address), port


def pinned_endpoint(endpoint: str, peer: tuple[str, int] | None) -> str:
    if peer is None:
        return endpoint
    host, port = peer
    if ":" in host:
        host = f"[{host}]"
    return f"{HTTP_SCHEME}://{host}:{port}"


def canonical_endpoint(
    endpoint: str, *, cancel: Event | None = None, deadline: float | None = None
) -> str:
    """Устойчивая идентичность локального экземпляра для кэша и сетевых запросов."""
    return pinned_endpoint(endpoint, endpoint_peer(endpoint, cancel=cancel, deadline=deadline))


class _Deadline(TimeoutError):
    """Истёк единый срок сетевой операции."""


def _check_cancelled(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)


class _DeadlineState:
    __slots__ = ("_started", "cancel", "on_start", "value")

    def __init__(
        self,
        value: float,
        cancel: Event | None = None,
        on_start: Callable[[], None] | None = None,
    ):
        self.value = value
        self.cancel = cancel
        self.on_start = on_start
        self._started = False

    def remaining(self) -> float:
        _check_cancelled(self.cancel)
        left = self.value - time.monotonic()
        if left <= 0:
            raise _Deadline("Истёк срок операции")
        return left

    def started(self) -> None:
        if self._started:
            return
        self._started = True
        if self.on_start is not None:
            self.on_start()


def _dns_worker() -> None:
    while True:
        future, host, port = _DNS_QUEUE.get()
        try:
            result = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        except Exception as exc:
            future.set_result((None, exc))
        else:
            future.set_result((result, None))
        finally:
            _DNS_SLOTS.release()


def _start_dns_workers() -> None:
    global _DNS_STARTED
    with _DNS_LOCK:
        if _DNS_STARTED:
            return
        for index in range(DNS_WORKERS):
            threading.Thread(
                target=_dns_worker, daemon=True, name=f"anki-toolkit-dns-{index}"
            ).start()
        _DNS_STARTED = True


def _resolve_addresses(host: str, port: int, state: _DeadlineState) -> Any:
    _start_dns_workers()
    while not _DNS_SLOTS.acquire(timeout=min(SOCKET_POLL_INTERVAL, state.remaining())):
        state.remaining()
    future: Future[Any] = Future()
    _DNS_QUEUE.put((future, host, port))
    while True:
        remaining = state.remaining()
        try:
            addresses, error = future.result(timeout=min(SOCKET_POLL_INTERVAL, remaining))
        except TimeoutError:
            continue
        if error is not None:
            raise error
        return addresses


class _TimedMixin:
    """Неблокирующие приём и отправка с одним сроком на всю операцию."""

    _deadline_state: _DeadlineState

    def _wait_ready(self, reading: bool) -> None:
        state = self._deadline_state
        while True:
            remaining = state.remaining()
            timeout = min(remaining, SOCKET_POLL_INTERVAL)
            socket_self = cast(Any, self)
            if reading:
                ready, _, _ = select.select([socket_self], [], [], timeout)
            else:
                _, ready, _ = select.select([], [socket_self], [], timeout)
            if ready:
                return

    def recv_into(self, buffer: Any, nbytes: int | None = None, flags: int = 0) -> int:
        state = self._deadline_state
        receive = cast(Any, super()).recv_into
        length = len(buffer) if nbytes is None else nbytes
        while True:
            state.remaining()
            try:
                return receive(buffer, length, flags)
            except (BlockingIOError, InterruptedError):
                self._wait_ready(True)
            except ssl.SSLWantReadError:
                self._wait_ready(True)
            except ssl.SSLWantWriteError:
                self._wait_ready(False)

    def sendall(self, data: Any, flags: int = 0) -> None:
        state = self._deadline_state
        send = cast(Any, self).send
        with memoryview(data).cast("B") as view:
            sent = 0
            while sent < len(view):
                state.remaining()
                try:
                    count = send(view[sent:], flags)
                except (BlockingIOError, InterruptedError, ssl.SSLWantWriteError):
                    self._wait_ready(False)
                    continue
                except ssl.SSLWantReadError:
                    self._wait_ready(True)
                    continue
                if count <= 0:
                    raise BrokenPipeError("Соединение закрыто")
                sent += count


class _TimedSocket(_TimedMixin, socket.socket):
    pass


class _TimedTLS(_TimedMixin, ssl.SSLSocket):
    pass


def _wait_connected(sock: _TimedSocket, state: _DeadlineState) -> None:
    while True:
        remaining = state.remaining()
        _, writable, failed = select.select(
            [], [sock], [sock], min(remaining, SOCKET_POLL_INTERVAL)
        )
        if not (writable or failed):
            continue
        error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        if error:
            raise OSError(error, "Не удалось подключиться")
        return


def _connect_one(
    family: int, socktype: int, proto: int, address: Any, state: _DeadlineState
) -> _TimedSocket:
    sock = _TimedSocket(family, socktype, proto)
    sock._deadline_state = state
    try:
        sock.setblocking(False)
        result = sock.connect_ex(address)
        if result != 0:
            if result not in _CONNECT_PENDING:
                raise OSError(result, "Не удалось подключиться")
            _wait_connected(sock, state)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return sock
    except BaseException:
        sock.close()
        raise


def _connect_socket(host: str, port: int, state: _DeadlineState) -> _TimedSocket:
    # Системное разрешение имени не прерывается, поэтому ждём его с тем же
    # сроком и сигналом отмены, что и остальную сетевую операцию.
    try:
        addresses = _resolve_addresses(host, port, state)
    except OSError as error:
        raise AudioError("unavailable", UNREACHABLE) from error
    last_error: OSError | None = None
    for family, socktype, proto, _, address in addresses:
        state.remaining()
        try:
            return _connect_one(family, socktype, proto, address, state)
        except OSError as exc:
            last_error = exc
    raise OSError(last_error.errno if last_error else None, UNREACHABLE) from last_error


def _tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.sslsocket_class = _TimedTLS
    return context


def _wrap_tls(
    context: ssl.SSLContext,
    raw: _TimedSocket,
    server_hostname: str,
    state: _DeadlineState,
) -> ssl.SSLSocket:
    context.sslsocket_class = _TimedTLS
    tls = context.wrap_socket(raw, server_hostname=server_hostname, do_handshake_on_connect=False)
    tls._deadline_state = state  # type: ignore[attr-defined]
    tls.setblocking(False)
    try:
        while True:
            state.remaining()
            try:
                tls.do_handshake()
                return tls
            except ssl.SSLWantReadError:
                select.select([tls], [], [], min(state.remaining(), SOCKET_POLL_INTERVAL))
            except ssl.SSLWantWriteError:
                select.select([], [tls], [], min(state.remaining(), SOCKET_POLL_INTERVAL))
    except BaseException:
        tls.close()
        raise


class _HTTPConnection(HTTPConnection):
    _deadline_state: _DeadlineState

    def send(self, data: Any) -> None:
        super().send(data)
        self._deadline_state.started()

    def connect(self) -> None:
        self.sock = _connect_socket(self.host, self.port, self._deadline_state)
        with contextlib.suppress(OSError):
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        connection = cast(Any, self)
        if connection._tunnel_host:
            connection._tunnel()


class _HTTPSConnection(HTTPSConnection):
    _deadline_state: _DeadlineState

    def send(self, data: Any) -> None:
        super().send(data)
        self._deadline_state.started()

    def connect(self) -> None:
        raw = _connect_socket(self.host, self.port, self._deadline_state)
        with contextlib.suppress(OSError):
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = raw
        try:
            connection = cast(Any, self)
            if connection._tunnel_host:
                connection._tunnel()
            server_hostname = connection._tunnel_host or self.host
            self.sock = _wrap_tls(connection._context, raw, server_hostname, self._deadline_state)
        except BaseException:
            raw.close()
            raise


def _http_class(state: _DeadlineState) -> type[HTTPConnection]:
    class Connection(_HTTPConnection):
        _deadline_state = state

    return Connection


def _https_class(state: _DeadlineState) -> type[HTTPSConnection]:
    class Connection(_HTTPSConnection):
        _deadline_state = state

    return Connection


class _Redirect(HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS
    max_repeats = MAX_REPEATS

    def __init__(self, public: bool, deadline: float | None = None):
        self.public = public
        self.deadline = deadline

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.public or urlsplit(newurl).scheme != "https":
            raise AudioError("redirect", "Перенаправление запрещено")
        if self.deadline is not None:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise AudioError("unavailable", UNREACHABLE)
            current = req.timeout
            req.timeout = remaining if current is None else min(current, remaining)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

    def http_error_302(self, req, fp, code, msg, headers):
        if "location" in headers:
            newurl = headers["location"]
        elif "uri" in headers:
            newurl = headers["uri"]
        else:
            fp.close()
            return None
        parts = urlsplit(newurl)
        if parts.scheme not in ("http", "https", "ftp", ""):
            fp.close()
            raise AudioError("redirect", "Перенаправление запрещено")
        if not parts.path and parts.netloc:
            parts = parts._replace(path="/")
            newurl = urlunparse(parts)
        newurl = quote(newurl, encoding="iso-8859-1", safe=string.punctuation)
        newurl = urljoin(req.full_url, newurl)
        try:
            new = self.redirect_request(req, fp, code, msg, headers, newurl)
            if new is None:
                fp.close()
                return None
            request_any = cast(Any, req)
            new_any = cast(Any, new)
            if hasattr(request_any, "redirect_dict"):
                visited = new_any.redirect_dict = request_any.redirect_dict
                if (
                    visited.get(newurl, 0) >= self.max_repeats
                    or len(visited) >= self.max_redirections
                ):
                    raise AudioError("redirect", "Слишком много перенаправлений")
            else:
                visited = new_any.redirect_dict = request_any.redirect_dict = {}
            visited[newurl] = visited.get(newurl, 0) + 1
        except BaseException:
            fp.close()
            raise
        fp.close()
        return self.parent.open(new, timeout=req.timeout)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class _Proxy(ProxyHandler):
    def proxy_open(self, req, proxy, type):
        if req.host and proxy_bypass(req.host):
            return None
        match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://", proxy)
        scheme = match.group(1) if match else type
        if scheme.lower() == "https":
            raise AudioError(
                "proxy",
                "HTTPS-прокси не поддерживается. Используйте HTTP-прокси или прямое подключение",
            )
        return super().proxy_open(req, proxy, type)


class _TimedHTTPHandler(HTTPHandler):
    def __init__(self, state: _DeadlineState):
        super().__init__()
        self._deadline_state = state

    def http_open(self, req):
        return self.do_open(_http_class(self._deadline_state), req)


class _TimedHTTPSHandler(HTTPSHandler):
    def __init__(self, state: _DeadlineState):
        super().__init__(context=_tls_context())
        self._deadline_state = state

    def https_open(self, req):
        context = cast(Any, self)._context
        return self.do_open(_https_class(self._deadline_state), req, context=context)


def _sanitize_detail(raw: bytes) -> str:
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return ""
    if not isinstance(data, dict):
        return ""
    detail = data.get("detail")
    if detail is None:
        return ""
    if not isinstance(detail, str):
        try:
            detail = json.dumps(detail, ensure_ascii=False)
        except (TypeError, ValueError, RecursionError):
            return ""
    text = "".join(char if char.isprintable() and char not in "\r\n\t" else " " for char in detail)
    text = " ".join(text.split())
    return text[:DETAIL_LIMIT].strip()


def _download_http_message(code: int) -> str:
    if code == 404:
        return "Сервер загрузки не нашёл файл (HTTP 404)"
    if code in (401, 403):
        return f"Сервер загрузки запретил доступ (HTTP {code})"
    if code >= 500:
        return f"Сервер загрузки временно недоступен (HTTP {code})"
    return f"Сервер загрузки отклонил запрос (HTTP {code})"


def _public_http_message(code: int, operation: str) -> str:
    if operation == "hub":
        if code == 404:
            return "AivisHub не нашёл модель (HTTP 404)"
        return f"AivisHub не смог выдать сведения о модели (HTTP {code})"
    if operation == "release":
        return f"GitHub Releases недоступен (HTTP {code})"
    if operation == "download":
        return _download_http_message(code)
    return f"Внешний сервис вернул ошибку HTTP {code}"


def _api_not_found(operation: str, label: str) -> str:
    model_operations = ("add", "install", "update", "delete", "load", "unload", "info", "check")
    if operation in model_operations:
        return (
            f"Движок не нашёл модель (HTTP 404) при операции «{label}». "
            "Проверьте UUID и установленные модели"
        )
    return f"Движок не нашёл запрошенный ресурс API (HTTP 404) при операции «{label}»"


def _api_unprocessable(operation: str, label: str) -> str:
    hints = {
        "add": "Проверьте формат AIVMX, архитектуру и версию манифеста",
        "install": "Проверьте формат AIVMX, архитектуру и версию манифеста",
        "update": "Возможно, новая версия недоступна или несовместима",
        "delete": "Возможно, модель обязательна или защищена от удаления",
        "load": "Проверьте файл модели и доступную память",
        "unload": "Проверьте состояние модели в движке",
    }
    hint = hints.get(operation)
    base = f"Движок отклонил {label} (HTTP 422)"
    return f"{base}. {hint}" if hint else base


def _api_denied(code: int, operation: str, label: str) -> str:
    if operation == "delete":
        return (
            f"Движок запретил удаление модели (HTTP {code}). "
            "Возможно, она обязательна или это последняя установленная модель"
        )
    return f"Движок отклонил {label} (HTTP {code}). Проверьте ограничения API и права доступа"


def _api_http_message(code: int, operation: str) -> str:
    label = _ACTION_LABELS.get(operation, "запрос API")
    if code == 404:
        return _api_not_found(operation, label)
    if code == 422:
        return _api_unprocessable(operation, label)
    if code in (400, 403, 409):
        return _api_denied(code, operation, label)
    if code == 401:
        return f"Движок требует авторизацию для операции «{label}» (HTTP 401)"
    if code >= 500:
        return (
            f"Внутренняя ошибка движка (HTTP {code}) при операции «{label}». "
            "Повторите позже и проверьте engine.log"
        )
    return f"Движок вернул ошибку HTTP {code} при операции «{label}»"


def _primary_http_message(code: int, operation: str, public: bool) -> str:
    if public:
        return _public_http_message(code, operation)
    return _api_http_message(code, operation)


def _http_message(code: int, operation: str, public: bool, detail: str) -> str:
    primary = _primary_http_message(code, operation, public)
    if detail:
        primary = primary.rstrip(".") + f". Сведения сервера: {detail}"
    return primary


def _network_reason(operation: str, public: bool) -> str | None:
    if not public:
        return None
    return {
        "hub": "audioHubUnavailable",
        "download": "audioDownloadUnavailable",
    }.get(operation)


def _http_reason(operation: str, public: bool, code: int) -> str | None:
    if not public:
        return None
    if operation == "hub":
        return "audioCatalogMissing" if code == 404 else "audioHubHttp"
    if operation == "download":
        return "audioDownloadHttp"
    return None


def _incompatible_reason(operation: str, public: bool) -> str | None:
    return "audioCatalogInvalid" if public and operation == "hub" else None


def _enrich_reason(error: AudioError, operation: str, public: bool) -> None:
    if error.reason is not None:
        return
    if error.kind == "unavailable":
        error.reason = _network_reason(operation, public)
    elif error.kind == "incompatible":
        error.reason = _incompatible_reason(operation, public)


def _open(
    request: Request,
    timeout: float,
    public: bool,
    deadline: float | None = None,
    cancel: Event | None = None,
    on_start: Callable[[], None] | None = None,
):
    state = _DeadlineState(
        deadline if deadline is not None else time.monotonic() + timeout,
        cancel,
        on_start,
    )
    operation = str(getattr(request, "operation", "api"))
    handlers = [
        _Proxy(None if public else {}),
        _Redirect(public, deadline),
        _TimedHTTPHandler(state),
        _TimedHTTPSHandler(state),
    ]
    try:
        opener = build_opener(*handlers)
        return opener.open(request, timeout=min(timeout, state.remaining()))
    except HTTPError as exc:
        with exc:
            raw = b""
            if exc.fp is not None:
                try:
                    raw = exc.read(ERROR_BODY_LIMIT)
                except (OSError, HTTPException):
                    raw = b""
            if time.monotonic() >= state.value:
                raise AudioError(
                    "unavailable", UNREACHABLE, reason=_network_reason(operation, public)
                ) from exc
            detail = _sanitize_detail(raw)
            raise AudioError(
                "http",
                _http_message(exc.code, operation, public, detail),
                reason=_http_reason(operation, public, exc.code),
            ) from exc
    except AudioError as exc:
        _enrich_reason(exc, operation, public)
        raise
    except _Deadline as exc:
        raise AudioError(
            "unavailable", UNREACHABLE, reason=_network_reason(operation, public)
        ) from exc
    except (OSError, HTTPException) as exc:
        raise AudioError(
            "unavailable", UNREACHABLE, reason=_network_reason(operation, public)
        ) from exc


def request(
    url: str,
    method: str = "GET",
    *,
    timeout: float = 10,
    public: bool = False,
    body: Iterator[bytes] | bytes | None = None,
    binary: bool = False,
    headers: dict[str, str] | None = None,
    operation: str = "api",
    cancel: Event | None = None,
    on_start: Callable[[], None] | None = None,
) -> Any:
    _check_cancelled(cancel)
    deadline = time.monotonic() + timeout
    req_any = cast(Any, Request(url, data=body, headers=headers or {}, method=method))
    req_any.operation = operation
    req = cast(Request, req_any)
    try:
        with _open(req, timeout, public, deadline, cancel, on_start) as response:
            if response.status == 204:
                _check_cancelled(cancel)
                if time.monotonic() >= deadline:
                    raise AudioError(
                        "unavailable", UNREACHABLE, reason=_network_reason(operation, public)
                    )
                return None
            try:
                raw = _read_api(response, deadline, cancel)
            except AudioError as exc:
                _enrich_reason(exc, operation, public)
                raise
    finally:
        close = getattr(body, "close", None)
        if callable(close):
            close()
    _check_cancelled(cancel)
    if time.monotonic() >= deadline:
        raise AudioError("unavailable", UNREACHABLE, reason=_network_reason(operation, public))
    if binary:
        return raw
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        error = AudioError("incompatible", API_ERROR)
        _enrich_reason(error, operation, public)
        raise error from exc
    if time.monotonic() >= deadline:
        raise AudioError("unavailable", UNREACHABLE, reason=_network_reason(operation, public))
    return data


def _download_open(req: Request, deadline: float, cancel: Event | None = None) -> Any:
    try:
        return _open(req, DOWNLOAD_BUDGET, True, deadline, cancel)
    except AudioError as exc:
        if exc.kind == "unavailable" and time.monotonic() >= deadline:
            raise _limit() from exc
        raise


def _download_total(response: Any, size: int | None, limit: int) -> int | None:
    length = response.headers.get("Content-Length")
    if length is not None:
        if not length.isdigit():
            raise AudioError("truncated", "Некорректный размер загрузки")
        total = int(length)
    else:
        total = size
    if total is not None and not 0 < total <= limit:
        raise AudioError("size", "Недопустимый размер загрузки")
    return total


def _read_download(
    response: Any,
    out: Any,
    total: int | None,
    notify: Notify,
    deadline: float,
    limit: int,
    actual: Any,
    cancel: Event | None = None,
) -> int:
    count = 0
    while chunk := _read_chunk(response, deadline, cancel):
        count += len(chunk)
        if count > limit:
            raise _limit()
        if time.monotonic() >= deadline:
            raise _limit()
        actual.update(chunk)
        out.write(chunk)
        notify(Progress("Загрузка", count, total))
    return count


def _confirm_download(
    count: int,
    size: int | None,
    total: int | None,
    digest: str | None,
    actual: Any,
) -> None:
    if not count:
        raise AudioError("truncated", TRUNCATED_MESSAGE)
    if size is not None and size != count:
        raise AudioError("truncated", TRUNCATED_MESSAGE)
    if total is not None and total != count:
        raise AudioError("truncated", TRUNCATED_MESSAGE)
    if digest is not None and digest.lower() != actual.hexdigest():
        raise AudioError("checksum", "Не совпадает SHA-256")


def download(
    url: str,
    target: Path,
    notify: Notify,
    *,
    digest: str | None = None,
    size: int | None = None,
    limit: int = MODEL_LIMIT,
    cancel: Event | None = None,
) -> None:
    _check_cancelled(cancel)
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username is not None:
        raise AudioError("source", "Нужна прямая ссылка HTTPS")
    if size is not None and (type(size) is not int or size <= 0):
        raise AudioError("size", "Недопустимый ожидаемый размер загрузки")
    if digest is not None and (not isinstance(digest, str) or not _DIGEST_RE.fullmatch(digest)):
        raise AudioError("checksum", "Некорректная контрольная сумма SHA-256")
    actual = hashlib.sha256()
    deadline = time.monotonic() + DOWNLOAD_BUDGET
    created = False
    req_any = cast(Any, Request(url))
    req_any.operation = "download"
    req = cast(Request, req_any)
    try:
        response = _download_open(req, deadline, cancel)
        with response, target.open("xb") as out:
            created = True
            total = _download_total(response, size, limit)
            count = _read_download(response, out, total, notify, deadline, limit, actual, cancel)
        if time.monotonic() >= deadline:
            raise _limit()
        _confirm_download(count, size, total, digest, actual)
    except BaseException as exc:
        if created:
            target.unlink(missing_ok=True)
        if isinstance(exc, AudioError):
            _enrich_reason(exc, "download", True)
        raise


def _set_timeout(response: Any, timeout: float) -> None:
    raw = getattr(getattr(response, "fp", None), "raw", None)
    sock = getattr(raw, "_sock", None)
    if sock is not None and not isinstance(sock, _TimedMixin):
        sock.settimeout(max(0.01, timeout))


def _limit() -> AudioError:
    return AudioError("limit", LIMIT_ERROR)


def _read_chunk(response: Any, deadline: float, cancel: Event | None = None) -> bytes:
    _check_cancelled(cancel)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _limit()
    _set_timeout(response, remaining)
    try:
        chunk = response.read1(CHUNK)
    except TimeoutError as exc:
        raise _limit() from exc
    except IncompleteRead as exc:
        if time.monotonic() >= deadline:
            raise _limit() from exc
        raise AudioError("truncated", TRUNCATED_MESSAGE) from exc
    except (OSError, HTTPException) as exc:
        if time.monotonic() >= deadline:
            raise _limit() from exc
        raise AudioError("unavailable", UNREACHABLE) from exc
    if chunk and time.monotonic() >= deadline:
        raise _limit()
    return chunk


def _api_content_length(response: Any) -> int | None:
    headers = getattr(response, "headers", None)
    getter = getattr(headers, "get", None)
    raw_length = getter("Content-Length") if callable(getter) else None
    if raw_length is None:
        return None
    if not isinstance(raw_length, str) or _ASCII_DIGITS_RE.fullmatch(raw_length) is None:
        raise AudioError("incompatible", API_ERROR)
    try:
        declared = int(raw_length)
    except ValueError as exc:
        raise AudioError("incompatible", API_ERROR) from exc
    if declared > LIMIT:
        raise AudioError("incompatible", API_ERROR)
    return declared


def _api_chunk_size(declared: int | None, received: int) -> int:
    if declared is None:
        return CHUNK
    return min(CHUNK, declared - received)


def _read_api_chunk(
    response: Any, size: int, deadline: float, cancel: Event | None = None
) -> bytes:
    _check_cancelled(cancel)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise AudioError("unavailable", UNREACHABLE)
    _set_timeout(response, remaining)
    try:
        return response.read1(size)
    except IncompleteRead as exc:
        if time.monotonic() >= deadline:
            raise AudioError("unavailable", UNREACHABLE) from exc
        raise AudioError("unavailable", API_INCOMPLETE) from exc
    except (OSError, HTTPException) as exc:
        raise AudioError("unavailable", UNREACHABLE) from exc


def _check_api_eof(
    declared: int | None,
    received: int,
    deadline: float,
    cancel: Event | None = None,
) -> None:
    _check_cancelled(cancel)
    if time.monotonic() >= deadline:
        raise AudioError("unavailable", UNREACHABLE)
    if declared is not None and received < declared:
        raise AudioError("unavailable", API_INCOMPLETE)


def _check_api_received(declared: int | None, received: int) -> None:
    if declared is not None and received > declared:
        raise AudioError("unavailable", API_INCOMPLETE)
    if received > LIMIT:
        raise AudioError("incompatible", API_ERROR)


def _read_api_body(
    response: Any,
    declared: int | None,
    deadline: float,
    cancel: Event | None = None,
) -> bytearray:
    data = bytearray()
    while declared is None or len(data) < declared:
        chunk = _read_api_chunk(response, _api_chunk_size(declared, len(data)), deadline, cancel)
        if not chunk:
            _check_api_eof(declared, len(data), deadline, cancel)
            break
        data.extend(chunk)
        _check_api_received(declared, len(data))
    return data


def _read_api(response: Any, deadline: float, cancel: Event | None = None) -> bytes:
    declared = _api_content_length(response)
    data = _read_api_body(response, declared, deadline, cancel)
    if time.monotonic() >= deadline:
        raise AudioError("unavailable", UNREACHABLE)
    if declared is not None and len(data) != declared:
        raise AudioError("unavailable", API_INCOMPLETE)
    return bytes(data)


def upload(
    endpoint: str,
    file: Path,
    notify: Notify,
    *,
    cancel: Event | None = None,
    on_start: Callable[[], None] | None = None,
) -> None:
    boundary = uuid4().hex
    start = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        'filename="model.aivmx"\r\nContent-Type: application/octet-stream\r\n\r\n'
    ).encode()
    end = f"\r\n--{boundary}--\r\n".encode()
    size = file.stat().st_size
    if file.suffix.lower() != ".aivmx" or not file.is_file() or not 0 < size <= MODEL_LIMIT:
        raise AudioError("model", "Нужен непустой файл .aivmx до 2 ГиБ")

    def chunks() -> Iterator[bytes]:
        _check_cancelled(cancel)
        yield start
        sent = 0
        with file.open("rb") as stream:
            while chunk := stream.read(CHUNK):
                _check_cancelled(cancel)
                sent += len(chunk)
                if sent > size:
                    raise AudioError("model", "Размер модели изменился при чтении")
                yield chunk
                notify(Progress("Передача модели", sent, size))
        if sent != size:
            raise AudioError("model", "Размер модели изменился при чтении")
        yield end

    request(
        endpoint + "/aivm_models/install",
        "POST",
        timeout=UPLOAD_BUDGET,
        body=chunks(),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(start) + size + len(end)),
        },
        operation="install",
        cancel=cancel,
        on_start=on_start,
    )
