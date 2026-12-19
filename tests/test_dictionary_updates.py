import errno
import http.client
import json
import socket
import sqlite3
import ssl
import subprocess
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore, Event, Thread
from time import monotonic
from typing import IO, Any

import pytest

from anki_toolkit.dictionaries import (
    DictionaryError,
    DictionaryService,
    ErrorKind,
    Operation,
    network,
)
from anki_toolkit.dictionaries.model import Progress
from anki_toolkit.dictionaries.service import _newer_revision
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME

from .dictionary_fixtures import archive, index, pitch

type Response = tuple[int, bytes, dict[str, str]]


@pytest.fixture
def publication_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Response]]:
    routes: dict[str, Response] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, body, headers = routes.get(self.path, (404, b"", {}))
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()

        def loopback(
            _host: str,
            _port: int,
            *,
            started: float,
            operation: Operation,
        ) -> http.client.HTTPConnection:
            return http.client.HTTPConnection(
                "127.0.0.1", server.server_port, timeout=network._budget(started)
            )

        # Меняется только соединение теста. Маршруты, ограничения и редиректы обрабатывает сервис.
        monkeypatch.setattr(network, "_PublicHTTPS", loopback)
        try:
            yield routes
        finally:
            server.shutdown()
            thread.join(5)


def _json(document: dict[str, Any]) -> Response:
    return 200, json.dumps(document).encode(), {}


def test_update_check_reads_channel_from_verified_zip(tmp_path: Path) -> None:
    requests: list[str] = []

    class Transport:
        def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None:
            requests.append(url)
            raise DictionaryError(ErrorKind.NETWORK, "Контрольный запрос.")

    root = tmp_path / "data"
    service = DictionaryService(root, _transport=Transport())
    service.import_archive(
        archive(tmp_path / "a.zip", index("A", remote=True), [pitch(0)]), source_id="demo"
    )
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        (raw,) = db.execute("SELECT manifest FROM sources WHERE id = 'demo'").fetchone()
        manifest = json.loads(raw)
        url = "https://other.example/index.json"
        manifest["source"]["index_url"] = manifest["archive"]["index"]["index_url"] = url
        db.execute("UPDATE sources SET manifest = ? WHERE id = 'demo'", (json.dumps(manifest),))
    with pytest.raises(DictionaryError, match=r"index\.json") as failure:
        service.check_updates("demo")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH
    assert not requests


@pytest.mark.parametrize("revision", [7, "другая ревизия", None])
def test_grouped_update_check_isolates_a_broken_source(tmp_path: Path, revision: object) -> None:
    """Отказ одного источника не прерывает групповую проверку остальных."""
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="broken")
    service.import_archive(archive(tmp_path / "b.zip", index("B"), [pitch(1)]), source_id="local")
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        (raw,) = db.execute("SELECT manifest FROM sources WHERE id = 'broken'").fetchone()
        if revision is None:
            broken = "{broken"
        else:
            manifest = json.loads(raw)
            manifest["archive"]["index"]["revision"] = revision
            broken = json.dumps(manifest)
        db.execute("UPDATE sources SET manifest = ? WHERE id = 'broken'", (broken,))
    checks = service.check_updates()
    assert [(item.source_id, item.status) for item in checks] == [
        ("broken", "unknown"),
        ("local", "unsupported"),
    ]
    assert checks[0].error is not None
    assert checks[0].error["kind"] == "metadata_mismatch"
    # Явно выбранный источник по-прежнему сообщает типизированную ошибку.
    with pytest.raises(DictionaryError) as failure:
        service.check_updates("broken")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH
    with pytest.raises(DictionaryError) as failure:
        service.check_updates(operation=Operation(cancelled=lambda: True))
    assert failure.value.kind == ErrorKind.CANCELLED


def test_grouped_update_propagates_cancellation_from_transport(tmp_path: Path) -> None:
    cancelled = Event()
    requests: list[str] = []

    class Transport:
        def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None:
            requests.append(url)
            cancelled.set()
            operation.check()

    service = DictionaryService(tmp_path / "data", _transport=Transport())
    source = archive(tmp_path / "a.zip", index("A", remote=True), [pitch(0)])
    for source_id in ("first", "second"):
        service.import_archive(source, source_id=source_id)
    with pytest.raises(DictionaryError) as failure:
        service.check_updates(operation=Operation(cancelled=cancelled.is_set))
    assert failure.value.kind == ErrorKind.CANCELLED
    assert requests == ["https://dictionary.example/index.json"]


def test_yomitan_update_lifecycle(tmp_path: Path, publication_server: dict[str, Response]) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    a = archive(tmp_path / "a.zip", index("A", remote=True), [pitch(0)])
    b = archive(tmp_path / "b.zip", index("B", remote=True), [pitch(2)])
    service.import_archive(a, source_id="network")
    other = archive(tmp_path / "local.zip", index("local"), [pitch(1)])
    service.import_archive(other, source_id="local")
    assert service.check_updates("network")[0].status == "unknown"
    assert service.check_updates("local")[0].status == "unsupported"
    # Внешний индекс может опустить URL. В этом случае Yomitan использует установленный downloadUrl.
    external = index("B", remote=True)
    del external["downloadUrl"]
    publication_server["/index.json"] = _json(external)
    publication_server["/pitch.zip"] = 200, b.read_bytes(), {}
    check = service.check_updates("network")[0]
    assert (check.status, check.installed_revision, check.external_revision) == (
        "available",
        "A",
        "B",
    )
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 0}
    result = service.update("network")
    assert result.result is not None
    assert result.result.installation.archive.index.revision == "B"
    assert service.check_updates("network")[0].status == "current"
    assert [row.pitch["position"] for row in service.lookup("文句", "もんく").matches] == [2, 1]
    assert (
        DictionaryService(root).verify("network").archive.sha256
        == sha256(b.read_bytes()).hexdigest()
    )

    b_changed = archive(tmp_path / "b-new.zip", index("B", remote=True), [pitch(3)])
    publication_server["/pitch.zip"] = 200, b_changed.read_bytes(), {}
    with pytest.raises(DictionaryError) as failure:
        service.update("network")
    assert failure.value.kind == ErrorKind.CONFLICT
    assert service.update("network", replace_same_revision=True).result is not None
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 3}
    publication_server["/index.json"] = _json(index("A", remote=True))
    stalled = service.update("network")
    assert stalled.check.status == "unknown"
    assert stalled.result is None
    assert stalled.check.error is not None
    assert stalled.check.error["kind"] == ErrorKind.METADATA_MISMATCH
    publication_server["/pitch.zip"] = 200, a.read_bytes(), {}
    assert service.update("network", replace_same_revision=True) == stalled
    assert service.lookup("文句", "もんく").matches[0].revision == "B"
    # Как в Yomitan, сведения о канале берутся из установленного ZIP.
    publication_server["/index.json"] = _json(index("C"))
    assert service.check_updates("network")[0].status == "available"
    publication_server["/index.json"] = _json(
        index("C", remote=True) | {"indexUrl": "https://different.example/index.json"}
    )
    check = service.check_updates("network")[0]
    assert check.status == "unknown"
    assert check.error is not None
    assert check.error["kind"] == ErrorKind.METADATA_MISMATCH


def test_update_failures_preserve_installed_set(
    tmp_path: Path,
    publication_server: dict[str, Response],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = DictionaryService(tmp_path / "data")
    port_routes = publication_server
    first = archive(tmp_path / "a.zip", index("A", remote=True), [pitch(0)])
    original = service.import_archive(first, source_id="demo").installation
    second = archive(tmp_path / "b.zip", index("B", remote=True), [pitch(1)])
    port_routes["/pitch.zip"] = 200, second.read_bytes(), {}
    port_routes["/index.json"] = _json(index("B", remote=True) | {"sha256": "0" * 64})
    with pytest.raises(DictionaryError) as failure:
        service.update("demo")
    assert failure.value.kind == ErrorKind.INTEGRITY
    port_routes["/index.json"] = _json(index("C", remote=True))
    with pytest.raises(DictionaryError) as failure:
        service.update("demo")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH
    port_routes["/index.json"] = _json(index("B", remote=True))
    port_routes["/pitch.zip"] = 302, b"", {"Location": "https://127.0.0.1/private"}
    with pytest.raises(DictionaryError) as failure:
        service.update("demo")
    assert failure.value.kind == ErrorKind.UNSAFE_URL
    port_routes["/pitch.zip"] = 302, b"", {"Location": "second.zip"}
    port_routes["/second.zip"] = 200, second.read_bytes(), {}

    cancelled = Event()
    events: list[Progress] = []

    def cancel_download(event: Progress) -> None:
        events.append(event)
        if event.phase == "download" and event.completed > 0:
            cancelled.set()

    operation = Operation(cancel_download, cancelled.is_set)
    with pytest.raises(DictionaryError) as failure:
        service.update("demo", operation=operation)
    assert failure.value.kind == ErrorKind.CANCELLED
    assert any(event.unit == "bytes" for event in events)
    assert service.verify("demo") == original

    reopened = DictionaryService(tmp_path / "data")
    assert reopened.verify("demo") == original
    assert reopened.lookup("文句", "もんく").matches[0].pitch == {"position": 0}
    reopened.update("demo")
    assert reopened.verify("demo").archive.index.revision == "B"
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 1}

    def timeout(*_args: Any, **_kwargs: Any) -> Any:
        raise TimeoutError

    monkeypatch.setattr(network, "_PublicHTTPS", timeout)
    assert service.check_updates("demo")[0].error == {
        "kind": "network",
        "message": "Не удалось выполнить сетевой запрос.",
        "location": None,
    }
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 1}


def test_github_release_channel_distinguishes_publication_from_revision(
    tmp_path: Path,
    publication_server: dict[str, Response],
) -> None:
    service = DictionaryService(tmp_path / "data")
    source = service.catalog()[0]
    assert source.index_url is not None
    assert source.asset is not None
    endpoint = source.index_url.removeprefix("https://api.github.com")

    def publish(publication: str, revision: str, position: int, *, digest: bool = True) -> str:
        name = f"/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/download/{publication}"
        asset = f"{name}/{source.asset}"
        body = archive(
            tmp_path / "release.zip", index(revision, title=source.title), [pitch(position)]
        ).read_bytes()
        publication_server[endpoint] = _json(
            {
                "draft": False,
                "prerelease": False,
                "tag_name": publication,
                "assets": [
                    {
                        "name": source.asset,
                        "digest": "sha256:" + sha256(body).hexdigest() if digest else None,
                        "browser_download_url": "https://github.com" + asset,
                    }
                ],
            }
        )
        publication_server[asset] = 200, body, {}
        return asset

    asset = publish("2.0.0", "dictionary-A", 0)
    a = service.install(source.id).installation
    assert (a.publication, a.archive.index.revision) == ("2.0.0", "dictionary-A")
    assert service.check_updates(source.id)[0].status == "current"
    del publication_server[asset]
    current = service.update(source.id)
    assert current.result is not None
    assert current.result.status == "unchanged"
    assert current.result.installation == a
    publish("2.0.0", "dictionary-B", 1, digest=False)
    with pytest.raises(DictionaryError) as failure:
        service.update(source.id)
    assert failure.value.kind == ErrorKind.CONFLICT
    assert service.verify(source.id) == a
    publish("2.0.1", "dictionary-B", 1)
    check = service.check_updates(source.id)[0]
    assert check.status == "available"
    assert check.external_revision is None
    assert check.external_publication == "2.0.1"
    b = service.update(source.id).result
    assert b is not None
    assert b.installation.archive.index.revision == "dictionary-B"
    assert service.verify(source.id).publication == "2.0.1"


def test_pinned_kanjium_release_contract(
    tmp_path: Path, publication_server: dict[str, Response]
) -> None:
    service = DictionaryService(tmp_path / "data")
    source = service.catalog()[0]
    assert source.index_url is not None
    assert source.asset is not None
    endpoint = source.index_url.removeprefix("https://api.github.com")
    asset = (
        f"/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/download/1.0.0/{source.asset}"
    )
    bytes_ = archive(
        tmp_path / "kanjium.zip", index("pitch1", title=source.title), [pitch(0)]
    ).read_bytes()

    def publish(digest: str | None) -> None:
        publication_server[endpoint] = _json(
            {
                "draft": False,
                "prerelease": False,
                "tag_name": "1.0.0",
                "assets": [
                    {
                        "name": source.asset,
                        "digest": digest,
                        "browser_download_url": "https://github.com" + asset,
                    }
                ],
            }
        )
        publication_server[asset] = (200, bytes_, {})

    # GitHub не опубликовал digest: действует закреплённый SHA-256, поэтому байты,
    # не совпадающие с ним, не публикуются даже при верной ревизии и заголовке.
    publish(None)
    with pytest.raises(DictionaryError) as failure:
        service.install(source.id)
    assert failure.value.kind == ErrorKind.INTEGRITY
    # Противоречащий опубликованный digest отклоняется до скачивания ZIP.
    publish("sha256:" + "0" * 64)
    with pytest.raises(DictionaryError) as failure:
        service.install(source.id)
    assert failure.value.kind == ErrorKind.INTEGRITY
    # Отказ не публикует частичный результат: установленного набора нет.
    with pytest.raises(DictionaryError) as failure:
        service.verify(source.id)
    assert failure.value.kind == ErrorKind.STORAGE_MISSING


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hosts",
        "http://dictionary.example/a",
        "https://192.168.1.1/",
        "https://[::1]/",
        "https://[::ffff:127.0.0.1]/",
        "https://localhost/",
        "https://dictionary.example:0/",
        "https://dictionary.example:65536/",
        "https://127.1/",
        "https://999.1.1.1/",
        "https://user@dictionary.example/a",
        "https://dictionary.example\t/a",
    ],
)
def test_rejects_nonpublic_urls_before_connecting(url: str) -> None:
    with pytest.raises(DictionaryError) as failure:
        network.validate_url(url)
    assert failure.value.kind == ErrorKind.UNSAFE_URL


def test_dns_private_address_never_reaches_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(host: str, port: int, *_args: Any):
        assert host == "dictionary.example."
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("1.1.1.1", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("169.254.169.254", port)),
        ]

    def forbidden(*_args: Any, **_kwargs: Any):
        pytest.fail("Соединение с непроверенным DNS-ответом.")

    monkeypatch.setattr(network, "_resolve", resolve)
    monkeypatch.setattr(socket, "socket", forbidden)
    with pytest.raises(DictionaryError) as failure:
        network._connect_public("dictionary.example", 443, 1, Operation())
    assert failure.value.kind == ErrorKind.UNSAFE_URL


@pytest.fixture
def stalled_dns(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[Any]]:
    processes: list[subprocess.Popen[Any]] = []
    popen = subprocess.Popen

    def start(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        process = popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(
        network,
        "_DNS_QUERY",
        "import sys,time;sys.stderr.write('ready');sys.stderr.flush();time.sleep(30)",
    )
    monkeypatch.setattr(subprocess, "Popen", start)
    return processes


def wait_reaped(processes: list[subprocess.Popen[Any]]) -> None:
    # _stop подтверждает выход не дольше POLL; под нагрузкой процесс может
    # остаться в _PENDING после возврата fetch и удерживать слот до _reap().
    for process in processes:
        process.wait(timeout=5)
    network._reap()
    assert all(process.returncode is not None for process in processes)
    assert not network._PENDING.intersection(processes)


@pytest.mark.parametrize("cancel", [False, True])
def test_fetch_stops_waiting_for_stalled_dns(
    monkeypatch: pytest.MonkeyPatch, stalled_dns: list[subprocess.Popen[Any]], cancel: bool
) -> None:
    monkeypatch.setattr(network, "TIMEOUT", 2 if cancel else 0.2)
    for attempt in range(1, 6):
        before = len(stalled_dns)
        operation = Operation(
            cancelled=(lambda expected=attempt: len(stalled_dns) >= expected) if cancel else None
        )
        transport = network.PublicTransport()
        target = BytesIO()
        with pytest.raises(DictionaryError) as failure:
            transport.fetch("https://dictionary.example/", target, 10, operation)
        assert failure.value.kind == (ErrorKind.CANCELLED if cancel else ErrorKind.NETWORK)
        # При медленном старте Python-воркера продукт штатно переходит к системному
        # резолверу, поэтому за попытку может появиться больше одного процесса.
        started = stalled_dns[before:]
        assert started
        wait_reaped(started)


def test_fetch_aborts_transfer_when_interrupted(
    monkeypatch: pytest.MonkeyPatch, stalled_dns: list[subprocess.Popen[Any]]
) -> None:
    """Ctrl+C прерывает ожидание DNS и завершает передачу до выхода из fetch."""

    def interrupt() -> bool:
        if stalled_dns:
            raise KeyboardInterrupt
        return False

    def connect(*_args: Any) -> Any:
        pytest.fail("Соединение после прерывания.")

    monkeypatch.setattr(socket, "socket", connect)
    monkeypatch.setattr(network, "TIMEOUT", 1.5)
    target = BytesIO()
    started = monotonic()
    transport = network.PublicTransport()
    operation = Operation(cancelled=interrupt)
    with pytest.raises(KeyboardInterrupt):
        transport.fetch("https://dictionary.example/", target, 10, operation)
    assert monotonic() - started < 1
    assert len(stalled_dns) == 1
    wait_reaped(stalled_dns)
    assert not target.getvalue()


def test_dns_worker_returns_socket_addresses_without_python_on_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    host = "127.0.0.1"
    expected = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    assert network._resolve(host, 443, monotonic() + 5, Operation()) == expected


@pytest.mark.parametrize("cancel", [False, True])
def test_saturated_dns_waits_for_slot_or_cancellation(
    monkeypatch: pytest.MonkeyPatch, cancel: bool
) -> None:
    slots = BoundedSemaphore(1)
    waiting, cancelled = Event(), Event()
    acquire = slots.acquire

    def wait_for_slot(blocking: bool = True, timeout: float | None = None) -> bool:
        assert blocking
        assert timeout is not None
        waiting.set()
        return acquire(blocking, timeout)

    monkeypatch.setattr(slots, "acquire", wait_for_slot)
    monkeypatch.setattr(network, "_DNS_SLOTS", slots)
    host = "127.0.0.1"
    expected = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    with ThreadPoolExecutor() as executor:
        assert acquire()
        future = executor.submit(
            network._resolve, host, 443, monotonic() + 5, Operation(cancelled=cancelled.is_set)
        )
        try:
            assert waiting.wait(2)
            assert not future.done()
            if cancel:
                cancelled.set()
                with pytest.raises(DictionaryError) as failure:
                    future.result(timeout=2)
                assert failure.value.kind == ErrorKind.CANCELLED
        finally:
            slots.release()
        if not cancel:
            assert future.result(timeout=2) == expected


def test_cancelled_handshake_never_sends_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Клиент отправляет TLS ClientHello, затем ждёт ответа до отмены."""
    client, server = socket.socketpair()
    hello = Event()
    received = bytearray()
    monkeypatch.setattr(network, "_connect_public", lambda *_args: client)

    def await_client() -> None:
        while chunk := server.recv(4096):
            received.extend(chunk)
            hello.set()

    target = BytesIO()
    with client, server:
        client.settimeout(4)
        server.settimeout(4)
        watcher = Thread(target=await_client)
        watcher.start()
        started = monotonic()
        try:
            transport = network.PublicTransport()
            operation = Operation(cancelled=hello.is_set)
            with pytest.raises(DictionaryError) as failure:
                transport.fetch("https://dictionary.example/", target, 10, operation)
            assert monotonic() - started < 2
            assert client.fileno() == -1
            watcher.join(2)
            assert not watcher.is_alive()
            assert received.startswith(b"\x16\x03")
        finally:
            if watcher.is_alive():
                server.shutdown(socket.SHUT_RDWR)
                watcher.join(2)
    assert failure.value.kind == ErrorKind.CANCELLED
    assert not target.getvalue()
    assert b"GET " not in received


def test_cancelled_tcp_closes_pending_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    waiting = Event()
    closed = Event()

    class Socket:
        def setblocking(self, enabled: bool) -> None:
            assert not enabled

        def connect_ex(self, address: tuple[str, int]) -> int:
            assert address == ("1.1.1.1", 443)
            return errno.EINPROGRESS

        def close(self) -> None:
            closed.set()

    def select(*_args: Any) -> tuple[list[object], list[object], list[object]]:
        waiting.set()
        return [], [], []

    monkeypatch.setattr(
        network,
        "_resolve",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("1.1.1.1", 443))],
    )
    monkeypatch.setattr(socket, "socket", lambda *_args: Socket())
    monkeypatch.setattr(network, "select", select)
    target = BytesIO()
    transport = network.PublicTransport()
    operation = Operation(cancelled=waiting.is_set)
    with pytest.raises(DictionaryError) as failure:
        transport.fetch("https://dictionary.example/", target, 10, operation)
    assert failure.value.kind == ErrorKind.CANCELLED
    assert closed.is_set()
    assert not target.getvalue()


@pytest.mark.parametrize("stage", ["headers", "body", "redirect", "boundary"])
@pytest.mark.parametrize("cancel", [False, True])
def test_fetch_stops_during_http_exchange(
    monkeypatch: pytest.MonkeyPatch, stage: str, cancel: bool
) -> None:
    """Проверяется HTTP-обмен и ожидание сокета. Шифрование заменено прозрачным слоем."""
    peers = [socket.socketpair() for _ in range(2 if stage == "redirect" else 1)]
    ready = Event()
    requests: list[bytes] = []
    closed: list[bytes] = []
    calls = iter(client for client, _ in peers)
    monkeypatch.setattr(network, "_connect_public", lambda *_args: next(calls))
    monkeypatch.setattr(ssl.SSLSocket, "do_handshake", lambda self: None)
    monkeypatch.setattr(ssl.SSLSocket, "send", socket.socket.send)
    monkeypatch.setattr(network, "DEADLINE", 0.6)
    monkeypatch.setattr(network, "TIMEOUT", 4)
    clock = network.time
    arrived = Event()
    waiting_for_body = Event()

    class Clock:
        @staticmethod
        def monotonic() -> float:
            return clock.monotonic() + (0.6 if arrived.is_set() and not cancel else 0)

    def recv_into(sock: socket.socket, buffer: Any, size: int | None, flags: int) -> int:
        try:
            received = socket.socket.recv_into(sock, buffer, size or 0, flags)
        except BlockingIOError as error:
            if waiting_for_body.is_set():
                ready.set()
            raise ssl.SSLWantReadError from error
        if stage == "boundary" and received:
            arrived.set()
        return received

    monkeypatch.setattr(ssl.SSLSocket, "recv_into", recv_into)
    if stage == "boundary":
        monkeypatch.setattr(network, "time", Clock())

    def serve() -> None:
        for number, (_, peer) in enumerate(peers):
            with peer, peer.makefile("rb") as stream:
                request = stream.readline()
                if not request:
                    return
                requests.append(request)
                while stream.readline() not in {b"", b"\r\n"}:
                    pass
                if stage == "redirect" and number == 0:
                    # Первый переход расходует часть общего бюджета.
                    Event().wait(0.35)
                    peer.sendall(
                        b"HTTP/1.1 302 Found\r\nLocation: /next\r\nContent-Length: 0\r\n\r\n"
                    )
                elif stage == "body":
                    peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nx")
                elif stage == "boundary":
                    peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\nx")
                else:
                    ready.set()
                closed.append(stream.read(1))

    target = BytesIO()

    def track_body(event: Progress) -> None:
        if event.completed == 1:
            waiting_for_body.set()

    operation = Operation(
        progress=track_body if stage == "body" else None,
        cancelled=(arrived if stage == "boundary" else ready).is_set if cancel else None,
    )
    server = Thread(target=serve)
    server.start()
    start = monotonic()
    try:
        transport = network.PublicTransport()
        with pytest.raises(DictionaryError) as failure:
            transport.fetch(
                "https://dictionary.example/start",
                target,
                10,
                operation,
            )
        elapsed = monotonic() - start
        assert failure.value.kind == (ErrorKind.CANCELLED if cancel else ErrorKind.NETWORK)
        if not cancel and stage != "boundary":
            assert elapsed >= 0.55
        assert elapsed < 0.85
        server.join(1)
        assert not server.is_alive()
        assert requests == [b"GET /start HTTP/1.1\r\n"] + (
            [b"GET /next HTTP/1.1\r\n"] if stage == "redirect" else []
        )
        assert closed == [b""] * len(requests)
        assert target.getvalue() == (b"x" if stage == "body" else b"")
        if stage == "body":
            assert ready.is_set()
        if stage == "boundary":
            assert arrived.is_set()
    finally:
        for client, peer in peers:
            client.close()
            if server.is_alive() and peer.fileno() != -1:
                peer.shutdown(socket.SHUT_RDWR)
        server.join(1)


def test_stream_limit_without_content_length() -> None:
    sender, receiver = socket.socketpair()
    with sender, receiver, http.client.HTTPResponse(receiver) as response:
        sender.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + b"x" * 50)
        sender.shutdown(socket.SHUT_WR)
        response.begin()
        with pytest.raises(DictionaryError, match="фактический"):
            network._receive(response, BytesIO(), 20, monotonic(), Operation())


def test_non_ascii_revision_uses_string_order() -> None:
    assert _newer_revision("9", "２")
    assert not _newer_revision("２", "9")


def test_content_length_rejects_unicode_digits() -> None:
    sender, receiver = socket.socketpair()
    with sender, receiver, http.client.HTTPResponse(receiver) as response:
        response.headers = http.client.HTTPMessage()
        response.headers["Content-Length"] = "０"
        with pytest.raises(DictionaryError, match="Content-Length"):
            network._receive(response, BytesIO(), 1, monotonic(), Operation())
