"""Частоты в общем жизненном цикле словарей."""

import io
import json
import sqlite3
import struct
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import (
    DictionaryError,
    DictionaryService,
    ErrorKind,
    Operation,
    Progress,
    frequency,
)
from anki_toolkit.dictionaries.storage import (
    ARCHIVES_NAME,
    INDEX_NAME,
    Storage,
    frequency_keys,
    frequency_rows,
)

from .dictionary_fixtures import archive, index, jmdict_file, pitch


def sentences(tmp_path: Path) -> Path:
    path = tmp_path / "jpn.tsv"
    path.write_bytes(
        "1\tjpn\t雪が降る。雪が降る。\n3\tjpn\t雪が舞う。\n4\tjpn\tあああ\n5\tjpn\t雨\n".encode()
    )
    return path


def _corrupt_frequency_zip() -> bytes:
    output = io.BytesIO()
    member = "dir/" + frequency.DOWNLOADS["cejc-suw"][1]
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(member, bytes(range(256)) * 64)
    data = bytearray(output.getvalue())
    local = data.find(b"PK\x03\x04")
    name_length = struct.unpack_from("<H", data, local + 26)[0]
    extra_length = struct.unpack_from("<H", data, local + 28)[0]
    start = local + 30 + name_length + extra_length
    for offset in range(start + 4, start + 30):
        data[offset] ^= 0xFF
    return bytes(data)


def test_corrupt_frequency_deflate_is_invalid_archive_without_publish(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data = _corrupt_frequency_zip()

    class Transport:
        def fetch(self, url, target, limit, operation):
            operation.check()
            assert url == frequency.DOWNLOADS["cejc-suw"][0]
            target.write(data)

    published = False

    def publish(*args, **kwargs):
        nonlocal published
        published = True
        pytest.fail("_publish не должен вызываться")

    monkeypatch.setattr(DictionaryService, "_publish", publish)
    service = DictionaryService(tmp_path / "service-data", _transport=Transport())
    with pytest.raises(DictionaryError) as error:
        service.install("cejc-suw")
    assert error.value.kind == ErrorKind.INVALID_ARCHIVE
    assert not published
    assert not (tmp_path / "service-data" / ARCHIVES_NAME).exists()

    from anki_toolkit.dictionaries import service as dictionary_service

    cli_data = tmp_path / "cli-data"
    monkeypatch.setattr(dictionary_service, "PublicTransport", lambda: Transport())
    capsys.readouterr()
    assert main(["dictionary", "install", "cejc-suw", "--data-dir", str(cli_data), "--json"]) == 5
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "invalid_archive"
    assert not (cli_data / ARCHIVES_NAME).exists()


def test_unpack_separates_write_failure_from_corrupt_archive() -> None:
    valid = io.BytesIO()
    with ZipFile(valid, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("dir/" + frequency.DOWNLOADS["cejc-suw"][1], b"rank\tlForm\tlemma\n")
    payload = valid.getvalue()

    class FailingOutput(io.BytesIO):
        def write(self, data: object) -> int:
            raise OSError("диск заполнен")

    compressed = io.BytesIO(payload)
    output = FailingOutput()
    operation = Operation()
    with pytest.raises(DictionaryError) as error:
        frequency.unpack("cejc-suw", compressed, output, operation)
    assert error.value.kind == ErrorKind.STORAGE_UNAVAILABLE
    assert isinstance(error.value.__cause__, OSError)

    corrupt = io.BytesIO(_corrupt_frequency_zip())
    output = io.BytesIO()
    operation = Operation()
    with pytest.raises(DictionaryError) as error:
        frequency.unpack("cejc-suw", corrupt, output, operation)
    assert error.value.kind == ErrorKind.INVALID_ARCHIVE

    compressed = io.BytesIO(payload)
    output = io.BytesIO()
    operation = Operation(cancelled=lambda: True)
    with pytest.raises(DictionaryError) as error:
        frequency.unpack("cejc-suw", compressed, output, operation)
    assert error.value.kind == ErrorKind.CANCELLED

    class BrokenOutput(io.BytesIO):
        def write(self, data: object) -> int:
            raise ValueError("другая ошибка")

    compressed = io.BytesIO(payload)
    output = BrokenOutput()
    operation = Operation()
    with pytest.raises(ValueError, match="другая"):
        frequency.unpack("cejc-suw", compressed, output, operation)


def _stored_frequency(value: object) -> str:
    return json.dumps([["ハシ", "橋", "名詞", "", "和"], [value, [0, 0.0, 1], [0, 0.0, 1]]])


def test_expression_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = tmp_path / "data"
    service = DictionaryService(data)
    assert all(r.status == "unavailable" for r in service.lookup_frequency("降る"))
    path = sentences(tmp_path)
    report = service.verify_archive(path)
    assert report.statistics.records_read == 4
    assert report.index.title == "TSV японских предложений"
    assert report.index.url is None
    assert report.index.license is None
    assert report.index.attribution is None
    assert "происхождение не подтверждено" in (report.index.description or "")
    with pytest.raises(DictionaryError, match="tatoeba-jpn"):
        service.import_archive(path)
    assert service.lookup_frequency("雪が降る", unit="expression")[-1].status == "unavailable"
    first = service.import_archive(path, source_id="tatoeba-jpn").installation
    assert first.source.id == "tatoeba-jpn"
    assert first.source.origin == "https://tatoeba.org/en/downloads"
    assert first.source.license == "CC BY 2.0 FR"
    assert first.source.attribution == "Tatoeba contributors"
    assert first.source.capabilities == ("frequency",)
    assert service.import_archive(path, source_id="tatoeba-jpn").status == "unchanged"
    assert service.check_updates(first.source.id)[0].status == "unsupported"
    assert service.lookup("雪", "ゆき").status == "no_dictionary"
    assert service.lookup_readings("雪").status == "no_dictionary"
    assert service.lookup_frequency("降る")[-1].status == "unsupported_unit"
    assert service.lookup_frequency("雪", unit="expression")[-1].status == "unsupported_unit"
    assert (
        main(
            [
                "dictionary",
                "frequency",
                "--term",
                "雪が降る",
                "--unit",
                "expression",
                "--data-dir",
                str(data),
                "--json",
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out)["results"][-1]
    assert result["revision"] == sha256(path.read_bytes()).hexdigest()
    assert result["entries"][0]["observations"] == [
        dict(
            group="total",
            count=2,
            tokens=None,
            pmw=None,
            rank=None,
            sentences=4,
            matching_sentences=1,
        )
    ]
    for term, count in [("ああ", 2), ("雪が止む", 0)]:
        found = service.lookup_frequency(term, unit="expression")[-1]
        assert found.entries[0].observations[0].count == count
    service.remove(first.source.id)
    assert service.lookup_frequency("雪が降る", unit="expression")[-1].status == "unavailable"


def test_tatoeba_explicit_reimport_restores_missing_archive(tmp_path: Path) -> None:
    path = sentences(tmp_path)
    data = tmp_path / "data"
    service = DictionaryService(data)
    installed = service.import_archive(path, source_id="tatoeba-jpn").installation
    expected = service.lookup_frequency("雪が降る", unit="expression")
    with Storage(data).connect() as db:
        db.execute(
            "DELETE FROM main.archives WHERE source = (SELECT key FROM main.sources WHERE id = ?)",
            ("tatoeba-jpn",),
        )
    assert service.list()[0].issue == ErrorKind.ARCHIVE_MISSING
    with pytest.raises(DictionaryError) as error:
        service.import_archive(path, source_id="tatoeba-jpn")
    assert error.value.kind == ErrorKind.ARCHIVE_MISSING
    restored = service.import_archive(path, source_id="tatoeba-jpn", replace_existing=True)
    assert restored.status == "installed"
    assert restored.installation.source.id == "tatoeba-jpn"
    assert restored.installation.archive == installed.archive
    assert service.verify("tatoeba-jpn").source.id == "tatoeba-jpn"
    assert service.lookup_frequency("雪が降る", unit="expression") == expected
    assert service.import_archive(path, source_id="tatoeba-jpn").status == "unchanged"


def test_tatoeba_bom_is_accepted(tmp_path: Path) -> None:
    path = tmp_path / "bom.tsv"
    path.write_bytes("\ufeff1\tjpn\t雨が降る\n".encode())
    service = DictionaryService(tmp_path / "data")
    source = service.import_archive(path, source_id="tatoeba-jpn").installation.source
    assert source.id == "tatoeba-jpn"
    assert service.lookup_frequency("雨が降る", unit="expression")[-1].status == "match"
    assert service.verify("tatoeba-jpn").source.id == "tatoeba-jpn"


@pytest.mark.parametrize(
    "prefix",
    [
        b"\xef\xbb\xbf\r\n",
        b"\xef\xbb\xbf \t\r\n\n",
        b"\n",
        b"\r\n \t\n",
    ],
)
def test_tatoeba_skips_leading_blank_lines(tmp_path: Path, prefix: bytes) -> None:
    body = "1\tjpn\t雪が降る。雪が降る。\n3\tjpn\t雪が舞う。\n4\tjpn\tあああ\n5\tjpn\t雨\n".encode()
    plain = tmp_path / "plain.tsv"
    plain.write_bytes(body)
    path = tmp_path / "leading.tsv"
    path.write_bytes(prefix + body)
    expected = DictionaryService(tmp_path / "expected")
    expected_installation = expected.import_archive(plain, source_id="tatoeba-jpn").installation
    service = DictionaryService(tmp_path / "data")
    installation = service.import_archive(path, source_id="tatoeba-jpn").installation
    assert installation.archive.statistics.records_read == 4
    assert installation.archive.statistics.records_imported == 4
    assert installation.archive.statistics == expected_installation.archive.statistics
    for term in ("雪が降る", "雪が舞う", "ああ", "雨"):
        actual = service.lookup_frequency(term, unit="expression")[-1]
        original = expected.lookup_frequency(term, unit="expression")[-1]
        assert actual.status == original.status
        assert actual.entries == original.entries
    assert service.verify("tatoeba-jpn").source.id == "tatoeba-jpn"


@pytest.mark.parametrize(
    "data",
    [
        "1\tjpn\t雪が降る。\n\n3\tjpn\t雪が舞う。\n".encode(),
        "1\tjpn\t雪が降る。\n \t \r\n".encode(),
        b"",
        b"\xef\xbb\xbf\r\n \t\n",
    ],
)
def test_tatoeba_rejects_blank_inside_or_blank_corpus(tmp_path: Path, data: bytes) -> None:
    path = tmp_path / "invalid.tsv"
    path.write_bytes(data)
    service = DictionaryService(tmp_path / "data")
    with pytest.raises(DictionaryError) as error:
        service.import_archive(path, source_id="tatoeba-jpn")
    assert error.value.kind == ErrorKind.INVALID_ARCHIVE


def test_legacy_tatoeba_installation_requires_explicit_reconfirmation(tmp_path: Path) -> None:
    path = sentences(tmp_path)
    data = tmp_path / "data"
    service = DictionaryService(data)
    installed = service.import_archive(path, source_id="tatoeba-jpn").installation
    assert installed.origin_confirmed is True
    with closing(sqlite3.connect(data / ARCHIVES_NAME, autocommit=True)) as db:
        db.execute(
            "UPDATE sources SET manifest = json_remove(manifest, '$.origin_confirmed') "
            "WHERE id = ?",
            ("tatoeba-jpn",),
        )
    legacy = service.list()[0]
    assert legacy.origin_confirmed is False
    for operation in (service.verify, service.rebuild):
        with pytest.raises(DictionaryError) as error:
            operation("tatoeba-jpn")
        assert error.value.kind == ErrorKind.METADATA_MISMATCH
        assert "tatoeba-jpn" in error.value.message
    assert service.lookup_frequency("雪が降る", unit="expression")[-1].status == "unavailable"
    with closing(sqlite3.connect(data / ARCHIVES_NAME)) as db:
        raw = db.execute("SELECT manifest FROM sources WHERE id = 'tatoeba-jpn'").fetchone()[0]
        assert "origin_confirmed" not in json.loads(raw)
    migrated = service.import_archive(path, source_id="tatoeba-jpn").installation
    assert migrated.origin_confirmed is True
    assert service.verify("tatoeba-jpn").origin_confirmed is True
    assert service.lookup_frequency("雪が降る", unit="expression")[-1].status == "match"


def test_rebuild_other_source_skips_unconfirmed_legacy_tatoeba(tmp_path: Path) -> None:
    data = tmp_path / "data"
    service = DictionaryService(data)
    example = service.import_archive(
        archive(tmp_path / "pitch.zip", index("A"), [pitch()]), source_id="example"
    ).installation
    tatoeba = sentences(tmp_path)
    service.import_archive(tatoeba, source_id="tatoeba-jpn")
    with closing(sqlite3.connect(data / ARCHIVES_NAME, autocommit=True)) as db:
        db.execute(
            "UPDATE sources SET manifest = json_remove(manifest, '$.origin_confirmed') "
            "WHERE id = ?",
            ("tatoeba-jpn",),
        )
    (data / INDEX_NAME).unlink()
    rebuilt = service.rebuild("example")
    assert rebuilt.status == "rebuilt"
    assert rebuilt.installation == example
    assert service.verify("example") == example
    assert service.lookup("文句", "もんく").matches
    assert service.lookup_frequency("雪が降る", unit="expression")[-1].status == "unavailable"
    with pytest.raises(DictionaryError) as error:
        service.verify("tatoeba-jpn")
    assert error.value.kind == ErrorKind.METADATA_MISMATCH
    with pytest.raises(DictionaryError) as error:
        service.rebuild("tatoeba-jpn")
    assert error.value.kind == ErrorKind.METADATA_MISMATCH
    listed = {item.source.id: item for item in service.list()}
    assert listed["example"].state == "installed"
    assert listed["tatoeba-jpn"].state == "installed"


def test_tatoeba_origin_is_confirmed_in_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = sentences(tmp_path)
    data = tmp_path / "cli-data"
    common = ["--data-dir", str(data), "--json"]

    assert main(["dictionary", "verify", "--archive", str(path), "--json"]) == 0
    verified = json.loads(capsys.readouterr().out)
    index = verified["archive"]["index"]
    assert index["title"] == "TSV японских предложений"
    assert index["format"] == "tatoeba"
    assert index["url"] is None
    assert index["license"] is None
    assert index["attribution"] is None
    assert "происхождение не подтверждено" in index["description"]
    rendered = json.dumps(verified, ensure_ascii=False)
    assert "tatoeba-jpn" not in rendered
    assert "tatoeba.org" not in rendered
    assert "CC BY 2.0 FR" not in rendered

    assert main(["dictionary", "import", str(path), *common]) == 5
    missing = json.loads(capsys.readouterr().out)["error"]
    assert missing["kind"] == "invalid_input"
    assert "tatoeba-jpn" in missing["message"]
    assert main(["dictionary", "import", str(path), "--id", "other", *common]) == 5
    wrong = json.loads(capsys.readouterr().out)["error"]
    assert wrong["kind"] == "invalid_input"
    assert "tatoeba-jpn" in wrong["message"]
    assert main(["dictionary", "import", str(path), "--id", "tatoeba-jpn", *common]) == 0
    source = json.loads(capsys.readouterr().out)["installation"]["source"]
    assert source["id"] == "tatoeba-jpn"
    assert source["origin"] == "https://tatoeba.org/en/downloads"
    assert source["license"] == "CC BY 2.0 FR"
    assert source["attribution"] == "Tatoeba contributors"


def test_lemma_groups(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "list.tsv"
    path.write_bytes(
        (
            "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw"
            "\tX_rank\tX_frequency\tX_pmw\n"
            "1\tハシ\t橋\t名詞\t\t和\t3\t600000\t1\t2\t1000000\t1\t0\t0.0\n"
            "2\tキョウ\t橋\t接尾辞\t\t漢\t1\t200000\t2\t0\t0.0\t\t\t\n"
            "2\t\t\t歌\t\t\t1\t200000\t\t\t\t\t\t\n"
            "3\tハシ\t端\t名詞\t\t和\t\t123.5\t7\t\t7.5\t\t\t\n"
            "4\tハシ\t片\t名詞\t\t和\t\t\t9\t\t\t\t\t\n"
        ).encode()
    )
    service = DictionaryService(tmp_path / "data")
    with pytest.raises(DictionaryError, match="TSV"):
        service.import_archive(path)
    monkeypatch.setitem(
        frequency._LISTS,
        sha256(path.read_bytes()).hexdigest(),
        (frequency.CORPORA["bccwj-suw"], "fixture"),
    )
    source = service.import_archive(path).installation.source
    assert service.verify(source.id).archive.statistics.skipped == {"no_lemma": 1}
    word = service.lookup_frequency("橋")[0]
    assert word.revision == "fixture"
    assert [entry.reading for entry in word.entries] == ["ハシ", "キョウ"]
    assert word.entries[0].observations[0] == frequency.Observation("total", 3, 5, 600000, 1)
    assert word.entries[1].observations[1] == frequency.Observation("PB", 0, 2, 0, 2)
    assert word.entries[0].observations[2] == frequency.Observation("X", 0, 0, None, 1)
    assert word.entries[1].observations[2] == frequency.Observation("X", None, 0, None, None)
    assert service.lookup_frequency("箸")[0].status == "not_listed"
    assert service.lookup_frequency("橋を渡る", unit="expression")[0].status == "unsupported_unit"
    ranked = service.lookup_frequency("端")[0]
    assert ranked.status == "match"
    assert ranked.entries[0].observations == (
        frequency.Observation("total", None, 5, 123.5, 3),
        frequency.Observation("PB", None, 2, 7.5, 7),
        frequency.Observation("X", None, 0, None, None),
    )
    rank_only = service.lookup_frequency("片")[0]
    assert rank_only.status == "match"
    assert rank_only.entries[0].observations == (
        frequency.Observation("total", None, 5, None, 4),
        frequency.Observation("PB", None, 2, None, 9),
        frequency.Observation("X", None, 0, None, None),
    )
    total = word.entries[0].observations[0]
    assert (total.rank, total.count, total.pmw) == (1, 3, 600000)


def test_cejc_zero_count_with_empty_pmw(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "cejc.tsv"
    path.write_bytes(
        (
            "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw"
            "\tX_rank\tX_frequency\tX_pmw\n"
            "1\tハシ\t橋\t名詞\t\t和\t0\t\t2\t0\t\t\t\t\n"
        ).encode()
    )
    monkeypatch.setitem(
        frequency._LISTS,
        sha256(path.read_bytes()).hexdigest(),
        (frequency.CORPORA["cejc-suw"], "202209"),
    )
    service = DictionaryService(tmp_path / "data")
    source = service.import_archive(path).installation.source
    assert source.id == "cejc-suw"
    word = service.lookup_frequency("橋")[1]
    assert word.status == "match"
    assert word.entries[0].observations == (
        frequency.Observation("total", 0, 0, None, 1),
        frequency.Observation("PB", 0, 0, None, 2),
        frequency.Observation("X", None, 0, None, None),
    )
    assert service.verify("cejc-suw").source.id == "cejc-suw"


@pytest.mark.parametrize(
    ("ordinal", "document"),
    [
        (0, "{"),
        (0, json.dumps([["только"], []])),
        (0, _stored_frequency([-1, 600000, 1])),
        (0, _stored_frequency([3, 600000, -1])),
        (0, _stored_frequency([3, -1.0, 1])),
        (0, _stored_frequency([3, float("nan"), 1])),
        (0, _stored_frequency([3, float("inf"), 1])),
        (0, _stored_frequency([3, 10**400, 1])),
        (1, "{"),
        (1, json.dumps({"не": "список"})),
    ],
)
def test_corrupt_frequency_index_is_dictionary_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ordinal: int,
    document: str,
) -> None:
    path = tmp_path / "bccwj.tsv"
    path.write_text(
        "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw"
        "\tX_rank\tX_frequency\tX_pmw\n"
        "1\tハシ\t橋\t名詞\t\t和\t3\t600000\t1\t2\t1000000\t1\t0\t0.0\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(
        frequency._LISTS,
        sha256(path.read_bytes()).hexdigest(),
        (frequency.CORPORA["bccwj-suw"], "fixture"),
    )
    data = tmp_path / "data"
    service = DictionaryService(data)
    service.import_archive(path)
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        db.execute("UPDATE frequencies SET document = ? WHERE ordinal = ?", (document, ordinal))
    with pytest.raises(DictionaryError) as error:
        service.lookup_frequency("橋")
    assert error.value.kind == ErrorKind.METADATA_MISMATCH
    assert error.value.__cause__ is not None
    assert main(["dictionary", "frequency", "--term", "橋", "--data-dir", str(data), "--json"]) == 5
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out)["error"]["kind"] == "metadata_mismatch"


@pytest.mark.parametrize(
    "row",
    [
        "1\tハシ\t橋\t名詞\t\t和\t-1\t600000\t1\t2\t1000000\t1\t0\t0.0\n",
        "1\tハシ\t橋\t名詞\t\t和\t3\t600000\t-1\t2\t1000000\t1\t0\t0.0\n",
        "1\tハシ\t橋\t名詞\t\t和\t3\t-1.0\t1\t2\t1000000\t1\t0\t0.0\n",
        "1\tハシ\t橋\t名詞\t\t和\t3\tnan\t1\t2\t1000000\t1\t0\t0.0\n",
        "1\tハシ\t橋\t名詞\t\t和\t3\tinf\t1\t2\t1000000\t1\t0\t0.0\n",
    ],
)
def test_frequency_parser_rejects_invalid_numbers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, row: str
) -> None:
    path = tmp_path / "bad.tsv"
    path.write_text(
        "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw"
        "\tX_rank\tX_frequency\tX_pmw\n" + row,
        encoding="utf-8",
    )
    monkeypatch.setitem(
        frequency._LISTS,
        sha256(path.read_bytes()).hexdigest(),
        (frequency.CORPORA["bccwj-suw"], "fixture"),
    )
    service = DictionaryService(tmp_path / "data")
    with pytest.raises(DictionaryError) as error:
        service.import_archive(path)
    assert error.value.kind == ErrorKind.INVALID_ARCHIVE


@pytest.mark.parametrize("source_id", ["bccwj-suw", "cejc-suw", "tatoeba-jpn"])
def test_frequency_corpus_ids_are_reserved_for_other_formats(
    tmp_path: Path, source_id: str
) -> None:
    service = DictionaryService(tmp_path / "data")
    zip_path = archive(tmp_path / "pitch.zip", index("A"), [pitch()])
    with pytest.raises(DictionaryError) as error:
        service.import_archive(zip_path, source_id=source_id)
    assert error.value.kind == ErrorKind.CONFLICT
    xml_path = jmdict_file(tmp_path / "jmdict.gz")
    with pytest.raises(DictionaryError) as error:
        service.import_archive(xml_path, source_id=source_id)
    assert error.value.kind == ErrorKind.CONFLICT


def test_legacy_non_frequency_sources_with_reserved_ids_still_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anki_toolkit.dictionaries import service as dictionary_service

    service = DictionaryService(tmp_path / "data")
    xml_path = jmdict_file(tmp_path / "jmdict.gz")
    zip_path = archive(tmp_path / "pitch.zip", index("A"), [pitch()])
    legacy_reserved = dictionary_service._RESERVED_IDS - set(frequency.CORPORA)
    with monkeypatch.context() as patch:
        patch.setattr(dictionary_service, "_RESERVED_IDS", legacy_reserved)
        service.import_archive(xml_path, source_id="bccwj-suw")
        service.import_archive(zip_path, source_id="tatoeba-jpn")
    assert service.verify("bccwj-suw").source.id == "bccwj-suw"
    assert service.verify("tatoeba-jpn").source.id == "tatoeba-jpn"
    assert service.import_archive(xml_path, source_id="bccwj-suw").status == "unchanged"
    assert service.import_archive(zip_path, source_id="tatoeba-jpn").status == "unchanged"
    assert service.check_updates("bccwj-suw")[0].status == "unsupported"
    assert service.check_updates("tatoeba-jpn")[0].status == "unsupported"


@pytest.mark.parametrize("source_id", ["bccwj-suw", "cejc-suw"])
def test_legacy_jmdict_with_reserved_frequency_id_yields_unavailable_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source_id: str
) -> None:
    from anki_toolkit.dictionaries import service as dictionary_service

    service = DictionaryService(tmp_path / "data")
    xml_path = jmdict_file(tmp_path / "jmdict.gz")
    legacy_reserved = dictionary_service._RESERVED_IDS - set(frequency.CORPORA)
    with monkeypatch.context() as patch:
        patch.setattr(dictionary_service, "_RESERVED_IDS", legacy_reserved)
        service.import_archive(xml_path, source_id=source_id)
    with service.frequency_snapshot() as view:
        statuses = {result.corpus.source.id: result.status for result in view.words("表記")}
        assert statuses == {"bccwj-suw": "unavailable", "cejc-suw": "unavailable"}
        assert not view._summaries
        assert view.has_jmdict
        entries = list(view.lexical("表記"))
    assert entries
    assert entries[0]["spellings"][0]["text"] == "表記"


def test_frequency_verify_reads_document_once_and_checks_all_keys(tmp_path: Path) -> None:
    path = tmp_path / "long.tsv"
    sentence = "".join(chr(0x4E00 + i) for i in range(400))
    path.write_bytes(f"1\tjpn\t{sentence}\n2\tjpn\t雨\n".encode())
    data = tmp_path / "data"
    service = DictionaryService(data)
    item = service.import_archive(path, source_id="tatoeba-jpn").installation
    assert item.archive.statistics.records_imported == 2
    storage = Storage(data)
    with storage.connect() as db:
        storage.attach(db)
        documents = list(frequency_rows(db, "tatoeba-jpn"))
        keys = list(frequency_keys(db, "tatoeba-jpn"))
    assert len(documents) == 2
    assert documents[0][1] == sentence
    assert len(keys) == 399
    assert service.verify("tatoeba-jpn").source.id == "tatoeba-jpn"
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        db.execute("DELETE FROM frequency_keys WHERE key = ?", (keys[0][1],))
    with pytest.raises(DictionaryError) as error:
        service.verify("tatoeba-jpn")
    assert error.value.kind == ErrorKind.INDEX_MISMATCH


def test_frequency_cli_json_preserves_corpus_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    header = (
        "rank\tlForm\tlemma\tpos\tsubLemma\twType\tfrequency\tpmw\tPB_rank\tPB_frequency\tPB_pmw"
        "\tX_rank\tX_frequency\tX_pmw\n"
    )
    files = {
        "bccwj-suw": tmp_path / "bccwj.tsv",
        "cejc-suw": tmp_path / "cejc.tsv",
    }
    files["bccwj-suw"].write_text(
        header + "1\tハシ\t橋\t名詞\t\t和\t3\t600000\t1\t2\t1000000\t1\t0\t0.0\n",
        encoding="utf-8",
    )
    files["cejc-suw"].write_text(
        header + "1\tハシ\t橋\t名詞\t\t和\t2\t400000\t1\t2\t1000000\t1\t0\t0.0\n",
        encoding="utf-8",
    )
    for name, path in files.items():
        monkeypatch.setitem(
            frequency._LISTS,
            sha256(path.read_bytes()).hexdigest(),
            (frequency.CORPORA[name], f"fixture-{name}"),
        )
    data = tmp_path / "data"
    service = DictionaryService(data)
    service.import_archive(files["bccwj-suw"])
    service.import_archive(files["cejc-suw"])
    service.import_archive(sentences(tmp_path), source_id="tatoeba-jpn")

    expected = {
        "bccwj-suw": {
            "period": "1976–2005",
            "coverage": "published_lemmas_overlapping_samples",
            "minimum_observed_count": 1,
        },
        "cejc-suw": {
            "period": "2016–2020",
            "coverage": "published_lemmas_overlapping_speaker_and_conversation_groups",
            "minimum_observed_count": 1,
        },
        "tatoeba-jpn": {
            "period": None,
            "coverage": "local_jpn_sentences_overlapping_substrings_min_2",
            "minimum_observed_count": None,
        },
    }

    def corpus_metadata(unit: str, term: str) -> dict[str, dict[str, object]]:
        assert (
            main(
                [
                    "dictionary",
                    "frequency",
                    "--term",
                    term,
                    "--unit",
                    unit,
                    "--data-dir",
                    str(data),
                    "--json",
                ]
            )
            == 0
        )
        results = json.loads(capsys.readouterr().out)["results"]
        return {
            item["corpus"]["source"]["id"]: {
                key: item["corpus"][key] for key in ("period", "coverage", "minimum_observed_count")
            }
            for item in results
        }

    assert corpus_metadata("word", "橋") == expected
    expression = corpus_metadata("expression", "雪が降る")
    assert expression == expected
    assert expression["tatoeba-jpn"]["period"] is None
    assert expression["tatoeba-jpn"]["minimum_observed_count"] is None


def test_ninjal_frequency_sources_do_not_claim_open_license() -> None:
    assert frequency.CORPORA["bccwj-suw"].source.license is None
    assert frequency.CORPORA["cejc-suw"].source.license is None
    assert frequency.CORPORA["tatoeba-jpn"].source.license == "CC BY 2.0 FR"


def test_mixed_migration_and_recovery(tmp_path: Path) -> None:
    data = tmp_path / "store"
    service = DictionaryService(data)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch()]), source_id="example")
    service.import_archive(jmdict_file(tmp_path / "j.xml"))
    service.save_user_entry("客", "きゃく", (0,))
    old = service.priority()
    accent = service.lookup("文句", "もんく")
    readings = service.lookup_readings("文句")
    with closing(sqlite3.connect(data / INDEX_NAME)) as db:
        db.executescript(
            "DROP TABLE frequency_keys; DROP TABLE frequencies; PRAGMA user_version=3;"
        )
    assert service.lookup("文句", "もんく") == accent
    path = sentences(tmp_path)
    item = service.import_archive(path, source_id="tatoeba-jpn").installation
    name = item.source.id
    assert service.verify(name) == item
    expected = service.lookup_frequency("雪が降る", unit="expression")
    path.write_bytes(b"1\tjpn\tabc\n2\teng\tinvalid\n")
    with pytest.raises(DictionaryError, match="TSV"):
        service.import_archive(path, source_id="tatoeba-jpn", replace_existing=True)
    path.write_bytes(b"1\tjpn\tabc\n")
    cancel = False

    def progress(event: Progress) -> None:
        nonlocal cancel
        cancel = event.phase == "import" and event.completed == 1

    with pytest.raises(DictionaryError) as error:
        service.import_archive(
            path,
            source_id="tatoeba-jpn",
            replace_existing=True,
            operation=Operation(progress=progress, cancelled=lambda: cancel),
        )
    assert error.value.kind == ErrorKind.CANCELLED
    assert service.verify(name) == item
    with closing(sqlite3.connect(data / INDEX_NAME, autocommit=True)) as db:
        db.execute("DELETE FROM frequency_keys")
    with pytest.raises(DictionaryError) as error:
        service.verify(name)
    assert error.value.kind == ErrorKind.INDEX_MISMATCH
    service.rebuild(name)
    assert service.lookup_frequency("雪が降る", unit="expression") == expected
    (data / INDEX_NAME).unlink()
    service.rebuild(name)
    assert service.lookup_frequency("雪が降る", unit="expression") == expected
    assert service.lookup("文句", "もんく") == accent
    assert service.lookup_readings("文句") == readings
    service.remove(name)
    assert service.priority() == old
    service.verify("user")
    service.verify("jmdict")


@pytest.mark.parametrize(
    "line",
    [
        b"0\tjpn\tabc",
        b"1\tjpn\t ",
        b"1\tjpn\t\xff",
        b"1\tjpn\ta\n1\tjpn\tb",
        b"1\tjpn\t" + b"a" * 16384,
    ],
)
def test_bad_sentence(tmp_path: Path, line: bytes) -> None:
    path = tmp_path / "bad.tsv"
    path.write_bytes(line)
    service = DictionaryService(None)
    with pytest.raises(DictionaryError) as error:
        service.verify_archive(path)
    assert error.value.kind == ErrorKind.INVALID_ARCHIVE
