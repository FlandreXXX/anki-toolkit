import json
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Event

import pytest

from anki_toolkit.dictionaries import (
    DictionaryError,
    DictionaryService,
    ErrorKind,
    Operation,
    storage,
)
from anki_toolkit.dictionaries.model import Progress
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, BUSY_TIMEOUT, INDEX_NAME, LOOKUP_SQL

from .dictionary_fixtures import archive, index, jmdict_file, pitch


def _edit(path: Path, sql: str, *parameters: object) -> None:
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.execute(sql, parameters)


def _active_index(root: Path) -> str:
    """Имя активного файла индекса: ссылка в основной базе, а не предположение."""
    with closing(sqlite3.connect(root / ARCHIVES_NAME)) as db:
        return db.execute("SELECT index_file FROM settings").fetchone()[0]


def _index_rows(root: Path, sql: str) -> list[tuple[object, ...]]:
    """Прямой запрос по активному индексу: имя берётся из ссылки хранилища."""
    with closing(sqlite3.connect(root / ARCHIVES_NAME)) as db:
        db.execute("ATTACH DATABASE ? AS indexed", (str(root / _active_index(root)),))
        return list(db.execute(sql))


def _index_version(root: Path) -> int:
    with closing(sqlite3.connect(root / _active_index(root))) as db:
        return db.execute("PRAGMA user_version").fetchone()[0]


def test_search_priority_and_addressed_removal(tmp_path: Path) -> None:
    data = tmp_path / "данные и словари"
    service = DictionaryService(data)
    with pytest.raises(DictionaryError) as failure:
        service.lookup("文句", "もんく")
    assert failure.value.kind == ErrorKind.STORAGE_MISSING
    assert not data.exists()
    unconfigured = DictionaryService(None)
    with pytest.raises(DictionaryError) as failure:
        unconfigured.lookup("文句", "もんく")
    assert failure.value.kind == ErrorKind.NOT_CONFIGURED
    with pytest.raises(DictionaryError) as failure:
        service.lookup("文句", "   ")
    assert failure.value.kind == ErrorKind.INVALID_INPUT
    first = archive(
        tmp_path / "first.zip",
        index("A"),
        [
            pitch(0),
            pitch("LHLH", tags=["n"], nasal=0, devoice=[1]),
            pitch(1, reading="ぶんく"),
            pitch(2, term="ｶﾞｰ", reading="か\u3099ー"),
            pitch(3, term="ガア", reading="があ"),
        ],
        **{"term_meta_bank_2.json": [pitch(1)], "term_meta_bank_10.json": [pitch(2)]},
    )
    second = archive(tmp_path / "second.zip", index("A"), [pitch(3)])
    result = service.import_archive(first, source_id="alpha")
    assert service.import_archive(first, source_id="alpha").status == "unchanged"
    assert service.import_archive(second, source_id="beta").installation.source.title == (
        result.installation.source.title
    )
    assert service.priority() == ("alpha", "beta")
    assert [row.pitch["position"] for row in service.lookup("文句", "モンク").matches] == [
        0,
        "LHLH",
        1,
        2,
        3,
    ]
    assert service.lookup("文句", "ﾓﾝｸ").matches[1].pitch == {
        "position": "LHLH",
        "tags": ["n"],
        "nasal": 0,
        "devoice": [1],
    }
    assert service.lookup("カ\u3099ー", "ガー").matches[0].term == "ｶﾞｰ"
    assert service.lookup("ガー", "があ").status == "reading_mismatch"
    assert service.lookup("がー", "がー").status == "not_found"
    assert service.lookup("文句", "ぶんく").matches[0].pitch == {"position": 1}
    assert service.lookup("文句", "ぶん").status == "reading_mismatch"
    assert service.priority(("beta", "alpha")) == ("beta", "alpha")
    assert service.lookup("文句", "もんく").matches[0].source_id == "beta"
    with pytest.raises(DictionaryError, match="ровно один"):
        service.priority(("alpha", "alpha"))
    assert service.priority() == ("beta", "alpha")

    with closing(sqlite3.connect(data / ARCHIVES_NAME)) as db:
        db.execute("ATTACH DATABASE ? AS indexed", (str(data / INDEX_NAME),))
        # Проверяются столбцы самого индекса: план запроса называет только его имя,
        # поэтому индекс из одного term_key прошёл бы проверку по плану.
        assert [row[2] for row in db.execute("PRAGMA indexed.index_info(lookup_pair)")] == [
            "term_key",
            "reading_key",
        ]
        sql = LOOKUP_SQL.format(term_clause="e.term_key = ?")
        plan = list(db.execute("EXPLAIN QUERY PLAN " + sql, ("文句", "もんく", "user", "user")))
        assert any(
            all(item in row[3] for item in ("lookup_pair", "term_key=?", "reading_key=?"))
            for row in plan
        ), plan
        blob = db.execute(
            "SELECT data FROM archives JOIN sources ON sources.key = archives.source "
            "WHERE id = 'alpha'"
        ).fetchone()[0]
        assert blob == first.read_bytes()
    assert service.remove("alpha").source.id == "alpha"
    assert (
        DictionaryService(data).verify("beta").archive.sha256
        == sha256(second.read_bytes()).hexdigest()
    )
    assert service.remove("beta").source.id == "beta"
    assert service.lookup("文句", "もんく").status == "no_dictionary"
    with closing(sqlite3.connect(data / ARCHIVES_NAME)) as db:
        assert db.execute("SELECT COUNT(*) FROM archives").fetchone()[0] == 0


def test_archive_and_index_issues_and_targeted_rebuild(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    one = archive(tmp_path / "one.zip", index("A"), [pitch(1)])
    two = archive(tmp_path / "two.zip", index("B"), [pitch(2)])
    service.import_archive(one, source_id="one")
    service.import_archive(two, source_id="two")
    index_db, archive_db = root / INDEX_NAME, root / ARCHIVES_NAME
    # Повреждаемая запись адресуется предметно: источником и его порядком, а не суррогатным ключом.
    _edit(
        index_db,
        "UPDATE variants SET pitch = ? WHERE entry IN "
        "(SELECT id FROM entries WHERE source = ? AND ordinal = 0)",
        '{"position":4}',
        "one",
    )
    with pytest.raises(DictionaryError) as failure:
        service.verify("one")
    assert failure.value.kind == ErrorKind.INDEX_MISMATCH
    assert service.rebuild("one").status == "rebuilt"
    assert [row.pitch["position"] for row in service.lookup("文句", "もんく").matches] == [1, 2]
    with closing(sqlite3.connect(archive_db, autocommit=True)) as db:
        second = db.execute("SELECT key FROM sources WHERE id = 'two'").fetchone()[0]
        db.execute("DELETE FROM archives WHERE source = ?", (second,))
    assert service.list()[1].issue == ErrorKind.ARCHIVE_MISSING
    with pytest.raises(DictionaryError) as failure:
        service.rebuild("two")
    assert failure.value.kind == ErrorKind.ARCHIVE_MISSING
    assert service.lookup("文句", "もんく").matches[1].pitch == {"position": 2}
    assert service.verify("one").state == "installed"
    _edit(archive_db, "UPDATE archives SET data = ?", b"invalid")
    with pytest.raises(DictionaryError) as failure:
        service.import_archive(one, source_id="one")
    assert failure.value.kind == ErrorKind.ARCHIVE_CORRUPT
    with pytest.raises(DictionaryError) as failure:
        service.verify("one")
    assert failure.value.kind == ErrorKind.ARCHIVE_CORRUPT
    _edit(archive_db, "UPDATE archives SET data = ?", one.read_bytes())
    with closing(sqlite3.connect(archive_db, autocommit=True)) as db:
        manifest = json.loads(
            db.execute("SELECT manifest FROM sources WHERE id = 'one'").fetchone()[0]
        )
        manifest["archive"]["index"]["title"] = "Подмена"
        db.execute("UPDATE sources SET manifest = ? WHERE id = 'one'", (json.dumps(manifest),))
    with pytest.raises(DictionaryError) as failure:
        service.verify("one")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH


@pytest.mark.parametrize("damage", ["missing", "corrupt", "empty_schema"])
def test_removes_source_when_index_is_unavailable(tmp_path: Path, damage: str) -> None:
    service = DictionaryService(tmp_path)
    for source in ("one", "two"):
        path = archive(tmp_path / f"{source}.zip", index("A"), [pitch()])
        service.import_archive(path, source_id=source)
    active = tmp_path / INDEX_NAME
    if damage == "missing":
        active.unlink()
    else:
        active.write_bytes(b"damaged" if damage == "corrupt" else b"")
    assert service.remove("one").source.id == "one"
    with closing(sqlite3.connect(tmp_path / ARCHIVES_NAME)) as db:
        assert db.execute("SELECT COUNT(*) FROM archives").fetchone()[0] == 1
    assert service.priority() == ("two",)
    assert service.rebuild("two").status == "rebuilt"
    assert [row.source_id for row in service.lookup("文句", "もんく").matches] == ["two"]


def test_legacy_catalog_keeps_compatible_index_version(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="demo")
    assert _index_version(root) == 3
    service.import_archive(jmdict_file(tmp_path / "j.xml"))
    service.save_user_entry("雨", "あめ", (1,))
    assert _index_version(root) == 3
    assert _index_rows(
        root,
        "SELECT COUNT(*) FROM indexed.sqlite_schema "
        "WHERE type = 'table' AND name IN ('frequencies', 'frequency_keys')",
    ) == [(2,)]
    assert _index_rows(root, "SELECT COUNT(*) FROM indexed.frequencies") == [(0,)]
    for source_id in ("demo", "jmdict", "user"):
        assert service.verify(source_id).state == "installed"
    assert service.lookup("文句", "もんく").status == "match"
    assert service.lookup_readings("雨").status == "found"
    assert service.rebuild("demo").status == "rebuilt"
    assert _index_version(root) == 3
    assert service.verify("jmdict").state == "installed"


def test_old_v3_without_frequency_tables_upgrades_only_for_frequency_source(
    tmp_path: Path,
) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="demo")
    with closing(sqlite3.connect(root / _active_index(root), autocommit=True)) as db:
        db.executescript(
            "DROP TABLE frequency_keys; DROP TABLE frequencies; PRAGMA user_version = 3;"
        )
    assert _index_version(root) == 3
    service.save_user_entry("雨", "あめ", (1,))
    assert _index_version(root) == 3
    assert _index_rows(
        root,
        "SELECT COUNT(*) FROM indexed.sqlite_schema "
        "WHERE type = 'table' AND name IN ('frequencies', 'frequency_keys')",
    ) == [(0,)]
    assert service.verify("demo").state == "installed"
    assert service.verify("user").state == "installed"
    assert service.rebuild("user").status == "rebuilt"
    assert _index_version(root) == 3

    sentences = tmp_path / "jpn.tsv"
    sentences.write_text("1\tjpn\t雪が降る。\n", encoding="utf-8")
    installed = service.import_archive(sentences, source_id="tatoeba-jpn").installation
    assert _index_version(root) == 4
    assert _index_rows(
        root,
        "SELECT COUNT(*) FROM indexed.sqlite_schema "
        "WHERE type = 'table' AND name IN ('frequencies', 'frequency_keys')",
    ) == [(2,)]
    assert service.verify("tatoeba-jpn").state == "installed"
    result = next(
        item
        for item in service.lookup_frequency("雪が降る", unit="expression")
        if item.corpus.source.id == "tatoeba-jpn"
    )
    assert (result.status, len(result.entries)) == ("match", 1)
    assert DictionaryService(root).verify("tatoeba-jpn").archive == installed.archive
    assert service.rebuild("tatoeba-jpn").status == "rebuilt"
    assert _index_version(root) == 4

    service.remove("tatoeba-jpn")
    assert _index_version(root) == 3
    assert service.verify("demo").state == "installed"
    assert service.verify("user").state == "installed"
    assert service.lookup("文句", "もんく").status == "match"
    assert service.rebuild("demo").status == "rebuilt"
    assert _index_version(root) == 3


def test_cancelled_frequency_import_keeps_compatible_index_version(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="demo")
    sentences = tmp_path / "jpn.tsv"
    sentences.write_text("1\tjpn\t雪が降る。\n", encoding="utf-8")
    cancelled = False

    def progress(event: Progress) -> None:
        nonlocal cancelled
        if event.phase == "import":
            cancelled = True

    with pytest.raises(DictionaryError) as error:
        service.import_archive(
            sentences,
            source_id="tatoeba-jpn",
            operation=Operation(progress=progress, cancelled=lambda: cancelled),
        )
    assert error.value.kind == ErrorKind.CANCELLED
    assert _index_version(root) == 3
    assert [item.source.id for item in service.list()] == ["demo"]
    assert service.lookup("文句", "もんく").status == "match"
    assert service.verify("demo").state == "installed"


def test_recovers_physically_corrupt_index_from_verified_archives(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    for source, position in (("one", 0), ("two", 2)):
        path = archive(tmp_path / f"{source}.zip", index("A"), [pitch(position)])
        service.import_archive(path, source_id=source)
    damaged = root / INDEX_NAME
    damaged.write_bytes(b"damaged index")
    assert service.list()[0].issue == ErrorKind.STORAGE_CORRUPT
    with pytest.raises(DictionaryError) as failure:
        service.lookup("文句", "もんく")
    assert failure.value.kind == ErrorKind.STORAGE_CORRUPT
    assert service.rebuild("one").status == "rebuilt"
    assert damaged.read_bytes() == b"damaged index"
    reopened = DictionaryService(root)
    assert [match.pitch["position"] for match in reopened.lookup("文句", "もんく").matches] == [
        0,
        2,
    ]
    assert reopened.verify("two").source.id == "two"
    with closing(sqlite3.connect(root / ARCHIVES_NAME)) as db:
        active = db.execute("SELECT index_file FROM settings").fetchone()[0]
    _edit(root / active, "PRAGMA user_version = 999")
    with pytest.raises(DictionaryError) as failure:
        service.rebuild("one")
    assert failure.value.kind == ErrorKind.SCHEMA_UNSUPPORTED
    assert sorted(p.name for p in root.iterdir()) == sorted((ARCHIVES_NAME, INDEX_NAME, active))


def test_repeated_interrupted_rebuild_reuses_candidate(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch()]), source_id="demo")
    damaged = root / INDEX_NAME
    damaged.write_bytes(b"damaged index")
    rebuild = """
import os
import sys
from pathlib import Path
from anki_toolkit.dictionaries import DictionaryService, Operation

def interrupt(progress):
    if progress.phase == "rebuild":
        os._exit(42)

DictionaryService(Path(sys.argv[1])).rebuild("demo", operation=Operation(progress=interrupt))
"""
    for _ in range(2):
        run = subprocess.run([sys.executable, "-c", rebuild, str(root)], timeout=15, check=False)
        assert run.returncode == 42
        assert len(list(root.glob("index-*.sqlite3"))) == 1
        assert service.list()[0].issue == ErrorKind.STORAGE_CORRUPT

    assert service.rebuild("demo").status == "rebuilt"
    assert service.verify("demo").source.id == "demo"
    assert len(list(root.glob("index-*.sqlite3"))) == 1
    assert damaged.read_bytes() == b"damaged index"


def test_lookup_decodes_each_source_manifest_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Манифест разбирается один раз на источник, а не на каждую строку варианта."""
    service = DictionaryService(tmp_path / "data")
    service.import_archive(
        archive(
            tmp_path / "a.zip",
            index("A"),
            [pitch(0), pitch(1), pitch(2)],
        ),
        source_id="demo",
    )
    decoded: list[str] = []
    original = storage.json.loads

    def counting(value: str, *args: object, **kwargs: object):
        document = original(value, *args, **kwargs)
        if isinstance(document, dict) and "archive" in document:
            decoded.append(value)
        return document

    with monkeypatch.context() as patch:
        patch.setattr(storage.json, "loads", counting)
        matches = service.lookup("文句", "もんく").matches
    assert len(matches) == 3
    assert len(decoded) == 1
    # Порядок записей сохраняется.
    assert [row.record_order for row in matches] == [0, 1, 2]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("revision", 123),
        ("revision", ""),
        ("pitch", {}),
        ("pitch", {"position": True}),
        ("pitch", {"position": "HL\n"}),
        ("pitch", {"position": 0, "nasal": [False]}),
        ("pitch", {"position": 0, "tags": [123]}),
    ],
)
def test_lookup_rejects_malformed_stored_values(tmp_path: Path, field: str, value: object) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch()]))
    if field == "revision":
        _edit(
            root / ARCHIVES_NAME,
            "UPDATE sources SET manifest = json_set(manifest, '$.archive.index.revision', json(?))",
            json.dumps(value),
        )
    else:
        _edit(root / INDEX_NAME, "UPDATE variants SET pitch = ?", json.dumps(value))

    with pytest.raises(DictionaryError) as failure:
        service.lookup("文句", "もんく")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH


def test_conflicting_writers_and_parallel_reader(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    a = archive(tmp_path / "a.zip", index("A"), [pitch(0)])
    b = archive(tmp_path / "b.zip", index("B"), [pitch(1)])
    c = archive(tmp_path / "c.zip", index("C"), [pitch(2)])
    service.import_archive(a, source_id="demo")
    writing = Event()
    release = Event()

    def pause(progress: Progress) -> None:
        if progress.phase == "import":
            writing.set()
            assert release.wait(10)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            service.import_archive,
            b,
            source_id="demo",
            replace_existing=True,
            operation=Operation(progress=pause),
        )
        try:
            assert writing.wait(10)
            assert service.lookup("文句", "もんく").matches[0].revision == "A"
            started = time.monotonic()
            with pytest.raises(DictionaryError) as failure:
                service.import_archive(c, source_id="demo", replace_existing=True)
            assert failure.value.kind == ErrorKind.BUSY
            assert time.monotonic() - started < BUSY_TIMEOUT + 3
        finally:
            release.set()
        assert future.result(timeout=10).installation.archive.index.revision == "B"
    assert service.lookup("文句", "もんく").matches[0].revision == "B"
    assert not list((tmp_path / "data").glob("*journal*"))


def test_invalid_or_cancelled_replacement_preserves_every_source(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    a = archive(tmp_path / "a.zip", index("A"), [pitch(0)])
    b = archive(tmp_path / "b.zip", index("B"), [pitch(2)])
    bad = archive(
        tmp_path / "bad.zip",
        index("B"),
        [pitch(3)],
        **{"term_meta_bank_2.json": [pitch(True)]},
    )
    other = archive(tmp_path / "other.zip", index("C"), [pitch(1)])
    original = service.import_archive(a, source_id="demo").installation
    second = service.import_archive(other, source_id="second").installation
    with pytest.raises(DictionaryError) as failure:
        service.import_archive(b, source_id="demo")
    assert failure.value.kind == ErrorKind.CONFLICT
    with pytest.raises(DictionaryError) as failure:
        service.import_archive(bad, source_id="demo", replace_existing=True)
    assert failure.value.kind == ErrorKind.INVALID_ARCHIVE

    cancelled = Event()

    def stop_after_index(progress: Progress) -> None:
        if progress.phase == "import":
            cancelled.set()

    with pytest.raises(DictionaryError) as failure:
        service.import_archive(
            b,
            source_id="demo",
            replace_existing=True,
            operation=Operation(stop_after_index, cancelled.is_set),
        )
    assert failure.value.kind == ErrorKind.CANCELLED
    reopened = DictionaryService(root)
    assert reopened.verify("demo") == original
    assert reopened.verify("second") == second
    assert [item.pitch["position"] for item in reopened.lookup("文句", "もんく").matches] == [0, 1]


def test_stale_writer_cannot_replace_newer_snapshot(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    one = archive(tmp_path / "a.zip", index("A"), [pitch(0)])
    two = archive(tmp_path / "b.zip", index("B"), [pitch(1)])
    three = archive(tmp_path / "c.zip", index("C"), [pitch(2)])
    service.import_archive(one, source_id="demo")
    replaced = False

    def interrupt_staging(progress: Progress) -> None:
        nonlocal replaced
        if progress.unit == "bytes" and not replaced:
            service.import_archive(three, source_id="demo", replace_existing=True)
            replaced = True

    with pytest.raises(DictionaryError) as failure:
        service.import_archive(
            two,
            source_id="demo",
            replace_existing=True,
            operation=Operation(interrupt_staging),
        )
    assert failure.value.kind == ErrorKind.CONFLICT
    assert service.verify("demo").archive.index.revision == "C"


def test_automatic_id_also_rejects_a_stale_snapshot(tmp_path: Path) -> None:
    """ID обновляемого Yomitan определяется после разбора ZIP, но снимок снимается раньше."""
    service = DictionaryService(tmp_path / "data")
    a = archive(tmp_path / "a.zip", index("A", remote=True), [pitch(0)])
    b = archive(tmp_path / "b.zip", index("B", remote=True), [pitch(1)])
    c = archive(tmp_path / "c.zip", index("C", remote=True), [pitch(2)])
    installed = service.import_archive(a).installation
    assert installed.source.id.startswith("yomitan-")
    published = False

    def interrupt_staging(progress: Progress) -> None:
        nonlocal published
        if progress.unit == "bytes" and not published:
            service.import_archive(c, replace_existing=True)
            published = True

    with pytest.raises(DictionaryError) as failure:
        service.import_archive(b, replace_existing=True, operation=Operation(interrupt_staging))
    assert failure.value.kind == ErrorKind.CONFLICT
    assert service.verify(installed.source.id).archive.index.revision == "C"


@pytest.mark.parametrize("damage", ["corrupt_file", "missing", "empty"])
def test_installs_into_empty_storage_with_unusable_index(tmp_path: Path, damage: str) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    active = root / INDEX_NAME
    if damage == "corrupt_file":
        active.write_bytes(b"physically damaged index")
    elif damage == "missing":
        active.unlink()
    else:
        active.write_bytes(b"")
    service.remove("one")
    assert service.priority() == ()
    replacement = archive(tmp_path / "b.zip", index("B"), [pitch(1)])
    installed = DictionaryService(root).import_archive(replacement, source_id="two").installation
    assert installed.source.id == "two"
    reopened = DictionaryService(root)
    assert [match.pitch["position"] for match in reopened.lookup("文句", "もんく").matches] == [1]
    assert reopened.verify("two").state == "installed"


@pytest.mark.parametrize("concurrent", ["index", "source"])
def test_empty_store_recovery_does_not_overwrite_a_concurrent_switch(
    tmp_path: Path, concurrent: str
) -> None:
    """Восстановление пустого хранилища сверяет ссылку на индекс и состав источников."""
    rival_index = f"index-{'ab' * 16}.sqlite3"
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    service.remove("one")
    # Повреждённый индекс пустого хранилища восстанавливается только при неизменном состоянии.
    (root / INDEX_NAME).write_bytes(b"physically damaged index")
    with service._storage.connect() as db:  # pyright: ignore[reportPrivateUsage]
        corrupt = storage.index_name(db)
        with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as rival:
            if concurrent == "index":
                rival.execute("UPDATE settings SET index_file = ?", (rival_index,))
            else:
                rival.execute(
                    "INSERT INTO sources(id, token, priority, manifest) VALUES (?, ?, 0, ?)",
                    ("rival", "token", "{}"),
                )
        with (
            pytest.raises(DictionaryError) as failure,
            service._replace_index(db, corrupt),  # pyright: ignore[reportPrivateUsage]
        ):
            pytest.fail("Устаревшее восстановление получило право записи.")
        assert failure.value.kind == ErrorKind.CONFLICT
        # Ссылка на индекс не переписана восстановлением.
        assert storage.index_name(db) == (rival_index if concurrent == "index" else corrupt)
        assert [tuple(row) for row in db.execute("SELECT id FROM sources")] == (
            [] if concurrent == "index" else [("rival",)]
        )
    assert not (root / rival_index).exists()


def test_explicit_replacement_restores_a_damaged_saved_copy(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    original = archive(tmp_path / "a.zip", index("A"), [pitch(0)])
    neighbour = archive(tmp_path / "b.zip", index("B"), [pitch(2)])
    service.import_archive(original, source_id="demo")
    service.import_archive(neighbour, source_id="second")
    service.priority(("second", "demo"))
    _edit(
        root / ARCHIVES_NAME,
        "UPDATE archives SET data = ? WHERE source = (SELECT key FROM sources WHERE id = 'demo')",
        b"broken payload",
    )
    # Обычный повторный импорт не выдаёт испорченную копию за unchanged.
    with pytest.raises(DictionaryError) as failure:
        service.import_archive(original, source_id="demo")
    assert failure.value.kind == ErrorKind.ARCHIVE_CORRUPT
    restored = service.import_archive(original, source_id="demo", replace_existing=True)
    assert restored.status == "installed"
    assert restored.installation.source.id == "demo"
    assert service.priority() == ("second", "demo")
    assert service.verify("demo").archive.sha256 == sha256(original.read_bytes()).hexdigest()
    assert [match.source_id for match in service.lookup("文句", "もんく").matches] == [
        "second",
        "demo",
    ]
    # Исправная идентичная установка остаётся unchanged.
    assert service.import_archive(original, source_id="demo").status == "unchanged"


def test_removal_cleans_residual_index_entries_after_unavailable_index(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    for source, position in (("one", 0), ("two", 2)):
        service.import_archive(
            archive(tmp_path / f"{source}.zip", index("A"), [pitch(position)]), source_id=source
        )
    active = root / INDEX_NAME
    stashed = tmp_path / "stashed-index.sqlite3"
    active.replace(stashed)
    try:
        service.remove("one")
    finally:
        stashed.replace(active)
    # Устаревший маркер не признаётся согласованным состоянием.
    assert service.list()[0].state == "index_missing"
    with pytest.raises(DictionaryError) as failure:
        service.lookup("文句", "もんく")
    assert failure.value.kind == ErrorKind.INDEX_MISMATCH
    assert service.rebuild("two").status == "rebuilt"
    assert [row[0] for row in _index_rows(root, "SELECT id FROM indexed.sources")] == ["two"]
    assert _index_rows(root, "SELECT COUNT(*) FROM indexed.entries")[0][0] == 1
    assert [match.source_id for match in service.lookup("文句", "もんく").matches] == ["two"]
    assert service.verify("two").state == "installed"


@pytest.mark.parametrize("corrupt", [False, True])
def test_import_purges_restored_index_after_last_source_removed(
    tmp_path: Path, corrupt: bool
) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="one")
    active = root / INDEX_NAME
    stashed = active.replace(tmp_path / "saved-index.sqlite3")
    service.remove("one")
    stashed.replace(active)
    if corrupt:
        active.write_bytes(b"physically damaged index")
    saved = active.read_bytes()
    second = archive(tmp_path / "b.zip", index("B"), [pitch(2)])
    cancelled = Event()

    def cancel(event: Progress) -> None:
        if event.phase == "import":
            cancelled.set()

    with pytest.raises(DictionaryError) as failure:
        service.import_archive(
            second, source_id="two", operation=Operation(cancel, cancelled.is_set)
        )
    assert failure.value.kind == ErrorKind.CANCELLED
    assert service.priority() == ()
    assert _active_index(root) == INDEX_NAME
    assert active.read_bytes() == saved
    candidates = list(root.glob("index-*.sqlite3"))
    assert len(candidates) == int(corrupt)

    service.import_archive(second, source_id="two")

    reopened = DictionaryService(root)
    assert [item.source.id for item in reopened.list() if item.state == "installed"] == ["two"]
    assert reopened.verify("two").state == "installed"
    assert [item.pitch for item in reopened.lookup("文句", "もんく").matches] == [{"position": 2}]
    assert _index_rows(root, "SELECT id FROM indexed.sources") == [("two",)]
    assert _index_rows(root, "SELECT source FROM indexed.entries") == [("two",)]
    assert _index_rows(root, "SELECT COUNT(*) FROM indexed.variants") == [(1,)]
    if corrupt:
        assert _active_index(root) == candidates[0].name
        assert active.read_bytes() == saved


def test_rebuild_restores_broken_foreign_keys(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="demo")
    index_db = root / INDEX_NAME
    with closing(sqlite3.connect(index_db, autocommit=True)) as db:
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute(
            "INSERT INTO variants(entry, ordinal, pitch) VALUES (?, ?, ?)",
            (999_999, 0, '{"position":9}'),
        )
        # integrity_check такие ссылки не проверяет, а verify обязан.
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA foreign_key_check").fetchone() is not None
    with pytest.raises(DictionaryError) as failure:
        service.verify("demo")
    assert failure.value.kind == ErrorKind.STORAGE_CORRUPT
    assert service.rebuild("demo").status == "rebuilt"
    assert _index_rows(root, "SELECT COUNT(*) FROM indexed.variants")[0][0] == 1
    assert _index_rows(root, "PRAGMA indexed.foreign_key_check") == []
    assert service.verify("demo").state == "installed"
    assert service.lookup("文句", "もんく").matches[0].pitch == {"position": 0}


def test_full_regeneration_refuses_without_a_usable_archive(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    for source, position in (("one", 0), ("two", 2)):
        service.import_archive(
            archive(tmp_path / f"{source}.zip", index("A"), [pitch(position)]), source_id=source
        )
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        neighbour = db.execute("SELECT key FROM sources WHERE id = 'two'").fetchone()[0]
        db.execute("DELETE FROM archives WHERE source = ?", (neighbour,))
    (root / INDEX_NAME).write_bytes(b"damaged index")
    with pytest.raises(DictionaryError) as failure:
        service.rebuild("one")
    assert failure.value.kind == ErrorKind.ARCHIVE_MISSING
    # Недоступный архив другого источника не уничтожает оставшиеся данные.
    assert service.priority() == ("one", "two")
    assert (root / INDEX_NAME).read_bytes() == b"damaged index"
    with pytest.raises(DictionaryError) as failure:
        service.rebuild("two")
    assert failure.value.kind == ErrorKind.ARCHIVE_MISSING


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("index_url", "https://evil.example/index.json"),
        ("channel", "bogus"),
        ("format", 9),
        ("format", 3.0),
        ("title", ""),
        ("origin", "https://other.example/"),
        ("license", "другая лицензия"),
        ("attribution", "другой автор"),
        ("asset", "other.zip"),
    ],
)
def test_detects_tampered_source_metadata(tmp_path: Path, field: str, value: object) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    original = archive(tmp_path / "a.zip", index("A", remote=True), [pitch(0)])
    service.import_archive(original, source_id="demo")
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        manifest = json.loads(
            db.execute("SELECT manifest FROM sources WHERE id = 'demo'").fetchone()[0]
        )
        manifest["source"][field] = value
        db.execute("UPDATE sources SET manifest = ? WHERE id = 'demo'", (json.dumps(manifest),))
    with pytest.raises(DictionaryError) as failure:
        service.verify("demo")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH
    # Сетевая операция не закрепляет подмену: диагностируется отказ, а не чужой адрес.
    with pytest.raises(DictionaryError) as failure:
        service.check_updates("demo")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH


def test_local_and_catalog_metadata_are_accepted(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    local = archive(tmp_path / "local.zip", index("A"), [pitch(0)])
    custom = service.import_archive(local, source_id="my-dictionary").installation
    assert custom.source.id == "my-dictionary"
    assert service.verify("my-dictionary") == custom
    assert service.check_updates("my-dictionary")[0].status == "unsupported"
    catalogued = DictionaryService.catalog()[0]
    assert catalogued.channel == "github_release"
    assert catalogued.index_url is not None


@pytest.mark.parametrize("kind", ["yomitan", "jmdict"])
def test_index_progress_does_not_return_to_validation(tmp_path: Path, kind: str) -> None:
    service = DictionaryService(tmp_path / "data")
    source = (
        archive(tmp_path / "source.zip", index("A"), [pitch(0)])
        if kind == "yomitan"
        else jmdict_file(tmp_path / "source.gz")
    )
    events: list[Progress] = []
    service.import_archive(source, source_id="demo", operation=Operation(progress=events.append))
    phases: list[str] = []
    for event in events:
        if not phases or phases[-1] != event.phase:
            phases.append(event.phase)
    assert phases == ["validate", "import"]

    events.clear()
    service.verify("demo", operation=Operation(progress=events.append))
    assert {event.phase for event in events} == {"verify"}

    events.clear()
    service.rebuild("demo", operation=Operation(progress=events.append))
    assert {event.phase for event in events} == {"rebuild"}


def test_stored_manifest_uses_column_names(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path)
    installed = service.import_archive(
        archive(tmp_path / "pitch.zip", index("A"), [pitch()])
    ).installation
    with closing(sqlite3.connect(tmp_path / ARCHIVES_NAME)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT token, priority, manifest, id, key FROM sources").fetchone()
        stored = storage._stored(row)
        assert stored.key == row["key"]
        assert stored.token == row["token"]
        assert stored.installation == installed
        assert stored == storage.require(db, installed.source.id)
