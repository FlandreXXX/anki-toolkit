"""Русскоязычная безопасная диагностика и устойчивость выбора ветви схемы."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.archive import _first_error, _validator
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME

from .dictionary_fixtures import archive, index, pitch

MARKER = "SECRET-MARKER-73"
LEAKING_URL = f"https://dictionary.example/index.json?token={MARKER}"


def _zip(path: Path, header: Any, rows: Any) -> Path:
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as zipped:
        zipped.writestr("index.json", json.dumps(header, ensure_ascii=False))
        zipped.writestr("term_meta_bank_1.json", json.dumps(rows, ensure_ascii=False))
    return path


@pytest.mark.parametrize(
    ("header", "rows", "expected"),
    [
        ([LEAKING_URL], [pitch(0)], "index.json"),
        (
            {"title": "С", "revision": "A", "format": 3, "tagMeta": [LEAKING_URL]},
            [pitch(0)],
            "index.json/tagMeta",
        ),
        # Ключ открытой карты недоверен так же, как значение: в путь идёт только имя поля схемы.
        (
            {"title": "С", "revision": "A", "format": 3, "tagMeta": {MARKER: {"category": 7}}},
            [pitch(0)],
            "index.json/tagMeta/*/category",
        ),
        # Ключ, совпадающий с именем поля схемы, всё равно остаётся ключом данных.
        (
            {"title": "С", "revision": "A", "format": 3, "tagMeta": {"category": {"category": 7}}},
            [pitch(0)],
            "index.json/tagMeta/*/category",
        ),
        (LEAKING_URL, [pitch(0)], "index.json"),
        (
            {"title": "С", "revision": "A", "format": 3},
            [[LEAKING_URL, "pitch", {}]],
            "term_meta_bank_1.json/0/2",
        ),
        (
            {"title": "С", "revision": "A", "format": 3},
            [["文句", "pitch", {"reading": 7}]],
            "term_meta_bank_1.json/0/2/reading",
        ),
    ],
)
def test_untrusted_values_do_not_reach_user_facing_messages(
    tmp_path: Path, header: Any, rows: Any, expected: str
) -> None:
    service = DictionaryService(tmp_path / "data")
    path = _zip(tmp_path / "leak.zip", header, rows)
    with pytest.raises(DictionaryError) as failure:
        service.import_archive(path, source_id="demo")
    error = failure.value
    assert error.kind == ErrorKind.INVALID_ARCHIVE
    assert error.location == expected
    shown = f"{error.message}{error.location}"
    assert MARKER not in shown
    # Сообщение русское, а не английское предложение сторонней библиотеки.
    assert "is not" not in error.message and "required property" not in error.message
    # Техническая причина остаётся доступной в цепочке исключений.
    assert error.__cause__ is not None


def test_schema_diagnostic_follows_the_declared_kind_not_the_branch_number() -> None:
    """Ветвь oneOf определяется по типу записи, поэтому порядок вариантов не важен."""
    cases = {
        "pitch": ([["文句", "pitch", {"reading": "もんく", "pitches": [{"position": -1}]}]], 4),
        "freq": ([["文句", "freq", {"value": "много"}]], 2),
        "ipa": ([["文句", "ipa", {"value": 5}]], 2),
    }
    for kind, (value, depth) in cases.items():
        error = _first_error("term-meta-bank-v3", value)
        assert error.validator != "const", kind
        assert len(error.absolute_path) >= depth, (kind, list(error.absolute_path))
        assert list(error.absolute_path)[-1:] != [1], kind


def test_cli_reports_safe_russian_diagnostics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _zip(tmp_path / "bad.zip", [LEAKING_URL], [pitch(0)])
    code = main(["dictionary", "import", str(path), "--data-dir", str(tmp_path / "data"), "--json"])
    captured = capsys.readouterr()
    assert code == 5 and captured.err == ""
    document = json.loads(captured.out)
    assert document["error"]["kind"] == "invalid_archive"
    assert document["error"]["location"] == "index.json"
    assert MARKER not in captured.out
    # Человеческий режим тоже не раскрывает недоверенное значение.
    code = main(["dictionary", "import", str(path), "--data-dir", str(tmp_path / "data")])
    captured = capsys.readouterr()
    assert code == 5 and MARKER not in captured.err
    assert "ошибка словаря" in captured.err


def test_sqlite_failure_messages_are_russian(tmp_path: Path) -> None:
    from anki_toolkit.dictionaries.storage import failure

    class _Error(Exception):
        sqlite_errorcode = 11  # SQLITE_CORRUPT

    error = failure(_Error("database disk image is malformed"))  # type: ignore[arg-type]
    assert error.kind == ErrorKind.STORAGE_CORRUPT
    assert "database disk image" not in error.message
    assert error.message == "Нарушена целостность SQLite."


def test_exit_codes_share_one_classification_source() -> None:
    """Коды завершения выводятся из ErrorKind, а не из повторённого списка строк."""
    from anki_toolkit.cli.dictionary import EXIT_INVALID, EXIT_UNAVAILABLE, _error_code

    assert _error_code(ErrorKind.INVALID_ARCHIVE) == EXIT_INVALID
    assert _error_code(ErrorKind.CONFLICT) == EXIT_INVALID
    assert _error_code(ErrorKind.BUSY) == EXIT_UNAVAILABLE
    assert _error_code(ErrorKind.CANCELLED) == EXIT_UNAVAILABLE
    assert _error_code(None) == EXIT_UNAVAILABLE
    assert _error_code("не существует") == EXIT_UNAVAILABLE


def test_index_zip_revision_is_checked_against_metadata(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    service.import_archive(archive(tmp_path / "a.zip", index("A"), [pitch(0)]), source_id="demo")
    # Испорченное значение схемы в сохранённом ZIP не маскируется общим сообщением.
    broken = _zip(tmp_path / "raw.zip", {"title": "X"}, [pitch(0)])
    assert broken.exists()
    assert _validator("index") is not None
    # Меняется только сохранённая ревизия: байты ZIP и хеш остаются прежними.
    with closing(sqlite3.connect(root / ARCHIVES_NAME, autocommit=True)) as db:
        manifest = json.loads(
            db.execute("SELECT manifest FROM sources WHERE id = 'demo'").fetchone()[0]
        )
        manifest["archive"]["index"]["revision"] = "Z"
        db.execute("UPDATE sources SET manifest = ? WHERE id = 'demo'", (json.dumps(manifest),))
    with pytest.raises(DictionaryError) as failure:
        service.verify("demo")
    assert failure.value.kind == ErrorKind.METADATA_MISMATCH
