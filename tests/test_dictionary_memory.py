"""Жизненный цикл словарей при отключённой автоматической сборке циклов в Anki."""

import gc
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import TreeBuilder

import pytest
from jsonschema import ValidationError

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, Operation
from anki_toolkit.dictionaries import archive as parser
from anki_toolkit.dictionaries.jmdict import JMdictArchive, _JMdictParser

from .dictionary_fixtures import ARTICLE, archive, index, jmdict_file, pitch


@pytest.fixture
def disabled_gc() -> Iterator[None]:
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


def _live(kind: type) -> int:
    return sum(type(obj) is kind for obj in gc.get_objects())


@pytest.mark.usefixtures("disabled_gc")
def test_repeated_indexing_releases_validation_errors(tmp_path: Path) -> None:
    rows = [pitch(1, term=f"語{i}") for i in range(2000)]
    for row in rows:
        row[2]["pitches"].append({"position": 0})
    rows.extend(
        [
            pitch("HLL", tags=["n"], nasal=1, devoice=[2]),
            ["語", "freq", {"reading": "ご", "frequency": {"value": 2}}],
            ["語", "ipa", {"reading": "ご", "transcriptions": [{"ipa": "go"}]}],
        ]
    )
    path = archive(tmp_path / "pitch.zip", index("A"), rows)
    service = DictionaryService(tmp_path / "data")
    before = _live(ValidationError)
    installed = service.import_archive(path).installation
    assert installed.archive.statistics.variants == 4001
    assert _live(ValidationError) == before
    for _ in range(2):
        assert service.verify(installed.source.id) == installed
        installed = service.rebuild(installed.source.id).installation
        assert _live(ValidationError) == before
        assert not gc.isenabled()


@pytest.mark.usefixtures("disabled_gc")
@pytest.mark.parametrize("outcome", ["success", "duplicate", "cancel"])
def test_jmdict_releases_parser(tmp_path: Path, outcome: str) -> None:
    path = jmdict_file(tmp_path / "dict.gz", ARTICLE if outcome == "success" else ARTICLE * 2)
    before = _live(_JMdictParser)
    for _ in range(2):
        with path.open("rb") as stream:
            source = JMdictArchive(stream, Operation())
            if outcome == "success":
                assert source.scan().statistics.records_imported == 1
            else:
                consumed = []
                source.operation = Operation(
                    cancelled=lambda seen=consumed: outcome == "cancel" and bool(seen)
                )
                with pytest.raises(DictionaryError) as failure:
                    source.scan(consumed.append)
                expected = ErrorKind.CANCELLED if outcome == "cancel" else ErrorKind.INVALID_ARCHIVE
                assert failure.value.kind == expected
                # Traceback хранит кадр scan с парсером до освобождения исключения.
                del failure
                assert len(consumed) == 1
        assert _live(_JMdictParser) == before


@pytest.mark.parametrize(
    "row",
    [
        pitch(0),
        pitch("HL", nasal=[1], devoice=2),
        pitch(-1),
        pitch(True),
        pitch(1.0),
        pitch(0, unknown=1),
        [1, *pitch(1)[1:]],
        ["語", "pitch", {"reading": "ご", "pitches": [{}]}],
        ["語", "pitch", {"reading": "ご", "pitches": [], "extra": True}],
        ["語", "freq", 1],
        ["語", "freq", "1"],
        ["語", "freq", {"value": 1}],
        ["語", "freq", {"reading": "ご", "frequency": 2}],
        ["語", "freq", {"value": False}],
        ["語", "ipa", {"reading": "ご", "transcriptions": [{"ipa": "go"}]}],
        ["語", "ipa", {"reading": "ご", "transcriptions": [{"ipa": 2}]}],
        ["語", "other", 1],
        ["語", "pitch"],
        [*pitch(), 1],
        None,
    ],
)
def test_metadata_matches_draft7(row: Any) -> None:
    name = "term-meta-bank-v3"
    rows = [pitch(), row]
    reference = next(parser._validator(name).iter_errors(rows), None)
    actual = parser._bank_error(name, rows)
    if reference is None:
        assert actual is None
    else:
        assert actual.validator == reference.validator
        assert actual.absolute_path == reference.absolute_path


@pytest.mark.parametrize("content", ["語", {"tag": "span", "content": "語"}, {"tag": "unknown"}])
def test_structured_content_matches_draft7(content: Any) -> None:
    name = "term-bank-v3"
    rows = [["語", "ご", "", "", 0, [{"type": "structured-content", "content": content}], 0, ""]]
    assert (parser._bank_error(name, rows) is None) == parser._validator(name).is_valid(rows)


def test_overlapping_alternatives_are_not_exclusive() -> None:
    validator = parser._bank_row("term-meta-bank-v3").evolve(
        schema={"oneOf": [{"type": "integer"}, {"type": "number"}]}
    )
    assert validator.is_valid(0.5)
    assert not validator.is_valid(1)
    assert not validator.is_valid("1")


@pytest.mark.usefixtures("disabled_gc")
def test_cancelled_scan_releases_article_with_saved_error(tmp_path: Path) -> None:
    with jmdict_file(tmp_path / "dict.gz").open("rb") as stream:
        source = JMdictArchive(stream, Operation())
        before = _live(TreeBuilder)
        source.operation = Operation(cancelled=lambda: _live(TreeBuilder) > before)
        with pytest.raises(DictionaryError) as failure:
            source.scan()
        assert failure.value.kind == ErrorKind.CANCELLED
        assert _live(TreeBuilder) == before
