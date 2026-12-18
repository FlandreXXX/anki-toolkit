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
from tests.dictionary_fixtures import archive, index, pitch
from tests.e2e.user_reference import main as install_user_entries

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
    assert "".join(result.tones) == "LHLLL"
    assert result.following_tone == "L"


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


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "deck" in metafunc.fixturenames:
        paths = metafunc.config.getoption("--pitch-benchmark-deck") or [None]
        metafunc.parametrize(
            "deck", paths, ids=[path.parent.name if path else None for path in paths]
        )


@pytest.fixture(scope="module")
def deck_dictionary(
    pytestconfig: pytest.Config, tmp_path_factory: pytest.TempPathFactory
) -> tuple[DictionaryService, dict[str, str | None]]:
    source: Path | None = pytestconfig.getoption("--pitch-benchmark-archive")
    jmdict: Path | None = pytestconfig.getoption("--pitch-benchmark-jmdict")
    if source is None or jmdict is None:
        pytest.skip("Нужны --pitch-benchmark-archive и --pitch-benchmark-jmdict.")
    user_entries: Path | None = pytestconfig.getoption("--pitch-benchmark-user-entries")
    if (
        user_entries is not None
        and len(pytestconfig.getoption("--pitch-benchmark-deck") or []) != 1
    ):
        raise pytest.UsageError("Пользовательские записи требуют отдельного замера одной колоды.")
    data = tmp_path_factory.mktemp("deck-dictionary")
    dictionary = DictionaryService(data)
    installed = dictionary.import_archive(source).installation
    lexical = dictionary.import_archive(jmdict).installation
    if user_entries is not None:
        install_user_entries(user_entries, data)
    return dictionary, {
        "archive_sha256": installed.archive.sha256,
        "jmdict_sha256": lexical.archive.sha256,
        "jmdict_revision": lexical.archive.index.revision,
        "revision": installed.archive.index.revision,
        "publication": installed.publication,
        "user_entries_sha256": (
            sha256(user_entries.read_bytes()).hexdigest() if user_entries is not None else None
        ),
    }


def test_deck(
    benchmark: BenchmarkFixture, deck: Path | None, request: pytest.FixtureRequest
) -> None:
    if deck is None:
        pytest.skip("Нужен --pitch-benchmark-deck.")
    payload = deck.read_bytes()
    reference = json.loads(payload)
    entries = reference["entries"]
    assert len(entries) == reference["notes"]
    values = [
        item["field_value"] if item["reason"] == "invalid_input" else item["input"]
        for item in entries
        if item["input"] is not None or item["reason"] == "invalid_input"
    ]
    if not values:
        pytest.skip("В колоде нет запросов для пакетного анализа.")
    dictionary, provenance = request.getfixturevalue("deck_dictionary")
    expected = [analyze_request(value, dictionary) for value in values]
    benchmark.extra_info.update(
        mode="reused_service_warm_lookup",
        sample_size=len(values),
        sample_sha256=sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest(),
        apkg_sha256=reference["apkg_sha256"],
        **provenance,
    )
    measured = benchmark.pedantic(
        lambda: [analyze_request(value, dictionary) for value in values], rounds=5
    )
    assert measured == expected


@pytest.mark.parametrize("enabled", [False, True])
def test_tracing(benchmark: BenchmarkFixture, service: DictionaryService, enabled: bool) -> None:
    from anki_toolkit.core.diagnostics import Trace, current

    def run():
        if not enabled:
            return analyze_request(_VALUE, service)
        token = current.set(Trace())
        try:
            return analyze_request(_VALUE, service)
        finally:
            current.reset(token)

    assert benchmark(run).status == "found"


@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("batched", [True, False])
def test_cli_series(
    benchmark: BenchmarkFixture,
    tmp_path: Path,
    service: DictionaryService,
    batched: bool,
    mixed: bool,
) -> None:
    from contextlib import redirect_stdout
    from io import StringIO

    from anki_toolkit.cli.main import main

    path = tmp_path / "queries.jsonl"
    output = tmp_path / "out.jsonl"
    values = (
        [_VALUE, "{お嬢さん}", "*{お嬢さん}", "おじょうさん,おじょ{お嬢さん}"] * 4
        if mixed
        else [_VALUE] * 16
    )
    size = len(values)
    path.write_text(
        "".join(json.dumps(dict(id=str(i), query=value)) + "\n" for i, value in enumerate(values)),
        "utf-8",
    )
    common = ["--data-dir", str(tmp_path / "dictionary"), "--json"]
    benchmark.extra_info.update(
        sample_size=size,
        mode="cli_in_process",
        mixed=mixed,
        output="jsonl" if batched else "StringIO",
    )

    def run() -> int:
        with redirect_stdout(StringIO()):
            if batched:
                output.unlink(missing_ok=True)
                return main(
                    [
                        "pitch",
                        "analyze-batch",
                        "--input",
                        str(path),
                        "--output",
                        str(output),
                        *common,
                    ]
                )
            return max(main(["pitch", "analyze", value, *common]) for value in values)

    assert benchmark(run) == 0
