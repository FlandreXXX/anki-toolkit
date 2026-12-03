"""Проверить переход со словарей, созданных историческими реализациями."""

import io
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, Operation
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME, INDEX_NAME
from anki_toolkit.modules.pitch_accent import analyze, interpret

from ..dictionary_fixtures import index, pitch

_REVISIONS = {
    1: "24ca3dd34762843899895ae2865d7732863b70bc",
    2: "4f363dfae4f89e20ba15b6a26edd275ab255d1e2",
    3: "5285fa5728c6693a6257efcb1452c263d4e92e71",
}


def _historical(root: Path, version: int, code: str, *paths: Path) -> None:
    snapshot = subprocess.run(
        ["git", "archive", _REVISIONS[version], "src"],
        capture_output=True,
        check=True,
    )
    checkout = root / f"historical-{version}"
    with tarfile.open(fileobj=io.BytesIO(snapshot.stdout)) as source:
        source.extractall(checkout, filter="data")
    subprocess.run(
        [sys.executable, "-c", code, *map(str, paths)],
        cwd=root,
        env=os.environ | {"PYTHONPATH": str(checkout / "src")},
        check=True,
    )


def _archives(data: Path) -> list[tuple[str, bytes]]:
    with closing(sqlite3.connect(data / ARCHIVES_NAME)) as db:
        return db.execute("SELECT sha256, data FROM archives ORDER BY source").fetchall()


def check(root: Path, version: int) -> None:
    data = root / f"data-{version}"
    fullwidth = "Ａ" * 10_000
    ascii_key = "A" * len(fullwidth)
    accent = root / "pitch.zip"
    with ZipFile(accent, "w") as archive:
        archive.writestr("index.json", json.dumps(index("history")))
        rows = [pitch(0, term=fullwidth, reading="ご"), pitch(0, term="Ｔ[*?]語", reading="ご")]
        archive.writestr("term_meta_bank_1.json", json.dumps(rows, ensure_ascii=False))
    xml = root / "lexical.xml"
    xml.write_text(
        f"<JMdict><entry><ent_seq>1</ent_seq><k_ele><keb>{fullwidth}</keb></k_ele>"
        "<r_ele><reb>ご</reb></r_ele><sense><field>ling</field>"
        "<gloss>word</gloss></sense></entry></JMdict>",
        encoding="utf-8",
    )
    _historical(
        root,
        version,
        """
from pathlib import Path
from sys import argv
from anki_toolkit.dictionaries import DictionaryService

data, accent, lexical = map(Path, argv[1:4])
service = DictionaryService(data)
service.import_archive(accent, source_id="history")
if argv[4] != "1":
    service.import_archive(lexical)
if argv[4] == "3":
    service.save_user_entry("仮名", "きャ", ("HLL",))
""",
        data,
        accent,
        xml,
        Path(str(version)),
    )
    with closing(sqlite3.connect(data / INDEX_NAME)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == version
    service = DictionaryService(data)
    before = _archives(data)
    if version == 2:
        assert {item.issue for item in service.list()} == {ErrorKind.INDEX_MISMATCH}
    else:
        for query in (ascii_key, fullwidth):
            assert service.lookup(query, "ご").status == "match"
            assert service.lookup_readings(query).status == "found"
        assert service.lookup("T[*?]語", "ご").status == "match"
        assert service.lookup("T*語", "ご").status == "not_found"
        assert service.verify("history").archive.index.revision == "history"

    def cancel() -> bool:
        return True

    try:
        service.rebuild("history", operation=Operation(cancelled=cancel))
    except DictionaryError as error:
        assert error.kind == ErrorKind.CANCELLED
    else:
        raise AssertionError("Перестроение не остановилось при отмене.")
    assert _archives(data) == before
    with closing(sqlite3.connect(data / INDEX_NAME)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == version
    service.rebuild("history")
    assert _archives(data) == before
    reopened = DictionaryService(data)
    assert reopened.verify("history").archive.sha256 == service.verify("history").archive.sha256
    assert reopened.lookup(ascii_key, "ゴ").status == "match"
    if version != 1:
        assert reopened.verify("jmdict").source.id == "jmdict"
        accent_reading, lexical = reopened.lookup_readings(ascii_key).readings
        assert (accent_reading.source_id, lexical.source_id) == ("history", "jmdict")
        qualifiers = lexical.senses[0][1].get("qualifiers")
        assert qualifiers is not None and qualifiers["fields"] == ["ling"]
    if version == 3:
        original = reopened.user_entries()
        assert len(original) == 1 and original[0].positions == ("HLL",)
        result = analyze("きゃ{仮名}", reopened)
        assert result.status == "found" and result.selected == 0
        assert result.variants[0].contour == interpret("HL", 1)
        addition = reopened.save_user_entry("別", "べつ", (0,))
        assert reopened.user_entries() == (*original, addition)
        reopened.verify("user")
    print(f"Проверена историческая схема v{version}, коммит {_REVISIONS[version]}.")


def main() -> None:
    with TemporaryDirectory() as work:
        for version in _REVISIONS:
            check(Path(work), version)


if __name__ == "__main__":
    main()
