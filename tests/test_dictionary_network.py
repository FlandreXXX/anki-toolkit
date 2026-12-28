"""Детерминированные проверки сетевой политики словарного транспорта."""

import base64
import errno
import json
import socket
import ssl
import subprocess
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from select import select
from threading import BoundedSemaphore, Event, Lock, Thread
from time import monotonic, sleep
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import pytest

from anki_toolkit.dictionaries import (
    DictionaryError,
    DictionaryService,
    ErrorKind,
    Operation,
    network,
)
from anki_toolkit.dictionaries import proxy as proxy_policy
from anki_toolkit.dictionaries.archive import CHUNK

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
        self.closed = Event()
        self.scripts: dict[str, Callable[[Any], None]] = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                server.requests.append((self.path, self.headers.get("Host")))
                script = server.scripts.get(self.path)
                if script is not None:
                    script(self.connection)
                    return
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
                sock.settimeout(5)
                wrapped = server.context.wrap_socket(sock, server_side=True)
                wrapped.settimeout(None)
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
        self.closed.set()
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
    original = ssl.create_default_context
    monkeypatch.setattr(
        ssl, "create_default_context", lambda: original(cafile=str(CERTS / "ca.pem"))
    )


@pytest.fixture
def captured_tls_sockets(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    sockets: list[Any] = []
    original = network._wrap_tls_socket

    def wrap(
        context: ssl.SSLContext, transport: socket.socket, server_hostname: str
    ) -> tuple[ssl.SSLSocket, Callable[..., None] | None]:
        sock, verify = original(context, transport, server_hostname)
        sockets.append(sock)
        return sock, verify

    monkeypatch.setattr(network, "_wrap_tls_socket", wrap)
    return sockets


@pytest.fixture
def truststore_0104_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[ssl.SSLSocket, str | None, str | None]]:
    """Имитация truststore 0.10.4 с ранней проверкой peer certificate."""
    original = ssl.create_default_context
    calls: list[tuple[ssl.SSLSocket, str | None, str | None]] = []

    @contextmanager
    def configure(inner: ssl.SSLContext) -> Iterator[None]:
        check_hostname = inner.check_hostname
        inner.check_hostname = False
        try:
            yield
        finally:
            inner.check_hostname = check_hostname

    def verify(sock: ssl.SSLSocket, server_hostname: str | None) -> None:
        version = sock.version()
        calls.append((sock, version, server_hostname))
        if version is None or not sock.getpeercert(binary_form=True):
            raise ssl.SSLCertVerificationError("Peer sent no certificates to verify")
        if server_hostname != "dictionary.example":
            raise ssl.SSLCertVerificationError("hostname mismatch")

    api = ModuleType("truststore._api")
    api.__dict__.update({"_configure_context": configure, "_verify_peercerts": verify})
    monkeypatch.setitem(sys.modules, "truststore._api", api)

    class Wrapper:
        __module__ = "truststore._api"

        def __init__(self, inner: ssl.SSLContext) -> None:
            self._ctx = inner
            self._ctx_lock = Lock()
            self.check_hostname = inner.check_hostname

        @property
        def minimum_version(self):
            return self._ctx.minimum_version

        @minimum_version.setter
        def minimum_version(self, value):
            self._ctx.minimum_version = value

        def wrap_socket(self, sock, **kwargs):
            wrapped = self._ctx.wrap_socket(sock, **kwargs)
            verify(wrapped, kwargs.get("server_hostname"))
            return wrapped

    def create(*args, **kwargs):
        inner = original(cafile=str(CERTS / "ca.pem"))
        inner.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        return Wrapper(inner)

    monkeypatch.setattr(ssl, "create_default_context", create)
    return calls


@pytest.fixture
def truststore_0105_tls(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[ssl.SSLSocket, str | None, str | None]]:
    original = ssl.create_default_context
    calls: list[tuple[ssl.SSLSocket, str | None, str | None]] = []

    def verify(sock: ssl.SSLSocket, server_hostname: str | None) -> None:
        version = sock.version()
        calls.append((sock, version, server_hostname))
        if version is None or not sock.getpeercert(binary_form=True):
            raise ssl.SSLCertVerificationError("Peer sent no certificates to verify")
        if server_hostname != "dictionary.example":
            raise ssl.SSLCertVerificationError("hostname mismatch")

    api = ModuleType("truststore._api")

    @contextmanager
    def configure(_inner: ssl.SSLContext) -> Iterator[None]:
        yield

    api.__dict__.update({"_configure_context": configure, "_verify_peercerts": verify})
    monkeypatch.setitem(sys.modules, "truststore._api", api)

    class TruststoreSocket(ssl.SSLSocket):
        def do_handshake(self, block: bool = False) -> None:
            super().do_handshake(block)
            verify(self, self.server_hostname)

    class Wrapper:
        __module__ = "truststore._api"

        def __init__(self, inner: ssl.SSLContext) -> None:
            self._ctx = inner
            self._ctx.sslsocket_class = TruststoreSocket
            self._ctx_lock = Lock()
            self.check_hostname = inner.check_hostname

        @property
        def minimum_version(self):
            return self._ctx.minimum_version

        @minimum_version.setter
        def minimum_version(self, value):
            self._ctx.minimum_version = value

        def wrap_socket(self, sock, **kwargs):
            with self._ctx_lock, configure(self._ctx):
                return self._ctx.wrap_socket(sock, **kwargs)

    def create(*args, **kwargs):
        inner = original(cafile=str(CERTS / "ca.pem"))
        inner.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        return Wrapper(inner)

    monkeypatch.setattr(ssl, "create_default_context", create)
    return calls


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


def expect_error(error_type: type[BaseException], action: Callable[[], Any]) -> Any:
    with pytest.raises(error_type) as failure:
        action()
    return failure.value


def _unusable_query_process(*args: Any) -> None:
    raise network._UnusableInterpreter


def test_real_https_without_sys_executable(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
) -> None:
    monkeypatch.setattr(tls_server, "routes", {"/ok": (200, b"ok", {})})
    calls = []

    def system_query(host: str, port: int, deadline: float, operation: Operation):
        calls.append(host)
        assert host == "dictionary.example."
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("127.0.0.1", port),
            )
        ]

    monkeypatch.setattr(network, "_system_query", system_query)
    monkeypatch.setattr(network, "_query_process", _unusable_query_process)
    missing = str(CERTS / "missing-python")
    for executable in (None, "", missing, str(Path(sys.executable).with_name("missing.exe"))):
        monkeypatch.setattr(sys, "executable", executable)
        assert fetch(f"https://dictionary.example:{tls_server.port}/ok") == b"ok"
    assert calls == ["dictionary.example."] * 4


@pytest.mark.parametrize(
    "executable",
    [None, "", "нет-такого-интерпретатора", str(Path(sys.executable).with_name("missing.exe"))],
)
def test_resolver_works_without_usable_sys_executable(
    monkeypatch: pytest.MonkeyPatch, executable: str | None
) -> None:
    monkeypatch.setattr(sys, "executable", executable)
    system_query = network._system_query
    calls = []

    def query(host: str, port: int, deadline: float, operation: Operation):
        calls.append(host)
        return system_query(host, port, deadline, operation)

    monkeypatch.setattr(network, "_query_process", _unusable_query_process)
    monkeypatch.setattr(network, "_system_query", query)
    addresses = network._resolve("localhost", 443, monotonic() + 30, Operation())
    assert {address[4][0] for address in addresses} <= {"127.0.0.1", "::1"}
    assert addresses
    assert calls == ["localhost"]


def test_dns_output_errors() -> None:
    with pytest.raises(socket.gaierror) as failure:
        network._dns_output(b'{"type":"gaierror","error":-2}')
    assert failure.value.errno == -2
    with pytest.raises(network._UnusableInterpreter):
        network._dns_output(b"[]")
    valid = [socket.AF_INET, socket.SOCK_STREAM, 6, "dictionary.example", ["127.0.0.1", 443, 0, 0]]
    assert network._dns_address(valid)[4] == ("127.0.0.1", 443, 0, 0)
    for row in ([], [1, 2, 3, 4, "bad"], [1, 2, 3, "name", ["127.0.0.1", "bad"]]):
        with pytest.raises(network._UnusableInterpreter):
            network._dns_address(row)
    for output, expected in (
        (b"not-json", network._UnusableInterpreter),
        (b'{"error": true}', OSError),
        (b'{"addresses": "bad"}', network._UnusableInterpreter),
    ):
        with pytest.raises(expected):
            network._dns_output(output)


def test_hung_interpreter_and_started_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    real = subprocess.Popen
    workers = []

    def start(args, **kwargs):
        if kwargs["executable"] == sys.executable:
            args = [sys.executable, "-c", "import time; time.sleep(30)"]
        process = real(args, **kwargs)
        workers.append(process)
        return process

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "Popen", start)
        assert network._resolve("localhost", 443, monotonic() + 30, Operation())
    assert len(workers) >= 2
    assert all(worker.poll() is not None for worker in workers)
    monkeypatch.setattr(
        network,
        "_DNS_QUERY",
        "import sys,time;sys.stderr.write('ready');sys.stderr.flush();time.sleep(30)",
    )
    deadline = monotonic() + 2.5
    op = Operation()
    with pytest.raises(DictionaryError, match="время разрешения DNS"):
        network._resolve("localhost", 443, deadline, op)


def test_parallel_dns_workers_are_reaped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real = subprocess.Popen
    workers = []
    lock = Lock()
    four_started = Event()
    start_count = 0

    def start(*args, **kwargs):
        nonlocal start_count
        process = real(*args, **kwargs)
        with lock:
            workers.append(process)
            start_count += 1
            if start_count == 4:
                four_started.set()
        return process

    def resolve(_: int):
        return network._resolve("localhost", 443, monotonic() + 30, Operation())

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "Popen", start)
        release_file = tmp_path / "release-dns-workers"
        patch.setenv("ANKI_TOOLKIT_TEST_DNS_RELEASE", str(release_file))
        patch.setattr(
            network,
            "_DNS_QUERY",
            "import json,os,sys,time;sys.stderr.write('ready');sys.stderr.flush();"
            "path=os.environ['ANKI_TOOLKIT_TEST_DNS_RELEASE'];"
            'exec("while not os.path.exists(path): time.sleep(.01)");'
            "sys.stdout.write(json.dumps({'addresses': [[2,1,6,'localhost',"
            "['127.0.0.1',443,0,0]]]}))",
        )
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(resolve, index) for index in range(16)]
            try:
                assert four_started.wait(15)
                sleep(0.1)
                with lock:
                    assert start_count == 4
            finally:
                release_file.write_text("release", "utf8")
            results = [future.result(timeout=35) for future in futures]
    assert len(results) == 16
    assert all(worker.poll() is not None for worker in workers)
    assert network._resolve("localhost", 443, monotonic() + 30, Operation())


def test_embedded_resolves_name_without_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "executable")
    rows = network._resolve("localhost", 443, monotonic() + 30, Operation())
    assert rows
    assert all(row[4][0] in {"127.0.0.1", "::1"} for row in rows)


@pytest.mark.parametrize("cancel", [False, True])
def test_pending_worker_keeps_capacity_after_cleanup_error(
    monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    class Worker:
        returncode = None
        completed = False

        def poll(self):
            return self.returncode

        def kill(self):
            raise OSError

        def wait(self, timeout):
            if not self.completed:
                raise OSError
            self.returncode = 0
            return 0

    worker = Worker()
    slots = BoundedSemaphore(1)
    started = Event()

    def launch(*args, **kwargs):
        started.set()
        return worker

    monkeypatch.setattr(network, "_PENDING", set())
    monkeypatch.setattr(network, "_DNS_SLOTS", slots)
    monkeypatch.setattr(subprocess, "Popen", launch)
    operation = Operation(cancelled=started.is_set if cancel else None)
    deadline = monotonic() + 1
    with pytest.raises(DictionaryError) as failure:
        network._resolve("localhost", 443, deadline, operation)
    assert failure.value.kind == (ErrorKind.CANCELLED if cancel else ErrorKind.NETWORK)
    assert not slots.acquire(blocking=False)
    deadline = monotonic() + 0.1
    op = Operation()
    with pytest.raises(DictionaryError, match="слота"):
        network._resolve("localhost", 443, deadline, op)
    worker.completed = True
    network._reap()
    network._reap()
    assert slots.acquire(blocking=False)


def test_native_worker_address_formats(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    assert network._resolver_command("localhost")[-1] == "localhost"
    rows = network._system_addresses(
        b"name: localhost\nip_address: 127.0.0.1\nipv6_address: ::1\n", 443
    )
    assert [row[4] for row in rows] == [("127.0.0.1", 443), ("::1", 443, 0, 0)]
    monkeypatch.setattr(sys, "platform", "linux")
    assert network._resolver_command("localhost")[-1] == "localhost"
    assert network._system_addresses(b"127.0.0.1 STREAM\n127.0.0.1 DGRAM\n", 443) == rows[:1]
    with pytest.raises(OSError) as exc:
        network._system_addresses(b"untrusted", 443)
    assert "untrusted" not in str(exc.value)


@pytest.mark.parametrize("cause", [socket.gaierror(-2, "DNS"), TimeoutError()])
def test_proxy_dns_cause(monkeypatch: pytest.MonkeyPatch, cause: OSError) -> None:
    def fail(*args):
        raise cause

    monkeypatch.setattr(network, "_query", fail)
    proxy = proxy_policy.Proxy("http", "proxy.example", 80)
    deadline = monotonic() + 1
    op = Operation()
    with pytest.raises(DictionaryError, match="прокси") as failure:
        network._connect_through_proxy(proxy, [], 443, deadline, op)
    assert failure.value.__cause__
    assert failure.value.__cause__.__cause__ is cause


def test_tcp_cause_keeps_errno(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args):
        raise ConnectionRefusedError(errno.ECONNREFUSED, "TCP")

    monkeypatch.setattr(network, "_connect", fail)
    rows = socket.getaddrinfo("127.0.0.1", 443, type=socket.SOCK_STREAM)
    deadline = monotonic() + 1
    op = Operation()
    with pytest.raises(DictionaryError) as failure:
        network._connect_addresses(
            rows,
            deadline,
            op,
            timeout_error=lambda: DictionaryError(ErrorKind.NETWORK, "тайм-аут"),
            failure_error=lambda: DictionaryError(ErrorKind.NETWORK, "отказ"),
        )
    cause = failure.value.__cause__
    assert isinstance(cause, ConnectionRefusedError)
    assert cause.errno == errno.ECONNREFUSED


def test_socket_creation_failure_retries_next_address(monkeypatch: pytest.MonkeyPatch) -> None:
    class Socket:
        closed = False

        def close(self) -> None:
            self.closed = True

    rows: list[network._AddressInfo] = [
        (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 443, 0, 0)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443)),
    ]
    created: list[Socket] = []
    attempted = []

    def create(family, *_args):
        if family == socket.AF_INET6:
            raise OSError(errno.EAFNOSUPPORT, "IPv6 unavailable")
        sock = Socket()
        created.append(sock)
        return sock

    monkeypatch.setattr(network.socket, "socket", create)
    monkeypatch.setattr(
        network, "_connect", lambda _sock, address, *_args: attempted.append(address)
    )
    result = network._connect_addresses(
        rows,
        monotonic() + 1,
        Operation(),
        timeout_error=lambda: DictionaryError(ErrorKind.NETWORK, "тайм-аут"),
        failure_error=lambda: DictionaryError(ErrorKind.NETWORK, "отказ"),
    )
    assert result is created[0]
    assert attempted == [rows[1][4]]


def _read_proxy_request_headers(connection: socket.socket) -> bytearray:
    request = bytearray()
    while not request.endswith(b"\r\n\r\n"):
        chunk = connection.recv(1024)
        if not chunk:
            raise EOFError("Запрос CONNECT завершился до конца заголовков")
        request.extend(chunk)
    return request


def test_http_tunnel_accepts_interim_responses() -> None:
    client, server = socket.socketpair()
    failures: list[BaseException] = []

    def reply() -> None:
        try:
            with server:
                _read_proxy_request_headers(server)
                server.sendall(
                    b"HTTP/1.1 100 Continue\r\n\r\n"
                    b"HTTP/1.1 103 Early Hints\r\nLink: </style.css>; rel=preload\r\n\r\n"
                    b"HTTP/1.1 200 Connection Established\r\n\r\n"
                )
        except BaseException as error:
            failures.append(error)

    worker = Thread(target=reply, daemon=True)
    worker.start()
    with client:
        network._http_tunnel(
            client,
            "8.8.8.8",
            443,
            proxy_policy.Proxy("http", "proxy.example", 80),
            monotonic() + 2,
            Operation(),
        )
    worker.join(2)
    assert not worker.is_alive()
    assert not failures


def test_proxy_request_reader_stops_on_eof_before_headers() -> None:
    client, server = socket.socketpair()
    client.close()
    with server, pytest.raises(EOFError, match="до конца заголовков"):
        _read_proxy_request_headers(server)


def test_proxy_tunnel_transport_failure_retries_next_proxy_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy = proxy_policy.Proxy("http", "proxy.example", 8080)
    proxy_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 8080)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.2", 8080)),
    ]
    target_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.1", 443)),
    ]

    class Socket:
        closed = False

        def close(self) -> None:
            self.closed = True

        def settimeout(self, _timeout: float) -> None:
            pass

    sockets = [Socket(), Socket()]
    attempted_addresses = []
    connect_deadlines = []
    tunnel_attempts = []
    deadline = monotonic() + 1
    operation = Operation()
    monkeypatch.setattr(network, "_proxy_addresses", lambda *_: proxy_addresses)

    def connect(addresses, selected_deadline, selected_operation, **_kwargs):
        assert selected_operation is operation
        attempted_addresses.append(addresses[0])
        connect_deadlines.append(selected_deadline)
        return sockets[len(attempted_addresses) - 1]

    def tunnel(sock, *_args):
        tunnel_attempts.append(sock)
        if sock is sockets[0]:
            raise network._ProxyError(network._ProxyFailure.TUNNEL)

    monkeypatch.setattr(network, "_connect_addresses", connect)
    monkeypatch.setattr(network, "_tunnel", tunnel)
    result = network._connect_through_proxy(proxy, target_addresses, 443, deadline, operation)

    assert result is sockets[1]
    assert sockets[0].closed
    assert not sockets[1].closed
    assert attempted_addresses == proxy_addresses
    assert connect_deadlines[0] < deadline
    assert connect_deadlines[1] == deadline
    assert tunnel_attempts == sockets


def test_proxy_connect_timeout_retries_next_proxy_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy = proxy_policy.Proxy("http", "proxy.example", 8080)
    proxy_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 8080)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.2", 8080)),
    ]
    target_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.1", 443)),
    ]

    class Socket:
        def settimeout(self, _timeout: float) -> None:
            pass

        def close(self) -> None:
            pass

    sock = Socket()
    attempts = []
    deadline = monotonic() + 1
    operation = Operation()
    monkeypatch.setattr(network, "_proxy_addresses", lambda *_: proxy_addresses)

    def connect(addresses, selected_deadline, selected_operation, **_kwargs):
        assert selected_operation is operation
        attempts.append((addresses[0], selected_deadline))
        if addresses[0] == proxy_addresses[0]:
            raise network._ProxyError(network._ProxyFailure.CONNECT_TIMEOUT)
        return sock

    monkeypatch.setattr(network, "_connect_addresses", connect)
    monkeypatch.setattr(network, "_tunnel", lambda *_args: None)

    assert network._connect_through_proxy(proxy, target_addresses, 443, deadline, operation) is sock
    assert [address for address, _ in attempts] == proxy_addresses
    assert attempts[0][1] < deadline
    assert attempts[1][1] == deadline


def test_proxy_tunnel_timeout_retries_next_address_with_reserved_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy = proxy_policy.Proxy("http", "proxy.example", 8080)
    proxy_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 8080)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.2", 8080)),
    ]
    target_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.1", 443)),
    ]

    class Socket:
        def __init__(self) -> None:
            self.closed = False
            self.timeouts: list[float] = []

        def settimeout(self, timeout: float) -> None:
            self.timeouts.append(timeout)

        def close(self) -> None:
            self.closed = True

    sockets = [Socket(), Socket()]
    now = [10.0]
    deadline = 20.0
    connect_deadlines = []
    tunnel_deadlines = []
    monkeypatch.setattr(network.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(network, "_proxy_addresses", lambda *_: proxy_addresses)

    def connect(_addresses, selected_deadline, _operation, **_kwargs):
        connect_deadlines.append(selected_deadline)
        return sockets[len(connect_deadlines) - 1]

    def tunnel(sock, _target, _port, _proxy, selected_deadline, _operation):
        tunnel_deadlines.append(selected_deadline)
        if sock is sockets[0]:
            now[0] = selected_deadline + 0.01
            raise network._ProxyError(network._ProxyFailure.TUNNEL_TIMEOUT)

    monkeypatch.setattr(network, "_connect_addresses", connect)
    monkeypatch.setattr(network, "_tunnel", tunnel)

    result = network._connect_through_proxy(proxy, target_addresses, 443, deadline, Operation())

    assert result is sockets[1]
    assert sockets[0].closed
    assert not sockets[1].closed
    assert connect_deadlines == [15.0, deadline]
    assert tunnel_deadlines == [15.0, deadline]
    assert sockets[0].timeouts == [5.0]
    assert sockets[1].timeouts == [deadline - now[0]]


@pytest.mark.parametrize(
    ("proxy_failure", "kind", "message"),
    [
        (None, ErrorKind.CANCELLED, "Словарная операция отменена."),
        (network._ProxyFailure.AUTH, ErrorKind.NETWORK, network._PROXY_AUTH),
        (
            network._ProxyFailure.TUNNEL_TIMEOUT,
            ErrorKind.NETWORK,
            network._PROXY_TUNNEL_TIMEOUT,
        ),
    ],
)
def test_proxy_tunnel_retry_preserves_cancel_auth_and_deadline(
    monkeypatch: pytest.MonkeyPatch,
    proxy_failure: network._ProxyFailure | None,
    kind: ErrorKind,
    message: str,
) -> None:
    proxy = proxy_policy.Proxy("http", "proxy.example", 8080)
    proxy_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 8080)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.2", 8080)),
    ]
    target_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.1", 443)),
    ]

    class Socket:
        closed = False

        def close(self) -> None:
            self.closed = True

        def settimeout(self, _timeout: float) -> None:
            pass

    sock = Socket()
    attempted_addresses = []
    now = [10.0]
    deadline = 20.0
    monkeypatch.setattr(network.time, "monotonic", lambda: now[0])
    operation = Operation()
    monkeypatch.setattr(network, "_proxy_addresses", lambda *_: proxy_addresses)

    def connect(addresses, *_args, **_kwargs):
        attempted_addresses.append(addresses[0])
        return sock

    def tunnel(*_args):
        if proxy_failure is network._ProxyFailure.TUNNEL_TIMEOUT:
            now[0] = deadline
        if proxy_failure is None:
            raise DictionaryError(kind, message)
        raise network._ProxyError(proxy_failure)

    monkeypatch.setattr(network, "_connect_addresses", connect)
    monkeypatch.setattr(network, "_tunnel", tunnel)
    with pytest.raises(DictionaryError) as failure:
        network._connect_through_proxy(proxy, target_addresses, 443, deadline, operation)

    assert failure.value.kind == kind
    assert failure.value.message == message
    assert attempted_addresses == [proxy_addresses[0]]
    assert sock.closed


def test_public_addresses_and_proxy_resolution_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "_resolve", lambda *args: [])
    failure = expect_error(
        DictionaryError,
        lambda: network._public_addresses("dictionary.example", 443, monotonic() + 1, Operation()),
    )
    assert failure.message == "DNS не вернул адресов"
    address = (
        socket.AF_INET,
        socket.SOCK_STREAM,
        6,
        "",
        ("127.0.0.1", 443),
    )
    proxy = proxy_policy.Proxy("http", "proxy.example", 8080)
    failure = expect_error(
        DictionaryError,
        lambda: network._connect_through_proxy(proxy, [address], 443, monotonic() + 1, Operation()),
    )
    assert failure.message == "DNS не вернул адресов прокси."


@pytest.mark.parametrize(
    "line",
    [
        b"HTTP/X 200 OK",
        b"HTTP/2 200 OK",
        b"HTTP/1.1 0200 OK",
        b"HTTP/1.1 " + b"9" * 5000 + b" OK",
        b"HTTP/1.1 200",
    ],
)
def test_invalid_connect_status(monkeypatch: pytest.MonkeyPatch, line: bytes) -> None:
    monkeypatch.setattr(network, "_send_all", lambda *a, **kw: None)
    monkeypatch.setattr(network, "_recv_headers", lambda *a: line + b"\r\n\r\n")
    sock = cast(Any, object())
    proxy = proxy_policy.Proxy("http", "proxy", 80)
    deadline = monotonic() + 1
    op = Operation()
    with pytest.raises(DictionaryError, match="туннель"):
        network._http_tunnel(
            sock,
            "192.0.2.1",
            443,
            proxy,
            deadline,
            op,
        )


def test_socks5_protocol_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "_send_all", lambda *args, **kwargs: None)
    sock = cast(Any, object())

    def reply(*parts: bytes) -> None:
        values = iter(parts)

        def receive(_sock, count: int, *_args, **_kwargs) -> bytes:
            data = next(values)
            assert len(data) == count
            return data

        monkeypatch.setattr(network, "_recv_exact", receive)

    reply(b"\x05\x00\x00\x01", b"\x00" * 6)
    network._socks5_connect(sock, "127.0.0.1", 443, monotonic() + 1, Operation())
    reply(b"\x05\x00\x01\x01")
    deadline = monotonic() + 1
    op = Operation()
    with pytest.raises(DictionaryError):
        network._socks5_connect(sock, "127.0.0.1", 443, deadline, op)
    reply(b"\x04\x00\x00\x01")
    failure = expect_error(
        DictionaryError,
        lambda: network._socks5_connect(sock, "127.0.0.1", 443, monotonic() + 1, Operation()),
    )
    assert failure.message == "Не удалось установить туннель через прокси."
    reply(b"\x05\x00\x00\x03", b"\x02", b"\x00\x00\x00\x00")
    network._socks5_connect(sock, "127.0.0.1", 443, monotonic() + 1, Operation())
    reply(b"\x05\x00\x00\x09")
    expect_error(
        DictionaryError,
        lambda: network._socks5_connect(sock, "127.0.0.1", 443, monotonic() + 1, Operation()),
    )
    expect_error(DictionaryError, lambda: network._socks5_target("not-an-ip"))
    reply(b"\x05\x00")
    network._socks5_auth(
        sock, proxy_policy.Proxy("socks5", "h", 1080), monotonic() + 1, Operation()
    )
    reply(b"\x05\x02")
    expect_error(
        DictionaryError,
        lambda: network._socks5_auth(
            sock, proxy_policy.Proxy("socks5", "h", 1080), monotonic() + 1, Operation()
        ),
    )
    reply(b"\x05\x02", b"\x01\x07")
    expect_error(
        DictionaryError,
        lambda: network._socks5_auth(
            sock,
            proxy_policy.Proxy("socks5", "h", 1080, "user", "pass"),
            monotonic() + 1,
            Operation(),
        ),
    )
    reply(b"\x05\xff")
    expect_error(
        DictionaryError,
        lambda: network._socks5_auth(
            sock, proxy_policy.Proxy("socks5", "h", 1080), monotonic() + 1, Operation()
        ),
    )


def test_send_and_receive_errors() -> None:
    class FakeSocket:
        def __init__(
            self,
            *,
            send_error: bool = False,
            receive_error: bool = False,
            send_limit: int | None = None,
        ):
            self.send_error = send_error
            self.receive_error = receive_error
            self.send_limit = send_limit
            self.sent = 0

        def setblocking(self, flag: bool) -> None:
            pass

        def send(self, view: memoryview) -> int:
            if self.send_error:
                raise OSError("send")
            if self.send_limit is not None:
                if self.send_limit <= 0:
                    return 0
                self.send_limit -= 1
                return 1
            self.sent += len(view)
            return len(view)

        def recv(self, count: int) -> bytes:
            if self.receive_error:
                raise OSError("recv")
            return b""

    expect_error(
        DictionaryError,
        lambda: network._send_all(
            cast(Any, FakeSocket(send_error=True)),
            b"x",
            monotonic() + 1,
            Operation(),
        ),
    )
    expect_error(
        DictionaryError,
        lambda: network._send_all(
            cast(Any, FakeSocket(send_limit=1)),
            b"xx",
            monotonic() + 1,
            Operation(),
        ),
    )
    expect_error(
        DictionaryError,
        lambda: network._send_all(
            cast(Any, FakeSocket()),
            b"x",
            monotonic() - 1,
            Operation(),
        ),
    )
    expect_error(
        DictionaryError,
        lambda: network._recv_exact(
            cast(Any, FakeSocket(receive_error=True)),
            1,
            monotonic() + 1,
            Operation(),
        ),
    )
    expect_error(
        DictionaryError,
        lambda: network._recv_exact(
            cast(Any, FakeSocket()),
            1,
            monotonic() + 1,
            Operation(),
        ),
    )
    expect_error(
        DictionaryError,
        lambda: network._recv_exact(
            cast(Any, FakeSocket()),
            1,
            monotonic() - 1,
            Operation(),
        ),
    )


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
    assert not env_proxy.requests
    assert len(tls_server.requests) == 1

    monkeypatch.delenv("HTTP_PROXY")
    monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{env_proxy.port}")
    monkeypatch.setattr(
        proxy_policy,
        "_settings",
        lambda *_args, **_kwargs: proxy_policy._Settings(f"http://127.0.0.1:{system_proxy.port}"),
    )
    assert fetch(url) == b"ok"
    assert len(env_proxy.requests) == 1
    assert not system_proxy.requests

    monkeypatch.delenv("ALL_PROXY")
    for key in ("HTTP_PROXY", "NO_PROXY"):
        monkeypatch.setenv(key, "other.invalid")
        assert fetch(url) == b"ok"
        monkeypatch.delenv(key)
    assert len(system_proxy.requests) == 2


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
    assert not proxy.requests
    assert len(tls_server.requests) == 1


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
    monkeypatch.setattr(
        proxy_policy,
        "_settings",
        lambda *_args, **_kwargs: proxy_policy._Settings(exceptions=("*.example",)),
    )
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
    assert "wrong-secret" not in shown
    assert "secret-pass" not in shown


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
    assert not proxy.requests
    assert len(calls) == 1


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
    truststore_0104_tls: list[tuple[ssl.SSLSocket, str | None, str | None]],
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    inner = cast(Any, network._tls_context())._ctx
    assert inner.minimum_version == ssl.TLSVersion.TLSv1_2
    assert inner.check_hostname
    assert inner.verify_mode == ssl.CERT_REQUIRED
    assert issubclass(inner.sslsocket_class, network._TimedMixin)
    tls_server.routes["/ok"] = (200, b"ok", {})
    assert fetch(f"https://dictionary.example:{tls_server.port}/ok") == b"ok"
    assert tls_server.sni == ["dictionary.example"]
    assert len(truststore_0104_tls) == 1
    assert truststore_0104_tls[0][1] is not None
    assert truststore_0104_tls[0][2] == "dictionary.example"


def test_truststore_0104_checks_hostname_after_handshake(
    tls_server: _TLSServer,
    truststore_0104_tls: list[tuple[ssl.SSLSocket, str | None, str | None]],
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["wrong.example"] = "127.0.0.1"
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://wrong.example:{tls_server.port}/ok")
    assert failure.value.message == "Не удалось проверить сертификат или имя сервера."
    assert len(truststore_0104_tls) == 1
    assert truststore_0104_tls[0][1] is not None
    assert truststore_0104_tls[0][2] == "wrong.example"
    assert truststore_0104_tls[0][0].fileno() == -1


def test_truststore_0105_keeps_socket_handshake_verifier(
    tls_server: _TLSServer,
    truststore_0105_tls: list[tuple[ssl.SSLSocket, str | None, str | None]],
    allow_loopback: None,
    resolver: SimpleNamespace,
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    tls_server.routes["/ok"] = (200, b"ok", {})
    assert fetch(f"https://dictionary.example:{tls_server.port}/ok") == b"ok"
    assert len(truststore_0105_tls) == 1
    assert truststore_0105_tls[0][1] is not None
    assert truststore_0105_tls[0][2] == "dictionary.example"


def _send_after(server: _TLSServer, sock: Any, delay: float, data: bytes) -> bool:
    if server.closed.wait(delay):
        return False
    with suppress(OSError):
        sock.sendall(data)
        return True
    return False


def test_transport_timeout_defaults() -> None:
    assert (network.TIMEOUT, network.HEADER_TIMEOUT, network.DEADLINE) == (8.0, 20.0, 60.0)


@pytest.mark.parametrize("tls_mode", ["standard", "truststore_0104", "truststore_0105"])
def test_delayed_headers_within_header_timeout_complete_body(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
    tls_mode: str,
) -> None:
    request.getfixturevalue("trusted_tls" if tls_mode == "standard" else f"{tls_mode}_tls")
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.12)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 1.0)
    monkeypatch.setattr(network, "DEADLINE", 5.0)

    def respond(sock: Any) -> None:
        _send_after(tls_server, sock, 0.35, b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")

    tls_server.scripts["/slow"] = respond
    started = monotonic()
    assert fetch(f"https://dictionary.example:{tls_server.port}/slow") == b"hello"
    assert monotonic() - started >= 0.3
    assert captured_tls_sockets
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_header_timeout_raises_http_response_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.1)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 0.4)
    monkeypatch.setattr(network, "DEADLINE", 5.0)

    def stall(_sock: Any) -> None:
        tls_server.closed.wait(5)

    tls_server.scripts["/stall"] = stall
    started = monotonic()
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/stall")
    elapsed = monotonic() - started
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == network._HTTP_TIMEOUT
    assert 0.35 <= elapsed < 2.0
    assert len(tls_server.requests) == 1
    assert captured_tls_sockets
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_fragmented_headers_share_absolute_header_deadline(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.25)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 0.5)
    monkeypatch.setattr(network, "DEADLINE", 5.0)

    def trickle(sock: Any) -> None:
        with suppress(OSError):
            sock.sendall(b"HTTP/1.1 200 OK\r\n")
            for _ in range(10):
                if tls_server.closed.wait(0.15):
                    return
                sock.sendall(b"X-Part: value\r\n")

    tls_server.scripts["/trickle"] = trickle
    started = monotonic()
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/trickle")
    elapsed = monotonic() - started
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == network._HTTP_TIMEOUT
    assert 0.45 <= elapsed < 1.2
    assert len(tls_server.requests) == 1
    assert captured_tls_sockets
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_overall_deadline_wins_over_header_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.1)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 5.0)
    monkeypatch.setattr(network, "DEADLINE", 0.4)

    def stall(_sock: Any) -> None:
        tls_server.closed.wait(5)

    tls_server.scripts["/stall"] = stall
    started = monotonic()
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/stall")
    elapsed = monotonic() - started
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == "Истекло время загрузки."
    assert 0.35 <= elapsed < 1.5
    assert captured_tls_sockets
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_cancellation_during_header_wait_closes_connection(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 5.0)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 5.0)
    monkeypatch.setattr(network, "DEADLINE", 10.0)
    received = Event()
    peer_closed = Event()

    def stall(sock: Any) -> None:
        received.set()
        sock.settimeout(5)
        try:
            while sock.recv(1):
                pass
        except TimeoutError:
            return
        except OSError:
            pass
        peer_closed.set()

    tls_server.scripts["/cancel"] = stall
    target = BytesIO()
    started = monotonic()
    transport = network.PublicTransport()
    operation = Operation(cancelled=received.is_set)
    with pytest.raises(DictionaryError) as failure:
        transport.fetch(
            f"https://dictionary.example:{tls_server.port}/cancel", target, 1024, operation
        )
    assert failure.value.kind == ErrorKind.CANCELLED
    assert monotonic() - started < 2.5
    assert peer_closed.wait(2)
    assert len(tls_server.requests) == 1
    assert not target.getvalue()
    assert captured_tls_sockets
    assert captured_tls_sockets[0].fileno() == -1
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_body_stall_keeps_normal_read_timeout(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.25)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 5.0)
    monkeypatch.setattr(network, "DEADLINE", 5.0)

    def partial(sock: Any) -> None:
        _send_after(tls_server, sock, 0, b"HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\nx")
        tls_server.closed.wait(5)

    tls_server.scripts["/partial"] = partial
    target = BytesIO()
    started = monotonic()
    transport = network.PublicTransport()
    operation = Operation()
    with pytest.raises(DictionaryError) as failure:
        transport.fetch(
            f"https://dictionary.example:{tls_server.port}/partial", target, 1024, operation
        )
    elapsed = monotonic() - started
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == network._BODY_TIMEOUT
    assert 0.2 <= elapsed < 1.5
    assert target.getvalue() == b"x"
    assert captured_tls_sockets
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_delayed_headers_release_body_for_large_slow_response(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.3)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 0.7)
    monkeypatch.setattr(network, "DEADLINE", 6.0)
    body = b"0123456789abcdef" * ((CHUNK + 4096) // 16)
    assert len(body) > CHUNK

    def respond(sock: Any) -> None:
        if tls_server.closed.wait(0.35):
            return
        with suppress(OSError):
            sock.sendall(f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n\r\n".encode())
            for offset in range(0, len(body), 8192):
                if offset and tls_server.closed.wait(0.12):
                    return
                sock.sendall(body[offset : offset + 8192])

    tls_server.scripts["/large"] = respond
    target = BytesIO()
    started = monotonic()
    network.PublicTransport().fetch(
        f"https://dictionary.example:{tls_server.port}/large", target, len(body), Operation()
    )
    elapsed = monotonic() - started
    assert target.getvalue() == body
    assert elapsed > 0.7
    assert captured_tls_sockets
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_redirects_get_independent_header_phases(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.12)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 0.7)
    monkeypatch.setattr(network, "DEADLINE", 5.0)

    def redirect(location: str):
        def respond(sock: Any) -> None:
            _send_after(
                tls_server,
                sock,
                0.3,
                f"HTTP/1.1 302 Found\r\nLocation: {location}\r\nContent-Length: 0\r\n\r\n".encode(),
            )

        return respond

    def final(sock: Any) -> None:
        _send_after(tls_server, sock, 0.3, b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nfinal")

    tls_server.scripts["/start"] = redirect("/next")
    tls_server.scripts["/next"] = redirect("/final")
    tls_server.scripts["/final"] = final
    started = monotonic()
    assert fetch(f"https://dictionary.example:{tls_server.port}/start") == b"final"
    assert monotonic() - started >= 0.8
    assert [path for path, _ in tls_server.requests] == ["/start", "/next", "/final"]
    assert len(captured_tls_sockets) == 3
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_redirect_chain_keeps_original_overall_deadline(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.1)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 5.0)
    monkeypatch.setattr(network, "DEADLINE", 0.9)

    def start(sock: Any) -> None:
        _send_after(
            tls_server,
            sock,
            0.45,
            b"HTTP/1.1 302 Found\r\nLocation: /slow\r\nContent-Length: 0\r\n\r\n",
        )

    def stall(_sock: Any) -> None:
        tls_server.closed.wait(5)

    tls_server.scripts["/start"] = start
    tls_server.scripts["/slow"] = stall
    started = monotonic()
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/start")
    elapsed = monotonic() - started
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == "Истекло время загрузки."
    assert 0.8 <= elapsed < 2.0
    assert [path for path, _ in tls_server.requests] == ["/start", "/slow"]
    assert captured_tls_sockets
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_concurrent_header_deadlines_are_independent(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.2)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 0.8)
    monkeypatch.setattr(network, "DEADLINE", 5.0)
    slow_waiting = Event()

    def slow(sock: Any) -> None:
        slow_waiting.set()
        _send_after(tls_server, sock, 1.0, b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nslow")

    def quick(sock: Any) -> None:
        _send_after(tls_server, sock, 0.2, b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nquick")

    tls_server.scripts["/slow"] = slow
    tls_server.scripts["/quick"] = quick

    def run(path: str) -> tuple[bytes, DictionaryError | None]:
        target = BytesIO()
        try:
            network.PublicTransport().fetch(
                f"https://dictionary.example:{tls_server.port}{path}", target, 1024, Operation()
            )
        except DictionaryError as error:
            return target.getvalue(), error
        return target.getvalue(), None

    with ThreadPoolExecutor(max_workers=2) as pool:
        slow_future = pool.submit(run, "/slow")
        try:
            assert slow_waiting.wait(2)
            assert not tls_server.closed.wait(0.5)
            quick_future = pool.submit(run, "/quick")
            quick_body, quick_error = quick_future.result(timeout=3)
            slow_body, slow_error = slow_future.result(timeout=3)
        finally:
            tls_server.closed.set()
    assert quick_error is None
    assert quick_body == b"quick"
    assert slow_error is not None
    assert slow_error.kind == ErrorKind.NETWORK
    assert slow_error.message == network._HTTP_TIMEOUT
    assert not slow_body
    assert len(captured_tls_sockets) == 2
    assert all(sock._header_deadline is None for sock in captured_tls_sockets)


def test_http_read_error_clears_header_deadline(
    monkeypatch: pytest.MonkeyPatch,
    tls_server: _TLSServer,
    trusted_tls: None,
    allow_loopback: None,
    resolver: SimpleNamespace,
    captured_tls_sockets: list[Any],
) -> None:
    resolver.mapping["dictionary.example"] = "127.0.0.1"
    monkeypatch.setattr(network, "TIMEOUT", 0.5)
    monkeypatch.setattr(network, "HEADER_TIMEOUT", 2.0)
    monkeypatch.setattr(network, "DEADLINE", 5.0)

    def garbage(sock: Any) -> None:
        _send_after(tls_server, sock, 0, b"not-http\r\n\r\n")

    tls_server.scripts["/garbage"] = garbage
    with pytest.raises(DictionaryError) as failure:
        fetch(f"https://dictionary.example:{tls_server.port}/garbage")
    assert failure.value.kind == ErrorKind.NETWORK
    assert failure.value.message == network._HTTP_READ
    assert captured_tls_sockets
    assert captured_tls_sockets[0]._header_deadline is None
    assert captured_tls_sockets[0].fileno() == -1


@pytest.mark.parametrize("cancel", [True, False])
def test_wrapped_tls_stalled_handshake(
    monkeypatch: pytest.MonkeyPatch,
    truststore_0104_tls: list[tuple[ssl.SSLSocket, str | None, str | None]],
    cancel: bool,
) -> None:
    client, server = socket.socketpair()
    with client, server:

        def received():
            return bool(select([server], [], [], 0)[0])

        monkeypatch.setattr(network, "_connect_public", lambda *args: client)
        monkeypatch.setattr(network, "TIMEOUT", 0.3)
        operation = Operation(cancelled=received if cancel else None)
        transport = network.PublicTransport()
        target = BytesIO()
        with pytest.raises(DictionaryError) as failure:
            transport.fetch("https://dictionary.example/", target, 10, operation)
        assert received()
        assert server.recv(4096).startswith(b"\x16\x03")
        assert failure.value.kind == (ErrorKind.CANCELLED if cancel else ErrorKind.NETWORK)
        if not cancel:
            assert failure.value.message == network._TLS_TIMEOUT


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
    proxy = proxy_server("http")
    monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy.port}")
    cancelled = Event()
    sockets = []

    class Pending(socket.socket):
        def connect_ex(self, address):
            sockets.append(self)
            return errno.EINPROGRESS

    def pending(*args):
        cancelled.set()
        return [], [], []

    monkeypatch.setattr(socket, "socket", Pending)
    monkeypatch.setattr(network, "select", pending)
    _expect_cancel(
        f"https://dictionary.example:{tls_server.port}/ok", Operation(cancelled=cancelled.is_set)
    )
    assert sockets
    assert all(sock.fileno() == -1 for sock in sockets)
    assert not proxy.accepted.is_set()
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
    monkeypatch.setattr(
        network,
        "_DNS_QUERY",
        "import sys,time;sys.stderr.write('ready');sys.stderr.flush();time.sleep(30)",
    )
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
    assert proxy_policy._bypass("2001:4860:4860::8888", 443, "[2001:4860:4860:0:0:0:0:8888]:443")
    assert proxy_policy._system_bypass(
        "2001:4860:4860::8888", 443, ("[2001:4860:4860:0:0:0:0:8888]:443",)
    )
    assert proxy_policy._bypass("xn--bcher-kva.example", 443, "bücher.example")
    assert proxy_policy._bypass("bücher.example", 443, "xn--bcher-kva.example")
    assert proxy_policy._system_bypass("xn--bcher-kva.example", 443, ("bücher.example",))
    assert proxy_policy._system_bypass("bücher.example", 443, ("xn--bcher-kva.example",))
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


def test_proxy_environment_empty_value_and_system_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parsed = proxy_policy._environment({"HTTPS_PROXY": "http://upper:1", "https_proxy": ""})
    assert "https" not in parsed
    monkeypatch.setattr(proxy_policy.sys, "platform", "linux")
    assert proxy_policy._settings(monotonic() + 5, Operation()) == proxy_policy._Settings()

    def broken(*_args, **_kwargs):
        raise OSError("secret")

    monkeypatch.setattr(proxy_policy, "_settings", broken)
    with pytest.raises(DictionaryError, match="определить настройки"):
        proxy_policy.select("dictionary.example", 443)


def test_proxy_environment_isolation_matches_mixed_case_names() -> None:
    from tests.conftest import _proxy_environment_names

    names = ("Https_Proxy", "HTTP_PROXY", "all_proxy", "No_Proxy")
    environment: dict[str, str] = {
        key: "value" for key in (*names, "Other_Setting", "HTTP_PROXY_EXTRA")
    }
    assert _proxy_environment_names(environment) == names


def test_windows_policy_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(proxy_policy, "_windows_wpad", lambda *_: True)
    monkeypatch.setattr(
        proxy_policy,
        "_windows_settings",
        lambda: proxy_policy._windows_policy("system:3128", "<local>;*.example:443"),
    )
    assert proxy_policy.select("other.invalid", 443) == proxy_policy.Proxy("http", "system", 3128)
    monkeypatch.setenv("HTTPS_PROXY", "proxy:8080")
    assert proxy_policy.select("localhost", 443) is None
    assert proxy_policy.select("x.example", 443) is None
    assert proxy_policy.select("x.example", 8443) == proxy_policy.Proxy("http", "proxy", 8080)
    monkeypatch.delenv("HTTPS_PROXY")
    for raw, flags in (
        ("", {"detect": True}),
        ("socks=proxy:1080", {}),
        ("https=", {}),
        ("", {"pac": True}),
    ):
        settings = proxy_policy._windows_policy(raw, "", **flags)
        monkeypatch.setattr(proxy_policy, "_windows_settings", lambda selected=settings: selected)
        with pytest.raises(DictionaryError):
            proxy_policy.select("other.invalid", 443)
    monkeypatch.setattr(proxy_policy, "_windows_wpad", lambda *_: False)
    monkeypatch.setattr(
        proxy_policy,
        "_windows_settings",
        lambda: proxy_policy._windows_policy("", "", detect=True),
    )
    assert proxy_policy.select("other.invalid", 443) is None


def test_system_exception_cannot_bypass_explicit_pac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(proxy_policy, "_environment", lambda: {})
    settings = proxy_policy._windows_policy("https=manual:3128", "dictionary.example", pac=True)
    monkeypatch.setattr(proxy_policy, "_settings", lambda *_args, **_kwargs: settings)

    with pytest.raises(DictionaryError, match="не поддерживается"):
        proxy_policy.select("dictionary.example", 443)

    manual = proxy_policy._windows_policy("https=manual:3128", "dictionary.example")
    monkeypatch.setattr(proxy_policy, "_settings", lambda *_args, **_kwargs: manual)
    assert proxy_policy.select("dictionary.example", 443) is None


def test_windows_wpad_detection_distinguishes_inactive_and_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(proxy_policy, "_windows_wpad", lambda *_: False)
    inactive = proxy_policy._windows_policy("", "", detect=True)
    assert inactive.wpad is False
    monkeypatch.setattr(proxy_policy, "_windows_settings", lambda: inactive)
    assert proxy_policy.select("dictionary.example", 443) is None

    monkeypatch.setattr(proxy_policy, "_windows_wpad", lambda *_: True)
    active = proxy_policy._windows_policy("", "", detect=True)
    assert active.detect_wpad is True
    monkeypatch.setattr(proxy_policy, "_windows_settings", lambda: active)
    with pytest.raises(DictionaryError, match="не поддерживается"):
        proxy_policy.select("dictionary.example", 443)

    def failed(*_: object) -> bool:
        raise OSError(12004)

    monkeypatch.setattr(proxy_policy, "_windows_wpad", failed)
    monkeypatch.setattr(
        proxy_policy,
        "_windows_settings",
        lambda: proxy_policy._windows_policy("", "", detect=True),
    )
    with pytest.raises(DictionaryError, match="определить настройки"):
        proxy_policy.select("dictionary.example", 443)


def test_windows_manual_https_skips_wpad_detection(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*_: object) -> bool:
        raise AssertionError("WPAD не должен обнаруживаться при ручном HTTPS-прокси")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(proxy_policy, "_windows_wpad", unexpected)
    settings = proxy_policy._windows_policy("https=manual:8443", "", detect=True)
    assert settings.https == "manual:8443"
    assert not settings.wpad
    assert not settings.detect_wpad
    monkeypatch.setattr(proxy_policy, "_windows_settings", lambda: settings)
    assert proxy_policy.select("dictionary.example", 443) == proxy_policy.Proxy(
        "http", "manual", 8443
    )


def test_windows_wpad_detection_is_limited_and_reports_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(proxy_policy.sys, "platform", "win32")
    monkeypatch.setattr(
        proxy_policy, "_windows_powershell", lambda: r"C:\Windows\System32\powershell.exe"
    )
    deadline = monotonic() + 1
    operation = Operation()
    calls = []

    def run(command, selected_deadline, selected_operation) -> str:
        calls.append((command, selected_deadline, selected_operation))
        return "True\n"

    monkeypatch.setattr(proxy_policy, "_run_limited", run)
    assert proxy_policy._windows_wpad(deadline, operation) is True
    command, selected_deadline, selected_operation = calls[0]
    assert command[:4] == [
        r"C:\Windows\System32\powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
    ]
    assert command[4] == proxy_policy._WINDOWS_WPAD_QUERY
    assert "if (error == 12180) return false;" in command[4]
    assert "throw new Win32Exception(error)" in command[4]
    assert "InvalidOperationException" in command[4]
    assert selected_deadline == deadline
    assert selected_operation is operation

    monkeypatch.setattr(proxy_policy, "_run_limited", lambda *_: "False\n")
    assert proxy_policy._windows_wpad(deadline, operation) is False


def test_environment_proxy_skips_wpad_discovery_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        proxy_policy,
        "_windows_settings",
        lambda: proxy_policy._windows_policy("", "", detect=True),
    )

    def failed(*_: object) -> bool:
        raise OSError(12004)

    monkeypatch.setattr(proxy_policy, "_windows_wpad", failed)
    monkeypatch.setenv("HTTPS_PROXY", "proxy.example:8080")
    assert proxy_policy.select("dictionary.example", 443) == proxy_policy.Proxy(
        "http", "proxy.example", 8080
    )


def test_mac_system_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        proxy_policy,
        "_mac_settings",
        lambda *_: (
            """<dictionary> {
    ExceptionsList : <array> {
        0 : *.example
        1 : 192.0.2.0/24
    }
    HTTPSEnable : 1
    HTTPSProxy : ::1
    HTTPSPort : 8080
    ExcludeSimpleHostnames : 1
}"""
        ),
    )
    assert proxy_policy.select("repository.invalid", 443) == proxy_policy.Proxy("http", "::1", 8080)
    for host in ("dictionary.example", "192.0.2.3", "local"):
        assert proxy_policy.select(host, 443) is None


@pytest.mark.parametrize("section", sorted(proxy_policy._MAC_SECTIONS))
def test_mac_scoped_configuration_without_routing_is_accepted(section: str) -> None:
    output = f"""<dictionary> {{
    HTTPSEnable : 1
    HTTPSProxy : manual
    HTTPSPort : 8443
    {section} : <dictionary> {{
        0 : <dictionary> {{
            HTTPSEnable : 0
        }}
    }}
}}"""
    assert proxy_policy._mac_policy(output) == proxy_policy._Settings("manual:8443")


@pytest.mark.parametrize("section", sorted(proxy_policy._MAC_SECTIONS))
def test_mac_scoped_configuration_repeating_global_route_is_accepted(section: str) -> None:
    output = f"""<dictionary> {{
    ExceptionsList : <array> {{
        0 : *.example
    }}
    ExcludeSimpleHostnames : 1
    HTTPSEnable : 1
    HTTPSProxy : manual
    HTTPSPort : 8443
    {section} : <dictionary> {{
        0 : <dictionary> {{
            ExceptionsList : <array> {{
                0 : *.example
            }}
            ExcludeSimpleHostnames : 1
            HTTPSEnable : 1
            HTTPSProxy : manual
            HTTPSPort : 8443
        }}
    }}
}}"""
    assert proxy_policy._mac_policy(output) == proxy_policy._Settings(
        "manual:8443", ("*.example", "<local>")
    )


@pytest.mark.parametrize("section", sorted(proxy_policy._MAC_SECTIONS))
def test_mac_scoped_configuration_with_different_route_is_rejected(section: str) -> None:
    output = f"""<dictionary> {{
    HTTPSEnable : 1
    HTTPSProxy : manual
    HTTPSPort : 8443
    {section} : <dictionary> {{
        0 : <dictionary> {{
            HTTPSEnable : 1
            HTTPSProxy : other
            HTTPSPort : 9443
        }}
    }}
}}"""
    with pytest.raises(DictionaryError, match="не поддерживается"):
        proxy_policy._mac_policy(output)


def test_mac_environment_route_ignores_scoped_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        proxy_policy,
        "_mac_settings",
        lambda *_: (
            """<dictionary> {
    HTTPSEnable : 1
    HTTPSProxy : system
    HTTPSPort : 8443
    __SCOPED__ : <dictionary> {
        en0 : <dictionary> {
            HTTPSEnable : 1
            HTTPSProxy : other
            HTTPSPort : 9443
        }
    }
}"""
        ),
    )
    monkeypatch.setenv("HTTPS_PROXY", "override:3128")
    assert proxy_policy.select("dictionary.example", 443) == proxy_policy.Proxy(
        "http", "override", 3128
    )


def test_mac_scoped_exceptions_affect_environment_route_bypass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        proxy_policy,
        "_mac_settings",
        lambda *_: (
            """<dictionary> {
    HTTPSEnable : 1
    HTTPSProxy : system
    HTTPSPort : 8443
    __SERVICES__ : <dictionary> {
        service : <dictionary> {
            ExceptionsList : <array> {
                0 : scoped.example
            }
            HTTPSEnable : 1
            HTTPSProxy : system
            HTTPSPort : 8443
        }
    }
}"""
        ),
    )
    monkeypatch.setenv("HTTPS_PROXY", "override:3128")
    with pytest.raises(DictionaryError, match="не поддерживается"):
        proxy_policy.select("dictionary.example", 443)
    monkeypatch.setenv("NO_PROXY", "dictionary.example")
    assert proxy_policy.select("dictionary.example", 443) is None


def test_mac_no_proxy_skips_system_settings_for_environment_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HTTPS_PROXY", "override:3128")
    monkeypatch.setenv("NO_PROXY", "dictionary.example")

    def unexpected(*_args: object, **_kwargs: object) -> str:
        raise AssertionError("Системные настройки не должны читаться")

    monkeypatch.setattr(proxy_policy, "_mac_settings", unexpected)
    assert proxy_policy.select("dictionary.example", 443) is None


def test_mac_settings_request_full_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def run(command, deadline, operation):
        calls.append(command)
        return "<dictionary> {}"

    monkeypatch.setattr(proxy_policy, "_run_limited", run)
    assert proxy_policy._mac_settings(monotonic() + 5, Operation()) == "<dictionary> {}"
    assert calls == [["/usr/sbin/scutil", "-d", "--proxy"]]


def test_proxy_bypass_edge_cases() -> None:
    assert not proxy_policy._bypass("dictionary.example", 443, ",,<local>,")
    assert not proxy_policy._bypass("dictionary.example", 443, "other.example:443")
    assert proxy_policy._split_host_port("[::1") == ("[::1", None)
    assert proxy_policy._split_host_port("[::1]") == ("::1", None)
    assert proxy_policy._split_host_port("[::1]:abc") == ("[::1]:abc", None)
    assert proxy_policy._split_host_port("host:abc") == ("host:abc", None)
    assert proxy_policy._split_host_port("host:443") == ("host", 443)


@pytest.mark.parametrize(
    "raw",
    ["", "http://host:bad", "http://host:0", "http://host:80/path", "http://host:80?x"],
)
def test_proxy_parse_rejects_invalid(raw: str) -> None:
    with pytest.raises(DictionaryError) as failure:
        proxy_policy._parse(raw)
    assert failure.value.message == "Некорректные настройки прокси."


def test_proxy_parse_helpers_and_unsupported_scheme() -> None:
    for host in ("", "."):
        with pytest.raises(DictionaryError):
            proxy_policy._proxy_host(host)
    with pytest.raises(DictionaryError):
        proxy_policy._proxy_host("\ud800")
    with pytest.raises(DictionaryError):
        proxy_policy._proxy_port(0, "http")
    assert proxy_policy._proxy_port(None, "http") == 80
    assert proxy_policy._proxy_port(None, "socks5") == 1080
    with pytest.raises(DictionaryError):
        proxy_policy._proxy_credentials(None, "secret", "http")
    with pytest.raises(DictionaryError):
        proxy_policy._proxy_credentials("u" * 256, None, "socks5")
    with pytest.raises(DictionaryError):
        proxy_policy._proxy_credentials("u", "p" * 256, "socks5")
    assert proxy_policy._proxy_credentials("user", None, "http") == ("user", "")
    assert proxy_policy._parse("http://proxy.example.") == proxy_policy.Proxy(
        "http", "proxy.example.", 80
    )
    with pytest.raises(DictionaryError) as failure:
        proxy_policy._parse("ftp://proxy.example:21")
    assert failure.value.message == "Прокси этого типа не поддерживается."
    assert proxy_policy._parse("socks5://proxy.example").port == 1080


@pytest.mark.parametrize("key", ["HTTP_PROXY", "NO_PROXY"])
def test_system_proxies_do_not_override_environment(
    monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    monkeypatch.setattr(
        proxy_policy,
        "_settings",
        lambda *_args, **_kwargs: proxy_policy._windows_policy(
            "http=other:1;https=system:2", "*.example"
        ),
    )
    monkeypatch.setenv(key, "other.invalid")
    assert proxy_policy.select("dictionary.invalid", 443) == proxy_policy.Proxy("http", "system", 2)
    monkeypatch.setenv("HTTPS_PROXY", "override:3")
    result = proxy_policy.select("dictionary.example", 443)
    assert result == (None if key == "HTTP_PROXY" else proxy_policy.Proxy("http", "override", 3))


@pytest.mark.parametrize("key", ["ProxyAutoConfigEnable", "ProxyAutoDiscoveryEnable"])
def test_automatic_policy(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    settings = proxy_policy._mac_policy("<dictionary> {\n" + key + " : 1\n}")
    monkeypatch.setattr(proxy_policy, "_settings", lambda *_args, **_kwargs: settings)
    with pytest.raises(DictionaryError, match="не поддерживается"):
        proxy_policy.select("dictionary.example", 443)
    monkeypatch.setenv("HTTPS_PROXY", "override:3")
    assert proxy_policy.select("dictionary.example", 443) == proxy_policy.Proxy(
        "http", "override", 3
    )


def test_manual_system_route_survives_wpad_and_pac_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    manual = proxy_policy._windows_policy("https=manual:8443", "", detect=True)
    monkeypatch.setattr(proxy_policy, "_windows_settings", lambda: manual)
    assert proxy_policy.select("dictionary.example", 443) == proxy_policy.Proxy(
        "http", "manual", 8443
    )
    pac = proxy_policy._windows_policy("https=manual:8443", "", pac=True)
    monkeypatch.setattr(proxy_policy, "_windows_settings", lambda: pac)
    with pytest.raises(DictionaryError, match="не поддерживается"):
        proxy_policy.select("dictionary.example", 443)
    monkeypatch.setattr(proxy_policy, "_windows_wpad", lambda *_: True)
    wpad_only = proxy_policy._windows_policy("", "", detect=True)
    monkeypatch.setattr(proxy_policy, "_windows_settings", lambda: wpad_only)
    with pytest.raises(DictionaryError, match="не поддерживается"):
        proxy_policy.select("dictionary.example", 443)


def test_mac_settings_obey_deadline_and_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    class Process:
        returncode: int | None = None

        def __init__(self, *, kill_error: bool = False, complete_on_wait: bool = False) -> None:
            self.polls = 0
            self.kill_error = kill_error
            self.complete_on_wait = complete_on_wait
            self.completed = False

        def poll(self) -> int | None:
            self.polls += 1
            return self.returncode

        def wait(self, timeout: float) -> int:
            if self.completed:
                self.returncode = 0
                return 0
            raise subprocess.TimeoutExpired("scutil", timeout)

        def kill(self) -> None:
            if self.kill_error:
                raise OSError
            if self.complete_on_wait:
                self.completed = True

    monkeypatch.setattr(proxy_policy, "_PENDING", set())
    process = Process(complete_on_wait=True)
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)
    deadline = monotonic() + 0.1
    operation = Operation()
    with pytest.raises(TimeoutError):
        proxy_policy._run_limited(["scutil"], deadline, operation)
    assert process.returncode == 0
    assert process not in proxy_policy._PENDING

    monkeypatch.setattr(proxy_policy.sys, "platform", "darwin")
    monkeypatch.setattr(proxy_policy, "_mac_settings", lambda deadline, operation: _raise_timeout())
    deadline = monotonic() + 1
    with pytest.raises(DictionaryError, match="время загрузки"):
        proxy_policy.select("dictionary.example", 443, deadline=deadline)


@pytest.mark.parametrize("cancel", [True, False])
@pytest.mark.parametrize("kill_error", [True, False])
def test_mac_settings_retain_unstopped_process_and_original_error(
    monkeypatch: pytest.MonkeyPatch, cancel: bool, kill_error: bool
) -> None:
    class Process:
        def __init__(self, kill_error: bool) -> None:
            self.returncode: int | None = None
            self.polls = 0
            self.completed = False
            self.kill_error = kill_error

        def poll(self) -> int | None:
            self.polls += 1
            return self.returncode

        def wait(self, timeout: float) -> int:
            if self.completed:
                self.returncode = 0
                return 0
            raise subprocess.TimeoutExpired("scutil", timeout)

        def kill(self) -> None:
            if self.kill_error:
                raise OSError

    process = Process(kill_error)
    cancel_after = 2

    def cancelled() -> bool:
        return process.polls >= cancel_after

    monkeypatch.setattr(proxy_policy, "_PENDING", set())
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: process)
    operation = Operation(cancelled=cancelled if cancel else None)
    deadline = monotonic() + 5 if cancel else monotonic() + 0.05
    if cancel:
        with pytest.raises(DictionaryError) as failure:
            proxy_policy._run_limited(["scutil"], deadline, operation)
        assert failure.value.kind == ErrorKind.CANCELLED
    else:
        with pytest.raises(TimeoutError):
            proxy_policy._run_limited(["scutil"], deadline, operation)
    assert process in proxy_policy._PENDING
    process.completed = True
    proxy_policy._reap_settings()
    assert process not in proxy_policy._PENDING


def test_mac_settings_limit_pending_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    class Process:
        returncode: int | None = None
        completed = False

        def poll(self) -> int | None:
            return self.returncode

        def wait(self, timeout: float) -> int:
            if self.completed:
                self.returncode = 0
                return 0
            raise subprocess.TimeoutExpired("scutil", timeout)

        def kill(self) -> None:
            pass

    process = Process()
    spawned: list[Process] = []
    monkeypatch.setattr(proxy_policy, "_PENDING", set())
    monkeypatch.setattr(proxy_policy, "_SETTINGS_SLOTS", BoundedSemaphore(1))

    def start(*_args: object, **_kwargs: object) -> Process:
        spawned.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", start)
    deadline = monotonic() + 0.05
    operation = Operation()
    with pytest.raises(TimeoutError):
        proxy_policy._run_limited(["scutil"], deadline, operation)
    assert process in proxy_policy._PENDING
    second_deadline = monotonic() + 0.05
    with pytest.raises(TimeoutError):
        proxy_policy._run_limited(["scutil"], second_deadline, operation)
    assert spawned == [process]
    process.completed = True
    proxy_policy._reap_settings()
    assert process not in proxy_policy._PENDING
    assert proxy_policy._SETTINGS_SLOTS.acquire(blocking=False)
    proxy_policy._SETTINGS_SLOTS.release()


def _raise_timeout() -> str:
    raise TimeoutError


def test_proxy_retry_ignores_diagnostic_wording(monkeypatch: pytest.MonkeyPatch) -> None:
    proxy = proxy_policy.Proxy("http", "proxy.example", 8080)
    proxy_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 8080)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.2", 8080)),
    ]
    target_addresses: list[network._AddressInfo] = [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.1", 443)),
    ]

    class Socket:
        def close(self) -> None:
            pass

        def settimeout(self, _timeout: float) -> None:
            pass

    sockets = [Socket(), Socket()]
    attempts = []
    monkeypatch.setattr(network, "_proxy_addresses", lambda *_: proxy_addresses)

    def connect(addresses, _deadline, _operation, **_kwargs):
        attempts.append(addresses[0])
        return sockets[len(attempts) - 1]

    def tunnel(sock, *_args):
        if sock is sockets[0]:
            error = network._ProxyError(network._ProxyFailure.TUNNEL)
            error.message = "Изменённая формулировка."
            raise error

    monkeypatch.setattr(network, "_connect_addresses", connect)
    monkeypatch.setattr(network, "_tunnel", tunnel)
    result = network._connect_through_proxy(
        proxy, target_addresses, 443, monotonic() + 1, Operation()
    )
    assert result is sockets[1]
    assert attempts == proxy_addresses


def test_run_limited_returns_output_without_pending_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(proxy_policy, "_PENDING", set())
    popen = subprocess.Popen
    options = {}

    def run(*args, **kwargs):
        options.update(kwargs)
        return popen(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", run)
    output = proxy_policy._run_limited(
        [sys.executable, "-c", "print('ok')"], monotonic() + 5, Operation()
    )
    assert output.strip() == "ok"
    assert options["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert not proxy_policy._PENDING


@pytest.mark.parametrize("auth", ["user", "user:", ":pass", "ю" * 128 + ":p", "user:" + "ю" * 128])
def test_socks_credentials(auth: str) -> None:
    with pytest.raises(DictionaryError):
        proxy_policy._parse("socks5://" + auth + "@proxy")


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
