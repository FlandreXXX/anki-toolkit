from hashlib import file_digest
from itertools import count
from pathlib import Path

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.pitch_accent import RequestAnalysis, analyze_request
from tests.dictionary_fixtures import ARTICLE, READING_ARTICLES, jmdict_file

_JMDICT_LOOKUP_SHA256 = "7210afb93380e3b543d2c3830770d373429e53645cf807d7a17838071ff1c27c"


@pytest.fixture
def release(tmp_path: Path, pytestconfig: pytest.Config) -> Path:
    provided: Path | None = pytestconfig.getoption("--pitch-benchmark-jmdict")
    return (
        provided
        if provided is not None
        else jmdict_file(tmp_path / "JMdict.gz", READING_ARTICLES + ARTICLE)
    )


@pytest.mark.parametrize("operation", ["import", "rebuild"])
def test_index(benchmark: BenchmarkFixture, release: Path, tmp_path: Path, operation: str) -> None:
    rounds = count()

    def setup():
        service = DictionaryService(tmp_path / f"round-{next(rounds)}")
        if operation == "rebuild":
            service.import_archive(release)
        return (service,), {}

    def measure(service: DictionaryService):
        return (
            service.rebuild("jmdict") if operation == "rebuild" else service.import_archive(release)
        )

    with release.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    benchmark.extra_info.update(input_bytes=release.stat().st_size, jmdict_sha256=digest)
    result = benchmark.pedantic(measure, setup=setup, rounds=3)
    assert result.installation.archive.sha256 == digest
    assert result.installation.archive.statistics.records_imported > 0


@pytest.mark.parametrize("term", ["工場", "事故"])
def test_lexical_lookup(
    benchmark: BenchmarkFixture,
    release: Path,
    tmp_path: Path,
    term: str,
    pytestconfig: pytest.Config,
) -> None:
    actual = pytestconfig.getoption("--pitch-benchmark-jmdict")
    if actual:
        with release.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        if digest != _JMDICT_LOOKUP_SHA256:
            pytest.skip("Контрольные чтения закреплены за выпуском JMdict от 2026-12-02.")
    service = DictionaryService(tmp_path / "dictionary")
    installed = service.import_archive(release).installation
    if actual:
        assert installed.archive.sha256 == _JMDICT_LOOKUP_SHA256
    benchmark.extra_info.update(jmdict_sha256=installed.archive.sha256, term=term)
    result = benchmark(service.lookup_readings, term)
    assert result.status == "found"
    assert len(result.readings) >= 2


@pytest.mark.parametrize("term", ["工場", "事故"])
def test_request_with_accents(benchmark: BenchmarkFixture, tmp_path: Path, term: str) -> None:
    service = DictionaryService(tmp_path / "dictionary")
    service.import_archive(jmdict_file(tmp_path / "JMdict.gz", READING_ARTICLES))
    for form, reading in (("事故", "じこ"), ("工場", "こうじょう"), ("工場", "こうば")):
        service.save_user_entry(form, reading, (0,))
    result = benchmark(analyze_request, f"{{{term}}}", service)
    assert isinstance(result, RequestAnalysis)
    assert result.status == "found"
    # Автоматический режим выбирает одно чтение: пользовательская запись решает спор.
    assert len(result.analyses) == 1
    assert result.reason == "user_priority"
