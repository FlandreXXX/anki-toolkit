import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from threading import Event

import pytest

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, Operation
from anki_toolkit.dictionaries.model import Progress
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, BUSY_TIMEOUT, INDEX_NAME, LOOKUP_SQL

from .dictionary_fixtures import archive, index, pitch


def _edit(path: Path, sql: str, *parameters: object) -> None:
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.execute(sql, parameters)


def test_search_priority_and_addressed_removal(tmp_path: Path) -> None:
    data = tmp_path / "данные и словари"
    service = DictionaryService(data)
    with pytest.raises(DictionaryError) as failure:
        service.lookup("文句", "もんく")
    assert failure.value.kind == ErrorKind.STORAGE_MISSING
    assert not data.exists()
    with pytest.raises(DictionaryError) as failure:
        DictionaryService(None).lookup("文句", "もんく")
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
        plan = list(db.execute("EXPLAIN QUERY PLAN " + LOOKUP_SQL, ("文句", "もんく")))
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
    _edit(index_db, "UPDATE variants SET pitch = ? WHERE entry = 1", '{"position":4}')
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
