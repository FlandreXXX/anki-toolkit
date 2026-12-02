import struct
import zlib
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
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
    with pytest.raises(DictionaryError) as failure:
        DictionaryService(None).verify_archive(path)
    assert failure.value.kind == ErrorKind.INVALID_ARCHIVE
    if location:
        assert failure.value.location is not None and failure.value.location.startswith(location)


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
    monkeypatch.setattr(parser, "MAX_BANK", 200)
    with pytest.raises(DictionaryError, match="размер"):
        service.verify_archive(path)
    monkeypatch.setattr(parser, "MAX_ARCHIVE", 32)
    with pytest.raises(DictionaryError, match="размер ZIP"):
        service.verify_archive(path)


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
    monkeypatch.setattr(parser, "MAX_BANK", 500)
    with pytest.raises(DictionaryError, match="фактический") as failure:
        DictionaryService(None).verify_archive(path)
    assert failure.value.location == "asset"
