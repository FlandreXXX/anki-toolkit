"""Жизненный цикл словарей при отключённой автоматической сборке циклов в Anki."""

import gc
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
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
        else:
            gc.disable()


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
        repeated = service.import_archive(path)
        assert repeated.status == "unchanged"
        assert repeated.installation == installed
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


@pytest.mark.usefixtures("disabled_gc")
def test_failed_reimport_and_cancelled_rebuild_keep_active_dictionary(tmp_path: Path) -> None:
    root = tmp_path / "data"
    service = DictionaryService(root)
    good = archive(tmp_path / "good.zip", index("A"), [pitch(1)])
    bad = archive(tmp_path / "bad.zip", index("B"), [pitch(2), pitch(True)])
    original = service.import_archive(good, source_id="demo").installation
    before = _live(ValidationError)
    for _ in range(2):
        with pytest.raises(DictionaryError) as failure:
            service.import_archive(bad, source_id="demo", replace_existing=True)
        assert failure.value.kind == ErrorKind.INVALID_ARCHIVE
        del failure
        assert _live(ValidationError) == before
        assert not gc.isenabled()
    assert service.verify("demo") == original
    events = []
    operation = Operation(progress=events.append, cancelled=lambda: bool(events))
    with pytest.raises(DictionaryError) as cancelled:
        service.rebuild("demo", operation=operation)
    assert cancelled.value.kind == ErrorKind.CANCELLED
    assert events[-1].phase == "rebuild"
    reopened = DictionaryService(root)
    assert reopened.verify("demo") == original
    assert reopened.lookup("文句", "もんく").matches[0].pitch == {"position": 1}
    assert reopened.rebuild("demo").status == "rebuilt"
    assert reopened.verify("demo") == original
    assert _live(ValidationError) == before
    assert not gc.isenabled()


@pytest.mark.usefixtures("disabled_gc")
def test_invalid_metadata_releases_error_tree() -> None:
    before = _live(ValidationError)
    for _ in range(4):
        rows = [pitch(1), pitch(True)]
        with pytest.raises(DictionaryError) as failure:
            parser._validate("term-meta-bank-v3", rows, "test")
        assert failure.value.location == "test/1/2/pitches/0/position"
        cause = failure.value.__cause__
        assert isinstance(cause, ValidationError)
        assert cause.validator == "oneOf"
        assert list(cause.absolute_path) == [1, 2, "pitches", 0, "position"]
        del cause, failure
        assert _live(ValidationError) == before
        assert not gc.isenabled()


@pytest.mark.usefixtures("disabled_gc")
def test_invalid_stored_pitch_releases_error_tree(monkeypatch: pytest.MonkeyPatch) -> None:
    validator = parser._pitch_validator()
    seen: list[tuple[str | None, list[Any]]] = []

    def iter_errors(instance: Any) -> Iterator[ValidationError]:
        for error in validator.iter_errors(instance):
            seen.append((error.validator, list(error.absolute_path)))
            yield error

    monkeypatch.setattr(
        parser, "_pitch_validator", lambda: SimpleNamespace(iter_errors=iter_errors)
    )
    before = _live(ValidationError)
    for _ in range(2):
        seen.clear()
        with pytest.raises(DictionaryError, match="Некорректный акцент"):
            parser.parse_stored_pitch('{"position":true}')
        assert seen == [("oneOf", ["position"])]
        assert _live(ValidationError) == before
        assert not gc.isenabled()


@pytest.mark.usefixtures("disabled_gc")
def test_discarded_one_of_errors_release_error_tree() -> None:
    rows = [["語", "pitch", {"reading": "ご", "frequency": 2}]]
    before = _live(ValidationError)
    for _ in range(4):
        with pytest.raises(DictionaryError) as failure:
            parser._validate("term-meta-bank-v3", rows, "test")
        assert failure.value.location == "test/0/2"
        del failure
        assert _live(ValidationError) == before
        assert not gc.isenabled()
