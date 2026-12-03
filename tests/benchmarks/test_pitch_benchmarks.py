"""Измерения предметных операций и пакетного анализа."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.modules.pitch_accent import (
    analyze,
    analyze_request,
    interpret,
    parse_input,
    segment_morae,
    select_variant,
)
from anki_toolkit.modules.pitch_accent.reading import parse_request
from tests.dictionary_fixtures import archive, index, pitch

_VALUE = "おじょうさん{お嬢さん}"


@pytest.fixture
def service(tmp_path: Path) -> DictionaryService:
    source = archive(
        tmp_path / "small.zip",
        index("fixture-1"),
        [pitch(position, term="お嬢さん", reading="おじょうさん") for position in (9, 2, "LHLLL")],
    )
    dictionary = DictionaryService(tmp_path / "dictionary")
    dictionary.import_archive(source)
    return dictionary


def test_parse(benchmark: BenchmarkFixture) -> None:
    assert benchmark(parse_input, _VALUE).term == "お嬢さん"


def test_segment(benchmark: BenchmarkFixture) -> None:
    assert [mora.text for mora in benchmark(segment_morae, "おじょうさん")] == list(
        ("お", "じょ", "う", "さ", "ん")
    )


@pytest.mark.parametrize("position", [2, "LHLLLL"])
def test_interpret(benchmark: BenchmarkFixture, position: int | str) -> None:
    result = benchmark(interpret, position, 5)
    assert "".join(result.tones) == "LHLLL" and result.following_tone == "L"


def test_select(benchmark: BenchmarkFixture, service: DictionaryService) -> None:
    variants = analyze(_VALUE, service).variants
    assert benchmark(select_variant, variants) == 1


def test_single(benchmark: BenchmarkFixture, service: DictionaryService) -> None:
    assert analyze(_VALUE, service).status == "found"
    benchmark.extra_info.update(mode="reused_service_warm_lookup", sample_size=1)
    assert benchmark(analyze, _VALUE, service).selected == 1


def test_batch(benchmark: BenchmarkFixture, service: DictionaryService) -> None:
    values = [_VALUE, "かな{仮名}"] * 16
    assert analyze(_VALUE, service).status == "found"
    benchmark.extra_info.update(mode="reused_service_warm_lookup", sample_size=len(values))
    assert (
        benchmark(lambda: [analyze(value, service).status for value in values])
        == [
            "found",
            "not_found",
        ]
        * 16
    )


def test_deck(benchmark: BenchmarkFixture, pytestconfig: pytest.Config, tmp_path: Path) -> None:
    source: Path | None = pytestconfig.getoption("--pitch-benchmark-archive")
    deck: Path | None = pytestconfig.getoption("--pitch-benchmark-deck")
    jmdict: Path | None = pytestconfig.getoption("--pitch-benchmark-jmdict")
    if source is None or deck is None or jmdict is None:
        pytest.skip(
            "Нужны --pitch-benchmark-archive, --pitch-benchmark-deck и --pitch-benchmark-jmdict."
        )
    payload = deck.read_bytes()
    reference = json.loads(payload)
    values = [item["input"] for item in reference["entries"]]
    assert len(values) == reference["notes"] == 976
    assert all(parse_request(value).mode == "auto" for value in values)
    dictionary = DictionaryService(tmp_path / "dictionary")
    installed = dictionary.import_archive(source).installation
    lexical = dictionary.import_archive(jmdict).installation
    expected = [analyze_request(value, dictionary) for value in values]
    assert any(result.status == "found" for result in expected)
    benchmark.extra_info.update(
        mode="reused_service_warm_lookup",
        sample_size=len(values),
        sample_sha256=sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest(),
        archive_sha256=installed.archive.sha256,
        jmdict_sha256=lexical.archive.sha256,
        jmdict_revision=lexical.archive.index.revision,
        apkg_sha256=reference["apkg_sha256"],
        revision=installed.archive.index.revision,
        publication=installed.publication,
    )
    measured = benchmark.pedantic(
        lambda: [analyze_request(value, dictionary) for value in values], rounds=5
    )
    assert measured == expected
