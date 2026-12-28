"""Управляемый потоковый HTTP/HTTPS-стенд для проверки сетевого бюджета."""

import json
import ssl
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from typing import Any

CERTS = Path(__file__).with_name("certs")
Route = Callable[["Handler"], None]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    @property
    def lab(self) -> "Server":
        assert isinstance(self.server, Server)
        return self.server

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def dispatch(self) -> None:
        self.lab.requests.append((self.command, self.path))
        route = self.lab.routes.get(self.path)
        if route is None:
            self.send(404, b"not found")
            return
        route(self)

    def do_GET(self) -> None:
        self.dispatch()

    def do_POST(self) -> None:
        self.dispatch()

    def do_DELETE(self) -> None:
        self.dispatch()

    def send(
        self,
        status: int,
        body: bytes | str = b"",
        headers: dict[str, str] | None = None,
        *,
        length: int | None = None,
    ) -> None:
        raw = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        if status not in (204, 304):
            self.send_header("Content-Length", str(len(raw) if length is None else length))
        self.send_header("Connection", "close")
        self.end_headers()
        if raw and status not in (204, 304):
            try:
                self.wfile.write(raw)
                self.wfile.flush()
            except OSError:
                self.lab.disconnected.set()

    def send_json(self, status: int, data: Any) -> None:
        self.send(
            status,
            json.dumps(data, ensure_ascii=False).encode(),
            {"Content-Type": "application/json"},
        )

    def send_chunks(self, status: int, chunks: list[bytes], total: int, delay: float = 0.0) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(total))
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            for chunk in chunks:
                if delay:
                    self.lab.sleep(delay)
                self.wfile.write(chunk)
                self.wfile.flush()
        except OSError:
            self.lab.disconnected.set()


class Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, routes: dict[str, Route] | None = None, *, tls: bool = False):
        self.routes: dict[str, Route] = routes or {}
        self.requests: list[tuple[str, str]] = []
        self.stopping = Event()
        self.disconnected = Event()
        self.received = bytearray()
        self.tls_context: ssl.SSLContext | None = None
        if tls:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(CERTS / "server.pem", CERTS / "server.key")
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            self.tls_context = context
        super().__init__(("127.0.0.1", 0), Handler)
        self.port = self.server_address[1]
        self.thread = Thread(target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)

    def start(self) -> "Server":
        self.thread.start()
        return self

    def sleep(self, seconds: float) -> None:
        self.stopping.wait(seconds)

    def get_request(self):
        sock, address = super().get_request()
        if self.tls_context is None:
            return sock, address
        sock.settimeout(5)
        wrapped = self.tls_context.wrap_socket(sock, server_side=True)
        wrapped.settimeout(None)
        return wrapped, address

    def handle_error(self, request, client_address) -> None:
        pass

    def close(self) -> None:
        self.stopping.set()
        self.shutdown()
        self.thread.join(5)
        self.server_close()

    def __enter__(self) -> "Server":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.close()


def json_route(data: Any, status: int = 200) -> Route:
    def route(handler: BaseHTTPRequestHandler) -> None:
        Handler.send_json(handler, status, data)  # type: ignore[arg-type]

    return route


def bytes_route(data: bytes, status: int = 200) -> Route:
    def route(handler: BaseHTTPRequestHandler) -> None:
        Handler.send(handler, status, data)  # type: ignore[arg-type]

    return route
