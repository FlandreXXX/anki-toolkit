import http.client
import json
import socket
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Event, Thread, current_thread, main_thread
from typing import Any

import pytest

from anki_toolkit.dictionaries import (
    DictionaryError,
    DictionaryService,
    ErrorKind,
    Operation,
    network,
)
from anki_toolkit.dictionaries.model import Progress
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
            _host: str, _port: int, *, timeout: float, operation: Operation
        ) -> http.client.HTTPConnection:
            return http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=timeout)

        # Меняется только соединение теста. Маршруты, ограничения и редиректы обрабатывает сервис.
        monkeypatch.setattr(network, "_PublicHTTPS", loopback)
        try:
            yield routes
        finally:
            server.shutdown()
            thread.join(5)


def _json(document: dict[str, Any]) -> Response:
    return 200, json.dumps(document).encode(), {}


def test_grouped_update_check_isolates_a_broken_source(tmp_path: Path) -> None:
    """Отказ одного источника не прерывает групповую проверку остальных."""
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="broken")
    service.import_archive(archive(tmp_path / "b.zip", index("B"), [pitch(1)]), source_id="local")
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        db.execute("UPDATE sources SET manifest = ? WHERE id = 'broken'", ("{broken",))
    checks = service.check_updates()
    assert [(item.source_id, item.status) for item in checks] == [
        ("broken", "unknown"),
        ("local", "unsupported"),
    ]
    assert checks[0].error is not None and checks[0].error["kind"] == "metadata_mismatch"
    # Явно выбранный источник по-прежнему сообщает типизированную ошибку.
    with pytest.raises(DictionaryError) as failure:
        service.check_updates("broken")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH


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
    assert result.result is not None and result.result.installation.archive.index.revision == "B"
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
    publication_server["/index.json"] = _json(index("A"))
    stalled = service.update("network")
    assert stalled.check.status == "unknown" and stalled.result is None
    assert service.lookup("文句", "もんく").matches[0].revision == "B"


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

    with pytest.raises(DictionaryError) as failure:
        service.update("demo", operation=Operation(cancel_download, cancelled.is_set))
    assert failure.value.kind == ErrorKind.CANCELLED
    assert any(event.unit == "bytes" for event in events)
    assert service.verify("demo") == original

    def timeout(*_args: Any, **_kwargs: Any) -> Any:
        raise TimeoutError

    monkeypatch.setattr(network, "_PublicHTTPS", timeout)
    assert service.check_updates("demo")[0].error == {
        "kind": "network",
        "message": "Не удалось получить ответ по HTTPS.",
        "location": None,
    }
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 0}


def test_github_release_channel_distinguishes_publication_from_revision(
    tmp_path: Path,
    publication_server: dict[str, Response],
) -> None:
    service = DictionaryService(tmp_path / "data")
    source = service.catalog()[0]
    assert source.index_url is not None and source.asset is not None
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
    assert current.result is not None and current.result.status == "unchanged"
    assert current.result.installation == a
    publish("2.0.0", "dictionary-B", 1, digest=False)
    with pytest.raises(DictionaryError) as failure:
        service.update(source.id)
    assert failure.value.kind == ErrorKind.CONFLICT
    assert service.verify(source.id) == a
    publish("2.0.1", "dictionary-B", 1)
    check = service.check_updates(source.id)[0]
    assert check.status == "available" and check.external_revision is None
    assert check.external_publication == "2.0.1"
    b = service.update(source.id).result
    assert b is not None and b.installation.archive.index.revision == "dictionary-B"
    assert service.verify(source.id).publication == "2.0.1"


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/hosts",
        "http://dictionary.example/a",
        "https://192.168.1.1/",
        "https://[::1]/",
        "https://[::ffff:127.0.0.1]/",
        "https://localhost/",
        "https://user@dictionary.example/a",
        "https://dictionary.example\t/a",
    ],
)
def test_rejects_nonpublic_urls_before_connecting(url: str) -> None:
    with pytest.raises(DictionaryError) as failure:
        network.validate_url(url)
    assert failure.value.kind == ErrorKind.UNSAFE_URL


def test_dns_private_address_never_reaches_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(host: str, port: int, **_options: Any):
        assert host == "dictionary.example."
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("1.1.1.1", port)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("169.254.169.254", port)),
        ]

    def forbidden(*_args: Any, **_kwargs: Any):
        pytest.fail("Соединение с непроверенным DNS-ответом.")

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", forbidden)
    with pytest.raises(DictionaryError) as failure:
        network._connect_public("dictionary.example", 443, 1, Operation())
    assert failure.value.kind == ErrorKind.UNSAFE_URL


@pytest.mark.parametrize("cancel", [False, True])
def test_fetch_stops_waiting_for_stalled_dns(monkeypatch: pytest.MonkeyPatch, cancel: bool) -> None:
    started, release, completed = Event(), Event(), Event()

    def resolve(*_args: Any, **_kwargs: Any):
        started.set()
        try:
            release.wait(5)
        finally:
            completed.set()
        raise socket.gaierror()

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(network, "TIMEOUT", 2 if cancel else 0.2)
    operation = Operation(cancelled=started.is_set if cancel else None)
    try:
        with pytest.raises(DictionaryError) as failure:
            network.PublicTransport().fetch("https://dictionary.example/", BytesIO(), 10, operation)
        assert failure.value.kind == (ErrorKind.CANCELLED if cancel else ErrorKind.NETWORK)
        assert started.is_set() and not completed.is_set()
    finally:
        release.set()
        assert completed.wait(5)


def test_fetch_aborts_transfer_when_interrupted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ctrl+C приходит в главный поток: передача снимается до выхода из fetch."""
    aborted: list[int] = []
    original = network._abort
    blocked = Event()

    def track(live: list[socket.socket], finished: Event, thread: Thread) -> None:
        aborted.append(1)
        original(live, finished, thread)

    class _Interrupt:
        def check(self) -> None:
            if current_thread() is main_thread():
                raise KeyboardInterrupt

        def report(self, _event: Progress) -> None:
            pass

    # Рабочий поток остаётся занят: без правки он не может быть снят при Ctrl+C.
    monkeypatch.setattr(network.PublicTransport, "_transfer", lambda *_args: blocked.wait(10))
    monkeypatch.setattr(network, "_abort", track)
    try:
        with pytest.raises(KeyboardInterrupt):
            network.PublicTransport().fetch(
                "https://dictionary.example/",
                BytesIO(),
                10,
                _Interrupt(),  # type: ignore[arg-type]
            )
    finally:
        monkeypatch.setattr(network, "_abort", original)
        blocked.set()
    assert aborted


def test_cancelled_handshake_never_sends_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Отмена во время рукопожатия: сокет уже опубликован, но GET не отправляется."""
    cancelled, sent = Event(), []

    class _Socket:
        def settimeout(self, _timeout: float) -> None:
            pass

        def shutdown(self, _how: int) -> None:
            pass

        def close(self) -> None:
            pass

    class _Connection:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            self.sock = _Socket()

        def connect(self) -> None:
            cancelled.set()

        def request(self, *_args: Any, **_kwargs: Any) -> None:
            sent.append(1)

        def getresponse(self) -> Any:
            raise AssertionError("Запрос отправлен после отмены.")

        def close(self) -> None:
            pass

    monkeypatch.setattr(network, "_PublicHTTPS", _Connection)
    with pytest.raises(DictionaryError) as failure:
        network.PublicTransport().fetch(
            "https://dictionary.example/",
            BytesIO(),
            10,
            Operation(cancelled=cancelled.is_set),
        )
    assert failure.value.kind == ErrorKind.CANCELLED
    assert not sent


def test_stream_limit_without_content_length() -> None:
    from time import monotonic

    sender, receiver = socket.socketpair()
    with sender, receiver, http.client.HTTPResponse(receiver) as response:
        sender.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + b"x" * 50)
        sender.shutdown(socket.SHUT_WR)
        response.begin()
        with pytest.raises(DictionaryError, match="фактический"):
            network._receive(response, BytesIO(), 20, monotonic(), Operation())
