"""Регрессия: режим журналирования, synchronous и закреплённая публикация Kanjium."""

import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, INDEX_NAME, Storage

from .dictionary_fixtures import archive, index, pitch

KANJIUM_SHA256 = "f89db29fd2cdec90fe6965d4ef1d92bfb59e201fc7b2f7b39f49a6cda2e99871"
EXTRA = 3  # PRAGMA synchronous = EXTRA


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


def test_pinned_kanjium_rejects_conflicting_published_digest() -> None:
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
    conflict = document("sha256:" + "0" * 64)
    with pytest.raises(DictionaryError) as failure:
        _github_release(source, conflict)
    assert failure.value.kind == ErrorKind.INTEGRITY


def test_archive_hash_index_is_restored_for_existing_store(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        assert (
            db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'index' AND name = 'archive_hashes'"
            ).fetchone()
            is not None
        )
        db.execute("DROP INDEX archive_hashes")
        assert (
            db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'index' AND name = 'archive_hashes'"
            ).fetchone()
            is None
        )
    service.list()
    with closing(sqlite3.connect(root / ARCHIVES_NAME)) as db:
        row = db.execute(
            "SELECT sql FROM sqlite_schema WHERE type = 'index' AND name = 'archive_hashes'"
        ).fetchone()
        assert row is not None
        assert "archives(sha256)" in row[0]
        assert [info[2] for info in db.execute("PRAGMA index_info(archive_hashes)")] == ["sha256"]


@pytest.mark.parametrize("kind", ["pitch", "frequency"])
def test_snapshot_migrates_archive_hash_index_before_measuring_state(
    tmp_path: Path, kind: str
) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        db.execute("DROP INDEX archive_hashes")
    if kind == "pitch":
        with service.pitch_snapshot() as snapshot:
            assert snapshot.lookup("文句", "もんく").matches
    else:
        with service.frequency_snapshot() as view:
            assert set(view.generations()) == {"one"}
            assert view.generations() == service.frequency_generations()
            assert view.lookup_readings("文句").readings[0].reading == "もんく"
    with closing(sqlite3.connect(root / ARCHIVES_NAME)) as db:
        assert (
            db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'index' AND name = 'archive_hashes'"
            ).fetchone()
            is not None
        )


def test_snapshot_detects_changed_file_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    original = Storage.file_state
    states = 0

    def changing(self, name: str):
        nonlocal states
        state = original(self, name)
        if name == ARCHIVES_NAME:
            states += 1
            if states == 2 and state is not None:
                return (*state[:-1], state[-1] + 1)
        return state

    monkeypatch.setattr(Storage, "file_state", changing)
    with pytest.raises(DictionaryError) as failure, service.pitch_snapshot():
        pass
    assert failure.value.kind == ErrorKind.CONFLICT


def test_read_only_store_without_hash_index_is_readable(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        db.execute("DROP INDEX archive_hashes")
    archives = root / ARCHIVES_NAME
    original = stat.S_IMODE(archives.stat().st_mode)
    archives.chmod(stat.S_IREAD)
    try:
        assert [item.source.id for item in service.list()] == ["one"]
        assert service.lookup("文句", "もんく").matches
    finally:
        archives.chmod(original)
