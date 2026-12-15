"""Детерминированные проверки сетевой политики словарного транспорта."""

import base64
import json
import socket
import ssl
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from select import select
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
from typing import Any

import pytest

from anki_toolkit.dictionaries import (
    DictionaryError,
    DictionaryService,
    ErrorKind,
    Operation,
    network,
)
from anki_toolkit.dictionaries import proxy as proxy_policy

from .dictionary_fixtures import archive, index, pitch

CERTS = Path(__file__).with_name("certs")


@contextmanager
def _closing(*sockets: socket.socket) -> Iterator[None]:
    try:
        yield
    finally:
        for item in sockets:
            with suppress(OSError):
                item.close()


def _relay(client: socket.socket, upstream: socket.socket, stop: Event) -> None:
    with _closing(client, upstream):
        while not stop.is_set():
            readable, _, _ = select([client, upstream], [], [], 0.05)
            for source in readable:
                try:
                    data = source.recv(65536)
                except OSError:
                    return
                if not data:
                    return
                target = upstream if source is client else client
                try:
                    target.sendall(data)
                except OSError:
                    return


class _TLSServer:
    def __init__(self) -> None:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.requests.append((self.path, self.headers.get("Host")))
                status, body, headers = server.routes.get(self.path, (404, b"", {}))
                if isinstance(body, str):
                    body = body.encode()
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        class Server(ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

            def get_request(self):
                sock, address = super().get_request()
                wrapped = server.context.wrap_socket(sock, server_side=True)
                return wrapped, address

            def handle_error(self, request, client_address) -> None:
                pass

        self.routes: dict[str, tuple[int, bytes, dict[str, str]]] = {}
        self.requests: list[tuple[str, str | None]] = []
        self.sni: list[str | None] = []
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(CERTS / "server.pem", CERTS / "server.key")
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2

        def remember_sni(_sock, name: str | None, _context) -> None:
            self.sni.append(name)
            return None

        self.context.sni_callback = remember_sni
        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.thread = Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.thread.join(5)
        self.server.server_close()


class _ProxyServer:
    """Минимальный наблюдаемый HTTP CONNECT или SOCKS5 прокси для тестов."""

    def __init__(
        self,
        kind: str,
        *,
        username: str | None = None,
        password: str | None = None,
        reject: bool = False,
        stall: bool = False,
    ) -> None:
        self.kind = kind
        self.username = username
        self.password = password
        self.reject = reject
        self.stall = stall
        self.requests: list[dict[str, Any]] = []
        self.accepted = Event()
        self.closed = Event()
        self.stop = Event()
        self._sockets: list[socket.socket] = []
        self._threads: list[Thread] = []
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(16)
        self._listener.settimeout(0.05)
        self.port = self._listener.getsockname()[1]
        self.thread = Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            self._sockets.append(conn)
            worker = Thread(target=self._handle, args=(conn,), daemon=True)
            self._threads.append(worker)
            worker.start()

    def _read(self, conn: socket.socket, count: int) -> bytes:
        data = bytearray()
        while len(data) < count:
            chunk = conn.recv(count - len(data))
            if not chunk:
                raise OSError("closed")
            data.extend(chunk)
        return bytes(data)

    def _handle(self, conn: socket.socket) -> None:
        try:
            self.accepted.set()
            conn.settimeout(10)
            if self.stall:
                with suppress(OSError):
                    while conn.recv(65536):
                        pass
                self.closed.set()
                return
            if self.kind == "http":
                self._http(conn)
            else:
                self._socks5(conn)
        except (OSError, ValueError):
            pass
        finally:
            with _closing(conn):
                pass

    def _http(self, conn: socket.socket) -> None:
        data = bytearray()
        while b"\r\n\r\n" not in data and len(data) < 8192:
            chunk = conn.recv(4096)
            if not chunk:
                return
            data.extend(chunk)
        head = bytes(data).split(b"\r\n\r\n", 1)[0].decode("latin1")
        lines = head.split("\r\n")
        method, target, _ = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
        self.requests.append({"method": method, "target": target, "headers": headers})
        if self.username is not None:
            token = base64.b64encode(f"{self.username}:{self.password}".encode()).decode()
            if headers.get("proxy-authorization") != f"Basic {token}":
                conn.sendall(
                    b"HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n"
                )
                return
        if self.reject:
            conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            return
        host, port = _split_authority(target)
        upstream = socket.create_connection((host, port), timeout=5)
        conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        _relay(conn, upstream, self.stop)

    def _socks5(self, conn: socket.socket) -> None:
        greeting = self._read(conn, 2)
        if greeting[0] != 5:
            return
        methods = self._read(conn, greeting[1])
        self.requests.append({"stage": "greeting", "methods": methods})
        if self.username is not None:
            if 2 not in methods:
                conn.sendall(b"\x05\xff")
                return
            conn.sendall(b"\x05\x02")
            auth = self._read(conn, 2)
            user = self._read(conn, auth[1])
            password_length = self._read(conn, 1)[0]
            password = self._read(conn, password_length)
            self.requests.append(
                {"stage": "auth", "user": user.decode(), "password": password.decode()}
            )
            expected = (self.password or "").encode()
            if auth[0] != 1 or user != self.username.encode() or password != expected:
                conn.sendall(b"\x01\x01")
                return
            conn.sendall(b"\x01\x00")
        else:
            if 0 not in methods:
                conn.sendall(b"\x05\xff")
                return
            conn.sendall(b"\x05\x00")
        head = self._read(conn, 4)
        if head[0] != 5 or head[1] != 1:
            return
        atyp = head[3]
        if atyp == 1:
            address = self._read(conn, 4)
            host = socket.inet_ntop(socket.AF_INET, address)
        elif atyp == 4:
            address = self._read(conn, 16)
            host = socket.inet_ntop(socket.AF_INET6, address)
        elif atyp == 3:
            length = self._read(conn, 1)[0]
            address = self._read(conn, length)
            host = address.decode()
        else:
            return
        port = int.from_bytes(self._read(conn, 2), "big")
        self.requests.append(
            {"stage": "connect", "atyp": atyp, "address": address, "port": port, "host": host}
        )
        if self.reject:
            conn.sendall(b"\x05\x01\x00\x01\x00\x00\x00\x00\x00\x00")
            return
        upstream = socket.create_connection((host, port), timeout=5)
        conn.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
        _relay(conn, upstream, self.stop)

    def close(self) -> None:
        self.stop.set()
        self._listener.close()
        for item in self._sockets:
            with suppress(OSError):
                item.close()
        self.thread.join(2)
        for worker in self._threads:
            worker.join(1)


def _split_authority(authority: str) -> tuple[str, int]:
    if authority.startswith("["):
        host, _, rest = authority[1:].partition("]")
        return host, int(rest.removeprefix(":"))
    host, _, port = authority.rpartition(":")
    return host, int(port)


@pytest.fixture
def tls_server() -> Iterator[_TLSServer]:
    server = _TLSServer()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def proxy_server() -> Iterator[Callable[..., _ProxyServer]]:
    servers: list[_ProxyServer] = []

    def create(kind: str, **kwargs: Any) -> _ProxyServer:
        server = _ProxyServer(kind, **kwargs)
        servers.append(server)
        return server

    try:
        yield create
    finally:
        for server in servers:
            server.close()


@pytest.fixture
def trusted_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    def context() -> ssl.SSLContext:
        result = ssl.create_default_context(cafile=str(CERTS / "ca.pem"))
        result.minimum_version = ssl.TLSVersion.TLSv1_2
        result.sslsocket_class = network._TimedTLS
        return result

    monkeypatch.setattr(network, "_tls_context", context)


@pytest.fixture
def truststore_style_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Имитация подмены ssl.SSLContext встроенным в Anki truststore."""
    original = ssl.create_default_context

    class Wrapper:
        def __init__(self, inner: ssl.SSLContext) -> None:
            self._ctx = inner
            self.check_hostname = inner.check_hostname
            self.minimum_version = inner.minimum_version

        def wrap_socket(self, sock, **kwargs):
            return self._ctx.wrap_socket(sock, **kwargs)

    def create(*args, **kwargs):
        inner = original(cafile=str(CERTS / "ca.pem"))
        inner.minimum_version = ssl.TLSVersion.TLSv1_2
        return Wrapper(inner)

    monkeypatch.setattr(ssl, "create_default_context", create)


@pytest.fixture
def resolver(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    mapping: dict[str, str | list[str]] = {}
    calls: list[tuple[str, int]] = []

    def resolve(host: str, port: int, deadline: float, operation: Operation):
        operation.check()
        calls.append((host, port))
        key = host.rstrip(".")
        if key not in mapping:
            try:
                socket.inet_pton(socket.AF_INET, key)
                mapping[key] = key
            except OSError:
                try:
                    socket.inet_pton(socket.AF_INET6, key)
                    mapping[key] = key
                except OSError as error:
                    raise OSError(f"Неожиданный DNS-запрос: {host}") from error
        value = mapping[key]
        values = [value] if isinstance(value, str) else value
        return [
            (
                socket.AF_INET if ":" not in ip else socket.AF_INET6,
                socket.SOCK_STREAM,
                0,
                "",
                (ip, port) if ":" not in ip else (ip, port, 0, 0),
            )
            for ip in values
        ]

    monkeypatch.setattr(network, "_resolve", resolve)
    return SimpleNamespace(mapping=mapping, calls=calls)


@pytest.fixture
def allow_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    original = network._require_public

    def check(address: str) -> None:
        if address in {"127.0.0.1", "::1"}:
            return
        original(address)

    monkeypatch.setattr(network, "_require_public", check)


def fetch(url: str, limit: int = 1024, operation: Operation | None = None) -> bytes:
    target = BytesIO()
    network.PublicTransport().fetch(url, target, limit, operation or Operation())
    return target.getvalue()


def test_real_https_without_sys_executable(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
) -> None:
    monkeypatch.setattr(tls_server, "routes", {"/ok": (200, b"ok", {})})
    missing = str(CERTS / "missing-python")
    for executable in (None, "", missing, str(Path(sys.executable).with_name("missing.exe"))):
        monkeypatch.setattr(sys, "executable", executable)
        assert fetch(f"https://127.0.0.1:{tls_server.port}/ok") == b"ok"


@pytest.mark.parametrize("executable", [None, "", "нет-такого-интерпретатора"])
def test_resolver_works_without_usable_sys_executable(
    monkeypatch: pytest.MonkeyPatch, executable: str | None
) -> None:
    monkeypatch.setattr(sys, "executable", executable)
    addresses = network._resolve("127.0.0.1", 443, monotonic() + 5, Operation())
    assert {address[4][0] for address in addresses} == {"127.0.0.1"}


def test_direct_https_preserves_sni_and_host(
    tls_server: _TLSServer, trusted_tls: None, allow_loopback: None, resolver: SimpleNamespace
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    url = f"https://dictionary.example:{tls_server.port}/ok"
    assert fetch(url) == b"ok"
    assert tls_server.sni == ["dictionary.example"]
    assert tls_server.requests == [("/ok", f"dictionary.example:{tls_server.port}")]
    assert ("dictionary.example.", tls_server.port) in resolver.calls


def test_env_https_proxy_uses_numeric_connect_target(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    proxy = proxy_server("http")
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    url = f"https://dictionary.example:{tls_server.port}/ok"
    assert fetch(url) == b"ok"
    assert proxy.requests[0]["method"] == "CONNECT"
    assert proxy.requests[0]["target"] == f"127.0.0.1:{tls_server.port}"
    assert tls_server.sni == ["dictionary.example"]
    assert tls_server.requests == [("/ok", f"dictionary.example:{tls_server.port}")]


def test_proxy_selection_priority_and_http_proxy_semantics(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    env_proxy = proxy_server("http")
    system_proxy = proxy_server("http")
    url = f"https://dictionary.example:{tls_server.port}/ok"

    monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{env_proxy.port}")
    assert fetch(url) == b"ok"
    assert not env_proxy.requests and len(tls_server.requests) == 1

    monkeypatch.delenv("HTTP_PROXY")
    monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{env_proxy.port}")
    monkeypatch.setattr(
        proxy_policy, "_system", lambda: {"https": f"http://127.0.0.1:{system_proxy.port}"}
    )
    assert fetch(url) == b"ok"
    assert len(env_proxy.requests) == 1 and not system_proxy.requests

    monkeypatch.delenv("ALL_PROXY")
    assert fetch(url) == b"ok"
    assert len(system_proxy.requests) == 1


@pytest.mark.parametrize(
    "no_proxy",
    [
        "dictionary.example",
        ".example",
        "*.example",
        "DICTIONARY.EXAMPLE",
        "other.example,dictionary.example",
        "*",
    ],
)
def test_no_proxy_bypasses_environment_proxy(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    no_proxy: str,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    proxy = proxy_server("http")
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    monkeypatch.setenv("NO_PROXY", no_proxy)
    assert fetch(f"https://dictionary.example:{tls_server.port}/ok") == b"ok"
    assert not proxy.requests and len(tls_server.requests) == 1


def test_no_proxy_port_and_system_bypass(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    proxy = proxy_server("http")
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    url = f"https://dictionary.example:{tls_server.port}/ok"
    monkeypatch.setenv("NO_PROXY", f"dictionary.example:{tls_server.port + 1}")
    assert fetch(url) == b"ok"
    assert len(proxy.requests) == 1
    monkeypatch.setenv("NO_PROXY", f"dictionary.example:{tls_server.port}")
    assert fetch(url) == b"ok"
    assert len(proxy.requests) == 1
    monkeypatch.delenv("NO_PROXY")
    monkeypatch.setattr(proxy_policy, "_system_bypass", lambda host: host == "dictionary.example")
    assert fetch(url) == b"ok"
    assert len(proxy.requests) == 1


def test_http_proxy_basic_auth_and_failure(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    proxy = proxy_server("http", username="user", password="secret-pass")
    url = f"https://dictionary.example:{tls_server.port}/ok"
    monkeypatch.setenv("HTTPS_PROXY", f"http://user:secret-pass@127.0.0.1:{proxy.port}")
    assert fetch(url) == b"ok"
    assert proxy.requests[0]["headers"]["proxy-authorization"] == (
        "Basic " + base64.b64encode(b"user:secret-pass").decode()
    )
    wrong = proxy_server("http", username="user", password="secret-pass")
    monkeypatch.setenv("HTTPS_PROXY", f"http://user:wrong-secret@127.0.0.1:{wrong.port}")
    with pytest.raises(DictionaryError) as failure:
        fetch(url)
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == "Прокси отклонил аутентификацию."
    shown = json.dumps(failure.value.to_json(), ensure_ascii=False)
    assert "wrong-secret" not in shown and "secret-pass" not in shown


def test_socks5_route_and_auth(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    proxy = proxy_server("socks5", username="user", password="secret-pass")
    monkeypatch.setenv("HTTPS_PROXY", f"socks5://user:secret-pass@127.0.0.1:{proxy.port}")
    url = f"https://dictionary.example:{tls_server.port}/ok"
    assert fetch(url) == b"ok"
    connect = next(item for item in proxy.requests if item["stage"] == "connect")
    assert connect["atyp"] == 1
    assert connect["host"] == "127.0.0.1"
    assert connect["port"] == tls_server.port
    assert tls_server.sni == ["dictionary.example"]
    wrong = proxy_server("socks5", username="user", password="secret-pass")
    monkeypatch.setenv("HTTPS_PROXY", f"socks5://user:wrong@127.0.0.1:{wrong.port}")
    with pytest.raises(DictionaryError) as failure:
        fetch(url)
    assert failure.value.message == "Прокси отклонил аутентификацию."
    assert "wrong" not in json.dumps(failure.value.to_json(), ensure_ascii=False)


def test_unreachable_proxy_has_no_direct_fallback(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{closed_port}")
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/ok")
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == "Не удалось подключиться к прокси."
    assert not tls_server.requests


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("socks5h://127.0.0.1:1080", "Прокси с удалённым разрешением DNS не поддерживается."),
        ("socks4://127.0.0.1:1080", "Прокси этого типа не поддерживается."),
        ("https://127.0.0.1:1080", "Прокси этого типа не поддерживается."),
        ("http://user:secret@:1080", "Некорректные настройки прокси."),
        ("http://127.0.0.1:0", "Некорректные настройки прокси."),
    ],
)
def test_invalid_and_unsupported_proxy_settings(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    allow_loopback: None,
    resolver: SimpleNamespace,
    value: str,
    message: str,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setenv("HTTPS_PROXY", value)
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/ok")
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == message
    assert "secret" not in json.dumps(failure.value.to_json(), ensure_ascii=False)
    assert not tls_server.requests


def test_redirect_reevaluates_proxy_and_bypass(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    resolver.mapping["other.example"] = "127.0.0.1"
    proxy = proxy_server("http")
    tls_server.routes["/start"] = (
        302,
        b"",
        {"Location": f"https://other.example:{tls_server.port}/final"},
    )
    tls_server.routes["/final"] = (200, b"final", {})
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    monkeypatch.setenv("NO_PROXY", "other.example")
    assert fetch(f"https://dictionary.example:{tls_server.port}/start") == b"final"
    assert [item["target"] for item in proxy.requests] == [f"127.0.0.1:{tls_server.port}"]
    assert [path for path, _ in tls_server.requests] == ["/start", "/final"]


def test_ipv6_tunnel_uses_numeric_address(
    monkeypatch: pytest.MonkeyPatch,
    proxy_server: Callable[..., _ProxyServer],
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "2001:4860:4860::8888"
    http_proxy = proxy_server("http", reject=True)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{http_proxy.port}")
    with pytest.raises(DictionaryError) as failure:
        fetch("https://dictionary.example:443/ok")
    assert failure.value.kind == ErrorKind.NETWORK
    assert http_proxy.requests[0]["target"] == "[2001:4860:4860::8888]:443"
    socks = proxy_server("socks5", reject=True)
    monkeypatch.setenv("HTTPS_PROXY", f"socks5://127.0.0.1:{socks.port}")
    with pytest.raises(DictionaryError):
        fetch("https://dictionary.example:443/ok")
    connect = next(item for item in socks.requests if item["stage"] == "connect")
    assert connect["atyp"] == 4
    assert socket.inet_ntop(socket.AF_INET6, connect["address"]) == "2001:4860:4860::8888"
    assert connect["port"] == 443


def test_private_mixed_dns_and_rebinding_never_reach_proxy(
    monkeypatch: pytest.MonkeyPatch,
    proxy_server: Callable[..., _ProxyServer],
) -> None:
    proxy = proxy_server("http", reject=True)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    answers = iter([["1.1.1.1", "192.168.1.1"], ["127.0.0.1"]])
    calls: list[tuple[str, int]] = []

    def resolve(host: str, port: int, deadline: float, operation: Operation):
        calls.append((host, port))
        ips = next(answers)
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port)) for ip in ips]

    monkeypatch.setattr(network, "_resolve", resolve)
    with pytest.raises(DictionaryError) as failure:
        fetch("https://dictionary.example:443/ok")
    assert failure.value.kind == ErrorKind.UNSAFE_URL
    assert not proxy.requests and len(calls) == 1


def test_dns_rebinding_uses_one_validated_address(
    monkeypatch: pytest.MonkeyPatch,
    proxy_server: Callable[..., _ProxyServer],
) -> None:
    proxy = proxy_server("http", reject=True)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    calls: list[tuple[str, int]] = []

    def resolve(host: str, port: int, deadline: float, operation: Operation):
        calls.append((host, port))
        if host.rstrip(".") == "dictionary.example":
            ip = (
                "1.1.1.1"
                if len([c for c in calls if c[0].startswith("dictionary.")]) == 1
                else "192.168.1.1"
            )
        else:
            ip = "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, port))]

    monkeypatch.setattr(network, "_resolve", resolve)
    with pytest.raises(DictionaryError):
        fetch("https://dictionary.example:443/ok")
    assert proxy.requests[0]["target"] == "1.1.1.1:443"
    assert len([call for call in calls if call[0].startswith("dictionary.")]) == 1


def test_tls_certificate_and_hostname_failures(
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["wrong.example"] = "127.0.0.1"
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://wrong.example:{tls_server.port}/ok")
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == "Не удалось проверить сертификат или имя сервера."


def test_untrusted_certificate_is_rejected(
    tls_server: _TLSServer,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/ok")
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == "Не удалось проверить сертификат или имя сервера."


def test_truststore_wrapped_context_keeps_timed_tls(
    tls_server: _TLSServer,
    truststore_style_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    assert fetch(f"https://dictionary.example:{tls_server.port}/ok") == b"ok"
    assert tls_server.sni == ["dictionary.example"]


def test_stalled_proxy_handshake_timeout_and_cancel(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    proxy = proxy_server("http", stall=True)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    monkeypatch.setattr(network, "TIMEOUT", 0.3)
    url = f"https://dictionary.example:{tls_server.port}/ok"
    started = monotonic()
    with pytest.raises(DictionaryError) as failure:
        fetch(url)
    assert failure.value.kind == ErrorKind.NETWORK
    assert monotonic() - started < 1.5
    assert proxy.closed.wait(2)
    assert not tls_server.requests

    cancel_proxy = proxy_server("http", stall=True)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{cancel_proxy.port}")
    cancelled = Event()
    monkeypatch.setattr(network, "TIMEOUT", 4)
    operation = Operation(cancelled=cancelled.is_set)
    thread, failures = _cancel_thread(url, operation)
    thread.start()
    assert cancel_proxy.accepted.wait(2)
    cancelled.set()
    thread.join(3)
    assert not thread.is_alive()
    assert not failures
    assert cancel_proxy.closed.wait(2)
    assert not tls_server.requests


def test_cancellation_during_proxy_connect_does_not_contact_target(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    proxy = proxy_server("http", stall=True)
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    monkeypatch.setattr(network, "TIMEOUT", 4)
    cancelled = Event()

    def check() -> bool:
        return cancelled.is_set()

    url = f"https://dictionary.example:{tls_server.port}/ok"
    thread, failures = _cancel_thread(url, Operation(cancelled=check))
    thread.start()
    assert proxy.accepted.wait(2)
    cancelled.set()
    thread.join(3)
    assert not thread.is_alive()
    assert not failures
    assert proxy.closed.wait(2)
    assert not tls_server.requests


def _cancel_thread(url: str, operation: Operation) -> tuple[Thread, list[BaseException]]:
    failures: list[BaseException] = []

    def run() -> None:
        try:
            _expect_cancel(url, operation)
        except BaseException as error:
            failures.append(error)

    return Thread(target=run), failures


def _expect_cancel(url: str, operation: Operation) -> None:
    try:
        network.PublicTransport().fetch(url, BytesIO(), 1024, operation)
    except DictionaryError as error:
        assert error.kind == ErrorKind.CANCELLED
    else:
        raise AssertionError("Операция не отменена")


def test_dns_slots_recover_after_stalled_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    original = network._DNS_QUERY
    monkeypatch.setattr(network, "_DNS_QUERY", "import time; time.sleep(30)")
    monkeypatch.setattr(network, "TIMEOUT", 0.2)
    for _ in range(5):
        with pytest.raises(DictionaryError) as failure:
            fetch("https://dictionary.example:443/")
        assert failure.value.kind == ErrorKind.NETWORK
    monkeypatch.setattr(network, "_DNS_QUERY", original)
    addresses = network._resolve("127.0.0.1", 443, monotonic() + 2, Operation())
    assert {address[4][0] for address in addresses} == {"127.0.0.1"}


def test_proxy_failure_preserves_installed_dictionary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    header = index("A", remote=True) | {
        "indexUrl": f"https://dictionary.example:{tls_server.port}/index.json",
        "downloadUrl": f"https://dictionary.example:{tls_server.port}/pitch.zip",
    }
    source = archive(tmp_path / "source.zip", header, [pitch(0)])
    service = DictionaryService(tmp_path / "data")
    original = service.import_archive(source, source_id="demo").installation
    second = archive(tmp_path / "second.zip", index("B", remote=True), [pitch(1)])
    tls_server.routes["/index.json"] = (
        200,
        json.dumps(index("B", remote=True)).encode(),
        {},
    )
    tls_server.routes["/pitch.zip"] = (200, second.read_bytes(), {})
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{closed_port}")
    result = service.update("demo")
    assert result.result is None
    assert result.check.status == "unknown"
    assert result.check.error == {
        "kind": "network",
        "message": "Не удалось подключиться к прокси.",
        "location": None,
    }
    assert not tls_server.requests
    assert service.verify("demo") == original
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 0}


def test_proxy_error_is_safely_localized(monkeypatch: pytest.MonkeyPatch) -> None:
    from anki_toolkit.anki.localization import translate

    message = "Не удалось подключиться к прокси."
    assert translate(message, "en") == "Could not connect to the proxy."
    assert translate(message, "zh-Hans") == "无法连接到代理。"


def test_proxy_environment_priority_and_cgi_policy() -> None:
    values = {
        "HTTPS_PROXY": "http://upper:1",
        "https_proxy": "http://lower:2",
        "HTTP_PROXY": "http://plain:3",
        "ALL_PROXY": "socks5://all:4",
        "NO_PROXY": "localhost",
        "REQUEST_METHOD": "GET",
    }
    parsed = proxy_policy._environment(values)
    assert parsed["https"] == "http://lower:2"
    assert parsed["all"] == "socks5://all:4"
    assert parsed["no"] == "localhost"
    assert "http" not in parsed
    values.pop("REQUEST_METHOD")
    values.pop("https_proxy")
    parsed = proxy_policy._environment(values)
    assert parsed["http"] == "http://plain:3"
    assert parsed["https"] == "http://upper:1"


def test_proxy_bypass_and_parsing_rules() -> None:
    assert proxy_policy._bypass("dictionary.example", 443, "*.EXAMPLE")
    assert proxy_policy._bypass("dictionary.example", 443, ".example")
    assert proxy_policy._bypass("dictionary.example", 443, "dictionary.example:443")
    assert not proxy_policy._bypass("dictionary.example", 443, "dictionary.example:8443")
    assert proxy_policy._bypass("::1", 443, "[::1]:443")
    assert not proxy_policy._bypass("dictionary.example", 443, "other.example")
    assert proxy_policy._parse("socks5://user:pass@proxy.example:1080") == proxy_policy.Proxy(
        "socks5", "proxy.example", 1080, "user", "pass"
    )
    assert proxy_policy._parse("proxy.example:8080") == proxy_policy.Proxy(
        "http", "proxy.example", 8080
    )
    with pytest.raises(DictionaryError) as failure:
        proxy_policy._parse("socks5h://proxy.example:1080")
    assert failure.value.message == "Прокси с удалённым разрешением DNS не поддерживается."


def test_system_proxies_do_not_override_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.request

    monkeypatch.setattr(proxy_policy.sys, "platform", "win32")
    monkeypatch.setattr(
        urllib.request,
        "getproxies",
        lambda: {
            "https": "http://system:1",
            "http": "http://system:2",
            "no": "system.example",
        },
    )
    monkeypatch.setenv("HTTP_PROXY", "http://env:3")
    assert proxy_policy._system_proxies() == {
        "https": "http://system:1",
        "no": "system.example",
    }


@pytest.mark.parametrize("through_proxy", [False, True])
def test_service_update_through_real_transport(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    proxy_server: Callable[..., _ProxyServer],
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    through_proxy: bool,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    index_url = f"https://dictionary.example:{tls_server.port}/index.json"
    download_url = f"https://dictionary.example:{tls_server.port}/pitch.zip"
    source_header = index("A", remote=True) | {
        "indexUrl": index_url,
        "downloadUrl": download_url,
    }
    source = archive(tmp_path / "source.zip", source_header, [pitch(0)])
    service = DictionaryService(tmp_path / "data")
    service.import_archive(source, source_id="demo")
    remote_header = index("B", remote=True) | {
        "indexUrl": index_url,
        "downloadUrl": download_url,
    }
    updated = archive(tmp_path / "updated.zip", remote_header, [pitch(1)])
    tls_server.routes["/index.json"] = (
        200,
        json.dumps(remote_header).encode(),
        {},
    )
    tls_server.routes["/pitch.zip"] = (200, updated.read_bytes(), {})
    proxy = proxy_server("http") if through_proxy else None
    if proxy is not None:
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    result = service.update("demo")
    assert result.result is not None
    assert result.result.installation.archive.index.revision == "B"
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 1}
    assert [path for path, _ in tls_server.requests] == ["/index.json", "/pitch.zip"]
    if proxy is not None:
        assert len(proxy.requests) == 2
