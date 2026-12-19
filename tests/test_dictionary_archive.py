import struct
import zipfile
import zlib
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, Operation
from anki_toolkit.dictionaries import archive as parser

from .dictionary_fixtures import archive, index, pitch


def test_mixed_archive_and_explicit_pitch(tmp_path: Path) -> None:
    header = index("x") | {"version": 3, "attribution": "Автор"}
    del header["format"]
    path = archive(
        tmp_path / "смешанный архив.zip",
        header,
        [
            pitch("LHHL", tags=["n"], nasal=0, devoice=[1, 2]),
            ["文句", "freq", 40],
            ["文句", "ipa", {"reading": "もんく", "transcriptions": []}],
        ],
        **{
            "term_meta_bank_2.json": [pitch(0)],
            "tag_bank_1.json": [["n", "partOfSpeech", 0, "существительное", 0]],
            "term_bank_1.json": [["文句", "もんく", "", "", 0, ["определение"], 0, ""]],
        },
    )
    service = DictionaryService(None)
    result = service.verify_archive(path)
    assert result.index.attribution == "Автор"
    assert result.index.format == 3
    assert result.statistics.records_read == 5
    assert result.statistics.records_imported == result.statistics.variants == 2
    assert result.statistics.skipped == {"freq": 1, "ipa": 1, "term": 1}
    assert result.tag_definitions == (("n", "partOfSpeech", 0, "существительное", 0),)


def test_resource_can_exceed_bank_limit(tmp_path: Path) -> None:
    path = archive(tmp_path / "resources.zip", index("A"), [pitch()])
    resource_size = parser.MAX_BANK + 1
    with ZipFile(path, "a", compression=ZIP_STORED) as zipped:
        zipped.writestr("audio/sample.wav", bytes(resource_size))
    result = DictionaryService(tmp_path / "data").import_archive(path)
    assert result.installation.archive.unpacked_size > resource_size


def test_index_row_limit_rolls_back_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anki_toolkit.dictionaries import service as dictionaries

    service = DictionaryService(tmp_path / "data")
    one = archive(tmp_path / "one.zip", index("A"), [pitch(0)])
    many = archive(
        tmp_path / "many.zip",
        index("B"),
        [pitch(1)],
        **{"term_meta_bank_2.json": [pitch(2)]},
    )
    initial = service.import_archive(one, source_id="demo").installation
    monkeypatch.setattr(dictionaries, "MAX_INDEX_ROWS", 2)
    assert service.verify_archive(one).statistics.variants == 1
    for action in (
        lambda: service.verify_archive(many),
        lambda: service.import_archive(many, source_id="demo", replace_existing=True),
    ):
        with pytest.raises(DictionaryError, match="число строк") as failure:
            action()
        assert failure.value.kind == ErrorKind.INVALID_ARCHIVE
    assert service.verify("demo") == initial


@pytest.mark.parametrize(
    ("header", "rows", "location"),
    [
        (index("x") | {"version": 2}, [pitch()], "index.json"),
        (index("x") | {"format": 2}, [pitch()], "index.json"),
        (index("x") | {"format": True}, [pitch()], "index.json"),
        (index("x") | {"format": 3.0}, [pitch()], "index.json"),
        (index("x") | {"isUpdatable": True}, [pitch()], "index.json"),
        (index("x"), [pitch(True)], "term_meta_bank_1.json/0"),
        (index("x"), [pitch(-1)], "term_meta_bank_1.json/0"),
        (index("x"), [pitch(1.0)], "term_meta_bank_1.json/0"),
        (index("x"), [pitch("")], "term_meta_bank_1.json/0"),
        (index("x"), [pitch("HL\n")], "term_meta_bank_1.json/0"),
        (index("x"), [pitch("LZ")], "term_meta_bank_1.json/0"),
        (index("x"), [pitch(1, nasal=[-1])], "term_meta_bank_1.json/0"),
        (index("x"), [pitch(1, devoice=False)], "term_meta_bank_1.json/0"),
        (index("x"), [pitch(1, tags=[1])], "term_meta_bank_1.json/0"),
        (index("x"), [pitch(1, reading="")], "term_meta_bank_1.json/0"),
        (
            index("x"),
            [["文句", "pitch", {"reading": "もんく", "pitches": []}]],
            "term_meta_bank_1.json/0",
        ),
        (index("x"), [["文句", "unknown", []]], "term_meta_bank_1.json/0"),
        (index("x"), [pitch(), ["文句", "freq", False]], "term_meta_bank_1.json/1"),
        (index("x"), b"[\xff]", "term_meta_bank_1.json"),
        (index("x"), b'[{"a":1,"a":2}]', "term_meta_bank_1.json"),
        (index("x"), b"[NaN]", "term_meta_bank_1.json"),
        (index("x"), b"[Infinity]", "term_meta_bank_1.json"),
        (index("x"), b"[1e1000]", "term_meta_bank_1.json"),
        (index("x"), rb'["\ud800"]', "term_meta_bank_1.json"),
        (index("x"), b"[", "term_meta_bank_1.json"),
        (index("x"), [], None),
        (index("x"), [["文句", "freq", 1]], None),
    ],
)
def test_rejects_bad_dictionary(
    tmp_path: Path, header: Any, rows: Any, location: str | None
) -> None:
    path = archive(tmp_path / "bad.zip", header, rows)
    unconfigured = DictionaryService(None)
    with pytest.raises(DictionaryError) as failure:
        unconfigured.verify_archive(path)
    assert failure.value.kind == ErrorKind.INVALID_ARCHIVE
    if location:
        assert failure.value.location is not None
        assert failure.value.location.startswith(location)


def test_invalid_zip_members(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = DictionaryService(None)
    path = tmp_path / "invalid.zip"
    path.write_bytes(b"")
    with pytest.raises(DictionaryError, match="ZIP"):
        service.verify_archive(path)
    with ZipFile(path, "w") as zipped:
        zipped.writestr("index.json", b"{}")
    with pytest.raises(DictionaryError, match="Отсутствуют банки"):
        service.verify_archive(path)
    archive(path, index("x"), [pitch()], **{"term_meta_bank_1２.json": [pitch()]})
    with pytest.raises(DictionaryError, match="банк Yomitan"):
        service.verify_archive(path)
    archive(path, index("x"), [pitch()], **{"../escaped.txt": b"data"})
    with pytest.raises(DictionaryError, match="путь"):
        service.verify_archive(path)
    archive(path, index("x"), [pitch()])
    with ZipFile(path, "a") as zipped, pytest.warns(UserWarning, match="Duplicate name"):
        zipped.writestr("index.json", b"{}")
    with pytest.raises(DictionaryError, match="Дублирующееся"):
        service.verify_archive(path)
    archive(path, index("x"), [pitch()], **{"asset": b" " * 2048})
    monkeypatch.setattr(parser, "MAX_MEMBERS", 2)
    with pytest.raises(DictionaryError, match="Слишком много"):
        service.verify_archive(path)
    monkeypatch.setattr(parser, "MAX_MEMBERS", 3)
    monkeypatch.setattr(parser, "MAX_BANK", 32)
    with pytest.raises(DictionaryError, match="размер"):
        service.verify_archive(path)
    monkeypatch.setattr(parser, "MAX_UNPACKED", 1000)
    with pytest.raises(DictionaryError, match="суммарный распакованный размер"):
        service.verify_archive(path)
    monkeypatch.setattr(parser, "MAX_ARCHIVE", 32)
    with pytest.raises(DictionaryError, match="размер ZIP"):
        service.verify_archive(path)


@pytest.mark.parametrize("zip64", [False, True])
def test_zip_comment_keeps_original_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, zip64: bool
) -> None:
    with monkeypatch.context() as settings:
        if zip64:
            settings.setattr(zipfile, "ZIP64_LIMIT", 128)
        path = archive(tmp_path / "comment.zip", index("A"), [pitch()])
        with ZipFile(path, "a") as zipped:
            zipped.comment = b"Comment with PK\x05\x06 bytes"

    service = DictionaryService(tmp_path / "data")
    assert (b"PK\x06\x06" in path.read_bytes()) == zip64
    report = service.verify_archive(path)
    assert report.sha256 == sha256(path.read_bytes()).hexdigest()
    assert service.import_archive(path, source_id="demo").installation.archive == report
    assert service.verify("demo").archive == report


def test_directory_preflight_requires_exact_member_count(tmp_path: Path) -> None:
    path = archive(tmp_path / "dictionary.zip", index("A"), [pitch()])
    data = path.read_bytes()
    end = data.rindex(b"PK\x05\x06")
    _, _, _, _, count, length, _, _ = parser._END.unpack_from(data, end)
    parser._check_members(BytesIO(data), end, length, count, Operation())
    with pytest.raises(DictionaryError, match="Число объектов"):
        parser._check_members(BytesIO(data), end, length, count - 1, Operation())


def test_zip_actual_decompression_limit_uses_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = archive(tmp_path / "declared.zip", index("x"), [pitch()])
    data = b"some data\n" * 60
    with ZipFile(path, "a", compression=ZIP_DEFLATED) as zipped:
        zipped.writestr("asset", data)
        local = zipped.getinfo("asset").header_offset
    modified = bytearray(path.read_bytes())
    central = modified.rindex(b"PK\x01\x02")
    size = 8
    # Центральный и локальный заголовки утверждают, что поток завершился после 8 байт.
    struct.pack_into(
        "<II",
        modified,
        central + 16,
        zlib.crc32(data[:size]),
        struct.unpack_from("<I", modified, central + 20)[0],
    )
    struct.pack_into("<I", modified, central + 24, size)
    struct.pack_into("<I", modified, local + 14, zlib.crc32(data[:size]))
    struct.pack_into("<I", modified, local + 22, size)
    path.write_bytes(modified)
    monkeypatch.setattr(parser, "MAX_UNPACKED", 500)
    unconfigured = DictionaryService(None)
    with pytest.raises(DictionaryError, match="фактический") as failure:
        unconfigured.verify_archive(path)
    assert failure.value.location == "asset"
