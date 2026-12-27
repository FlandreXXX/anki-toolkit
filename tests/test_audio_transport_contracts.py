"""Контрактные проверки чтения ответов API, обхода прокси и приёма установки."""

import json
import socket
import ssl
import time
from http.client import HTTPException, IncompleteRead
from threading import Thread

import pytest

from anki_toolkit.audio import transport
from anki_toolkit.audio.transport import AudioError

from .audio_http import CERTS
from .audio_http import Handler as LabHandler
from .audio_http import Server as LabServer
from .audio_server import Server, aivmx

PROXY_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
)


@pytest.fixture(autouse=True)
def clean_proxy_env(monkeypatch):
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def trusted_tls(monkeypatch):
    original = ssl.create_default_context
    monkeypatch.setattr(
        ssl, "create_default_context", lambda: original(cafile=str(CERTS / "ca.pem"))
    )


def _base(port: int, tls: bool) -> str:
    return f"{'https' if tls else 'http'}://127.0.0.1:{port}"


@pytest.mark.parametrize("tls", [False, True], ids=["http", "https"])
@pytest.mark.parametrize("raw", [b"[]", b'{"ok": true}'], ids=["array", "object"])
def test_api_rejects_body_shorter_than_content_length(tls, raw, trusted_tls):
    def route(handler):
        LabHandler.send(
            handler,
            200,
            raw,
            {"Content-Type": "application/json"},
            length=len(raw) + 32,
        )

    with LabServer({"/api": route}, tls=tls) as lab:
        url = _base(lab.port, tls) + "/api"
        with pytest.raises(AudioError) as error:
            transport.request(url, timeout=2.0)
        assert error.value.kind == "unavailable"
        assert str(error.value) == transport.API_INCOMPLETE
        assert lab.requests == [("GET", "/api")]


@pytest.mark.parametrize("tls", [False, True], ids=["http", "https"])
def test_api_accepts_close_delimited_json_without_content_length(tls, trusted_tls):
    def route(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(b'{"ok": true}')
        handler.wfile.flush()

    with LabServer({"/api": route}, tls=tls) as lab:
        assert transport.request(_base(lab.port, tls) + "/api", timeout=2.0) == {"ok": True}


@pytest.mark.parametrize("tls", [False, True], ids=["http", "https"])
def test_api_accepts_204_without_content_length(tls, trusted_tls):
    with LabServer({"/api": lambda handler: LabHandler.send(handler, 204)}, tls=tls) as lab:
        assert transport.request(_base(lab.port, tls) + "/api", timeout=2.0) is None
        assert lab.requests == [("GET", "/api")]


@pytest.mark.parametrize("tls", [False, True], ids=["http", "https"])
@pytest.mark.parametrize("data", [[], {"ok": True}], ids=["array", "object"])
def test_api_accepts_json_with_exact_content_length(tls, data, trusted_tls):
    def route(handler):
        LabHandler.send_json(handler, 200, data)

    with LabServer({"/api": route}, tls=tls) as lab:
        assert transport.request(_base(lab.port, tls) + "/api", timeout=2.0) == data


@pytest.mark.parametrize(
    "value",
    ["-1", "abc", "+4", "²", str(transport.LIMIT + 1)],
    ids=["negative", "non-numeric", "plus", "superscript", "over-limit"],
)
def test_api_rejects_invalid_or_oversized_content_length(value, trusted_tls):
    def route(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", value)
        handler.send_header("Connection", "close")
        handler.end_headers()
        try:
            handler.wfile.write(b"[]")
            handler.wfile.flush()
        except OSError:
            handler.lab.disconnected.set()

    with LabServer({"/api": route}) as lab:
        url = _base(lab.port, False) + "/api"
        with pytest.raises(AudioError) as error:
            transport.request(url, timeout=2.0)
        assert error.value.kind == "incompatible"
        assert str(error.value) == transport.API_ERROR


class HeadersOnlyResponse:
    status = 200

    def __init__(self, length: str):
        self.headers = {"Content-Length": length}

    def __enter__(self):
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read1(self, size: int = -1) -> bytes:
        raise AssertionError("тело не должно читаться")


@pytest.mark.parametrize(
    "value",
    ["١٢", "１２", "१२"],
    ids=["arabic-indic", "fullwidth", "devanagari"],
)
def test_api_rejects_non_ascii_digits_in_content_length(monkeypatch, value):
    monkeypatch.setattr(transport, "_open", lambda *args: HeadersOnlyResponse(value))
    url = "http://127.0.0.1/api"
    with pytest.raises(AudioError) as error:
        transport.request(url, timeout=2.0)
    assert error.value.kind == "incompatible"
    assert str(error.value) == transport.API_ERROR


class BrokenBodyResponse:
    status = 200

    def __init__(self, error: Exception):
        self.error = error
        self.headers = {"Content-Length": "10"}

    def __enter__(self):
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read1(self, size: int = -1) -> bytes:
        raise self.error


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (IncompleteRead(b"[]", 8), transport.API_INCOMPLETE),
        (HTTPException("обрыв"), transport.UNREACHABLE),
    ],
    ids=["incomplete-read", "http-exception"],
)
def test_api_rejects_body_exception(monkeypatch, failure, message):
    monkeypatch.setattr(transport, "_open", lambda *args: BrokenBodyResponse(failure))
    with pytest.raises(AudioError) as error:
        transport.request("http://127.0.0.1/api", timeout=2.0)
    assert error.value.kind == "unavailable"
    assert str(error.value) == message


def test_api_body_timeout_stays_unavailable(trusted_tls):
    def route(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", "1000")
        handler.send_header("Connection", "close")
        handler.end_headers()
        try:
            for _ in range(20):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                handler.lab.sleep(0.05)
        except OSError:
            handler.lab.disconnected.set()

    with LabServer({"/api": route}, tls=True) as lab:
        url = _base(lab.port, True) + "/api"
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            transport.request(url, timeout=0.2)
        assert error.value.kind == "unavailable"
        assert str(error.value) == transport.UNREACHABLE
        assert time.monotonic() - before < 1.0


def test_https_proxy_bypassed_for_no_proxy_host(trusted_tls, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "https://user:secret@127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with LabServer(
        {"/ok": lambda handler: LabHandler.send_json(handler, 200, {"ok": True})},
        tls=True,
    ) as lab:
        result = transport.request(_base(lab.port, True) + "/ok", timeout=2.0, public=True)
        assert result == {"ok": True}
        assert lab.requests == [("GET", "/ok")]


def test_https_proxy_without_bypass_is_rejected(trusted_tls, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "https://user:secret@127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    with LabServer(
        {"/ok": lambda handler: LabHandler.send_json(handler, 200, {"ok": True})},
        tls=True,
    ) as lab:
        url = _base(lab.port, True) + "/ok"
        with pytest.raises(AudioError) as error:
            transport.request(url, timeout=1.0, public=True)
        assert error.value.kind == "proxy"
        assert "HTTPS-прокси" in str(error.value)
        assert lab.requests == []


def test_http_proxy_is_not_rejected(monkeypatch):
    target = "http://example.invalid/model"
    with LabServer(
        {target: lambda handler: LabHandler.send_json(handler, 200, {"ok": True})}
    ) as lab:
        monkeypatch.setenv("HTTP_PROXY", f"http://user:secret@127.0.0.1:{lab.port}")
        monkeypatch.setenv("NO_PROXY", "")
        assert transport.request(target, timeout=2.0, public=True) == {"ok": True}
        assert lab.requests == [("GET", target)]


def test_audio_server_install_rejects_truncated_request_body():
    boundary = "truncated-boundary"
    body = (
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="model.aivmx"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        + aivmx()
        + f"\r\n--{boundary}--\r\n".encode()
    )
    request = (
        "POST /aivm_models/install HTTP/1.1\r\n"
        "Host: 127.0.0.1\r\n"
        f"Content-Type: multipart/form-data; boundary={boundary}\r\n"
        f"Content-Length: {len(body) + 128}\r\n"
        "Connection: close\r\n\r\n"
    ).encode() + body
    with Server(0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as client:
                client.sendall(request)
                client.shutdown(socket.SHUT_WR)
                response = bytearray()
                while True:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    response.extend(chunk)
            head, _, raw = bytes(response).partition(b"\r\n\r\n")
            assert head.startswith(b"HTTP/1.0 400")
            assert json.loads(raw) == {"detail": "Тело запроса оборвано"}
            assert server.models == {}
            assert server.files == {}
        finally:
            server.shutdown()
            thread.join(5)
            assert not thread.is_alive()
