"""Регрессия: режим журналирования, synchronous и закреплённая публикация Kanjium."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, network
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, INDEX_NAME

from .dictionary_fixtures import archive, index, pitch

KANJIUM_SHA256 = "f89db29fd2cdec90fe6965d4ef1d92bfb59e201fc7b2f7b39f49a6cda2e99871"
EXTRA = 3  # PRAGMA synchronous = EXTRA


def _settings(path: Path) -> tuple[str, int]:
    """Direct read of both PRAGMA values on an open connection of one file."""
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        journal = db.execute("PRAGMA journal_mode").fetchone()[0]
        sync = db.execute("PRAGMA synchronous").fetchone()[0]
        return journal, sync


def _active(root: Path) -> str:
    with closing(sqlite3.connect(root / ARCHIVES_NAME)) as db:
        return db.execute("SELECT index_file FROM settings").fetchone()[0]


def test_both_databases_use_rollback_journal_and_extra_synchronous(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    for source, position in (("one", 0), ("two", 2)):
        service.import_archive(
            archive(tmp_path / f"{source}.zip", index("A"), [pitch(position)]), source_id=source
        )
    # Значения читаются на соединении сервиса, то есть после его собственной настройки.
    with service._storage.connect() as db:  # pyright: ignore[reportPrivateUsage]
        assert db.execute("PRAGMA main.journal_mode").fetchone()[0] == "delete"
        assert db.execute("PRAGMA main.synchronous").fetchone()[0] == EXTRA
        assert db.execute("PRAGMA main.foreign_keys").fetchone()[0] == 1
        # Индекс присоединяется тем же кодом, которым пользуются операции сервиса.
        assert service._storage.attach(db) == _active(root)  # pyright: ignore[reportPrivateUsage]
        assert db.execute("PRAGMA indexed.journal_mode").fetchone()[0] == "delete"
        assert db.execute("PRAGMA indexed.synchronous").fetchone()[0] == EXTRA
        assert db.execute("PRAGMA indexed.foreign_keys").fetchone()[0] == 1
    # Ссылка на индекс остаётся прежней: настройка не переключает файлы.
    assert _active(root) == INDEX_NAME


def test_main_database_in_wal_is_rejected_on_open(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        assert db.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
    # Несовместимый режим не преобразуется молча: отказ на границе открытия.
    with pytest.raises(DictionaryError) as failure:
        service.list()
    assert failure.value.kind == ErrorKind.SCHEMA_UNSUPPORTED


def test_index_database_in_wal_is_reported_not_converted(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    with closing(sqlite3.connect(root / _active(root), autocommit=True)) as db:
        assert db.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
    # Несовместимый режим не преобразуется молча: диагностируется при присоединении.
    (installed,) = service.list()
    assert (installed.state, installed.issue) == ("index_unavailable", ErrorKind.SCHEMA_UNSUPPORTED)
    with pytest.raises(DictionaryError) as failure:
        service.lookup("文句", "もんく")
    assert failure.value.kind == ErrorKind.SCHEMA_UNSUPPORTED
    # Режим остался прежним: сервис его не переписал.
    with closing(sqlite3.connect(root / _active(root))) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


@pytest.fixture
def release_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    from .test_dictionary_updates import Response, _json, publication_server  # noqa: F401

    # Переиспользуется тот же контролируемый стенд публикаций.
    yield from publication_server.__wrapped__()  # type: ignore[attr-defined]


def test_pinned_kanjium_release_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Закреплённый релиз 1.0.0: ревизия pitch1 и проверенный SHA-256 против опубликованного."""
    import http.client
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    routes: dict[str, tuple[int, bytes, dict[str, str]]] = {}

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
            _host: str, _port: int, *, timeout: float, operation: object
        ) -> http.client.HTTPConnection:
            return http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=timeout)

        monkeypatch.setattr(network, "_PublicHTTPS", loopback)
        try:
            service = DictionaryService(tmp_path / "data")
            source = service.catalog()[0]
            assert source.index_url is not None and source.asset is not None
            endpoint = source.index_url.removeprefix("https://api.github.com")
            asset = (
                "/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/download/1.0.0/"
                f"{source.asset}"
            )
            bytes_ = archive(
                tmp_path / "kanjium.zip", index("pitch1", title=source.title), [pitch(0)]
            ).read_bytes()

            def publish(digest: str | None) -> None:
                routes[endpoint] = (
                    200,
                    json.dumps(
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
                    ).encode(),
                    {},
                )
                routes[asset] = (200, bytes_, {})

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
        finally:
            server.shutdown()
            thread.join(5)


def test_pinned_kanjium_rejects_conflicting_published_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Совпадающий опубликованный digest принимается, противоречащий — отклоняется."""
    from anki_toolkit.dictionaries.service import _github_release

    source = DictionaryService.catalog()[0]
    endpoint = "/toasted-nutbread/yomichan-pitch-accent-dictionary/releases/download/1.0.0/"
    asset = source.asset
    assert asset is not None

    def document(digest: str | None) -> dict[str, Any]:
        return {
            "draft": False,
            "prerelease": False,
            "tag_name": "1.0.0",
            "assets": [
                {
                    "name": asset,
                    "digest": digest,
                    "browser_download_url": "https://github.com" + endpoint + asset,
                }
            ],
        }

    agreed = _github_release(source, document("sha256:" + KANJIUM_SHA256))
    assert (agreed.revision, agreed.digest) == ("pitch1", KANJIUM_SHA256)
    with pytest.raises(DictionaryError) as failure:
        _github_release(source, document("sha256:" + "0" * 64))
    assert failure.value.kind == ErrorKind.INTEGRITY
