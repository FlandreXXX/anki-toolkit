"""Измерения словарных операций, пригодные и для исходной версии пакета."""

import gc
import os
import platform
import subprocess
import tracemalloc
from hashlib import file_digest, sha256
from pathlib import Path
from shutil import copytree
from time import perf_counter
from zipfile import ZipFile

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, Operation
from anki_toolkit.dictionaries import archive as parser
from anki_toolkit.dictionaries.model import ImportResult, Installation
from tests.dictionary_fixtures import archive, index, pitch


@pytest.mark.parametrize(("key", "index"), [("bccwj-suw", 0), ("cejc-suw", 1), ("tatoeba-jpn", 2)])
def test_frequency_lifecycle(
    benchmark: BenchmarkFixture, tmp_path: Path, pytestconfig: pytest.Config, key: str, index: int
):
    paths = pytestconfig.getoption("--frequency-corpora")
    if not paths:
        pytest.skip("Не заданы полные TSV.")
    path = paths[index]
    service = DictionaryService(tmp_path)
    marks: dict[str, float] = {}
    started = perf_counter()

    def progress(event):
        marks.setdefault(event.phase, perf_counter() - started)

    result = benchmark.pedantic(
        service.import_archive,
        args=(path,),
        kwargs={"source_id": key, "operation": Operation(progress=progress)},
        rounds=1,
    )
    assert result.status == "installed"
    marks["installed"] = perf_counter() - started
    service.verify(key)
    marks["verified"] = perf_counter() - started
    service.rebuild(key)
    marks["rebuilt"] = perf_counter() - started
    assert service.verify(key).archive == result.installation.archive
    benchmark.extra_info.update(
        marks=marks,
        sha256=result.installation.archive.sha256,
        size=path.stat().st_size,
        disk=sum(f.stat().st_size for f in tmp_path.iterdir() if f.is_file()),
    )


def _working_set() -> tuple[int, int] | None:
    if platform.system() == "Windows":
        pid = os.getpid()
        data = subprocess.check_output(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                f"$p=Get-Process -Id {pid}; $p.WorkingSet64; $p.PeakWorkingSet64",
            ],
            text=True,
        )
        current, peak = map(int, data.split())
        return current, peak
    status = Path("/proc/self/status")
    if status.exists():
        values = {
            line.split(":")[0]: int(line.split()[1]) * 1024
            for line in status.read_text().splitlines()
            if line.startswith(("VmRSS:", "VmHWM:"))
        }
        return values["VmRSS"], values["VmHWM"]
    return None


def test_frequency_words(benchmark: BenchmarkFixture, pytestconfig: pytest.Config):
    store = pytestconfig.getoption("--frequency-store")
    paths = pytestconfig.getoption("--frequency-corpora")
    if not store or not paths:
        pytest.skip("Не заданы полные таблицы и тестовое хранилище.")
    from anki_toolkit.modules.frequency import Analyzer, Request
    from tests.frequency_calibration import series_digest

    with DictionaryService(store).frequency_snapshot() as view:
        analyzer = Analyzer(view)
        with paths[0].open(encoding="utf8") as stream:
            next(stream)
            words: dict[str, Request] = {}
            for line in stream:
                word = line.split("\t", 3)[2]
                if word and word not in words and len(analyzer.tokenizer.tokenize(word)) == 1:
                    words[word] = Request(word)
                if len(words) == 5000:
                    break
        assert len(words) == 5000
        checksum = benchmark.pedantic(series_digest, args=(analyzer, words.values()), rounds=3)
        assert analyzer.positions is None
        benchmark.extra_info.update(count=len(words), digest=checksum, revisions=analyzer.revisions)


def test_frequency_series(benchmark: BenchmarkFixture, pytestconfig: pytest.Config):
    store = pytestconfig.getoption("--frequency-store")
    if not store:
        pytest.skip("Не задано тестовое хранилище.")
    from anki_toolkit.anki.ui_model import UiModel
    from anki_toolkit.modules.frequency import Analyzer, Request

    memory = {"start": _working_set()}
    model = UiModel(store)
    times = {}
    begin = perf_counter()
    assert model.sources()["sources"]
    times["sources"] = perf_counter() - begin
    with model.service.frequency_snapshot() as view:
        times["snapshot"] = perf_counter() - begin
        analyzer = Analyzer(view)
        times["init"] = perf_counter() - begin
        assert analyzer.analyze(Request("記憶")).score == 76
        times["word"] = perf_counter() - begin
        assert analyzer.analyze(Request("雪が降る")).status == "preliminary"
        times["expression"] = perf_counter() - begin
        requests = [Request(q) for q in ("記憶", "雪が降る", "食べた", "今日")]

        memory["first"] = _working_set()

        def series(analyzer):
            return [analyzer.analyze(q).status for _ in range(512) for q in requests]

        statuses = benchmark.pedantic(series, args=(analyzer,), rounds=3)
        assert len(statuses) == 2048
        times["series"] = perf_counter() - begin
        memory["series"] = _working_set()
        another = Analyzer(view, Operation(cancelled=lambda: True))
        times["repeat_init"] = perf_counter() - begin
        with pytest.raises(DictionaryError):
            another.analyze(requests[0])
        times["cancel"] = perf_counter() - begin
        memory["cancel"] = _working_set()
        benchmark.extra_info.update(
            revisions=analyzer.revisions, host=platform.platform(), machine=platform.machine()
        )
    del analyzer, another
    gc.collect()
    times["closed"] = perf_counter() - begin
    memory["closed"] = _working_set()
    benchmark.extra_info.update(times=times, memory=memory)


_KANJIUM_LOOKUP_SHA256 = "f89db29fd2cdec90fe6965d4ef1d92bfb59e201fc7b2f7b39f49a6cda2e99871"


@pytest.fixture(scope="module")
def small_archive(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return archive(
        tmp_path_factory.mktemp("archives") / "small.zip",
        index("fixture-1"),
        [pitch(1), pitch(0), pitch(2, term="おしゃれ", reading="おしゃれ")],
    )


@pytest.fixture(scope="module")
def actual_archive(pytestconfig: pytest.Config) -> Path:
    path = pytestconfig.getoption("--pitch-benchmark-archive")
    if path is None:
        pytest.skip("Для практического замера нужен --pitch-benchmark-archive.")
    return path


def _record_archive(benchmark: BenchmarkFixture, path: Path, *, mode: str) -> None:
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    with ZipFile(path) as zipped:
        contents = {
            name: sha256(zipped.read(name)).hexdigest() for name in sorted(zipped.namelist())
        }
    benchmark.extra_info.update(
        archive_sha256=digest,
        contents_sha256=sha256(repr(contents).encode()).hexdigest(),
        mode=mode,
    )


@pytest.mark.parametrize("archive_fixture", ["small_archive", "actual_archive"])
def test_import(
    benchmark: BenchmarkFixture,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    archive_fixture: str,
) -> None:
    path: Path = request.getfixturevalue(archive_fixture)
    _record_archive(benchmark, path, mode="empty_dictionary_store")
    counter = 0

    def setup() -> tuple[tuple[Path], dict[str, object]]:
        nonlocal counter
        counter += 1
        return (tmp_path / f"import-{counter}",), {}

    def import_archive(data: Path) -> ImportResult:
        return DictionaryService(data).import_archive(path)

    result = benchmark.pedantic(
        import_archive, setup=setup, rounds=3 if archive_fixture == "actual_archive" else 5
    )
    assert result.status == "installed"
    assert result.installation.archive.statistics.variants > 0
    benchmark.extra_info.update(
        revision=result.installation.archive.index.revision,
        publication=result.installation.publication,
        variants=result.installation.archive.statistics.variants,
    )


@pytest.mark.parametrize("archive_fixture", ["small_archive", "actual_archive"])
def test_rebuild(
    benchmark: BenchmarkFixture,
    tmp_path: Path,
    request: pytest.FixtureRequest,
    archive_fixture: str,
) -> None:
    path: Path = request.getfixturevalue(archive_fixture)
    _record_archive(benchmark, path, mode="installed_complete_index")
    seed = tmp_path / "seed"
    source_id = DictionaryService(seed).import_archive(path).installation.source.id
    counter = 0

    def setup() -> tuple[tuple[DictionaryService, str], dict[str, object]]:
        nonlocal counter
        counter += 1
        data = tmp_path / f"rebuild-{counter}"
        copytree(seed, data)
        return (DictionaryService(data), source_id), {}

    def rebuild(service: DictionaryService, source_id: str) -> ImportResult:
        return service.rebuild(source_id)

    result = benchmark.pedantic(
        rebuild, setup=setup, rounds=3 if archive_fixture == "actual_archive" else 5
    )
    assert result.status == "rebuilt"
    assert result.installation.archive.statistics.variants > 0
    benchmark.extra_info.update(
        revision=result.installation.archive.index.revision,
        publication=result.installation.publication,
        variants=result.installation.archive.statistics.variants,
    )


@pytest.fixture(scope="module", params=["small_archive", "actual_archive"])
def lookup_store(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> tuple[Path, DictionaryService, Installation]:
    path: Path = request.getfixturevalue(request.param)
    service = DictionaryService(tmp_path_factory.mktemp("lookup"))
    installation = service.import_archive(path).installation
    if request.param == "actual_archive" and installation.archive.sha256 != _KANJIUM_LOOKUP_SHA256:
        pytest.skip("Контрольные пары поиска закреплены за Kanjium pitch1.")
    return path, service, installation


@pytest.mark.parametrize("case", ["match", "not_found", "batch"])
def test_lookup(
    benchmark: BenchmarkFixture,
    lookup_store: tuple[Path, DictionaryService, Installation],
    case: str,
) -> None:
    path, service, source = lookup_store
    _record_archive(benchmark, path, mode="reused_service_warm_lookup")
    found = ("文句", "もんく")
    missing = ("甲乙丙丁甲乙丙丁", "こうおつへいてい")
    assert service.lookup(*found).status == "match"
    assert service.lookup(*missing).status == "not_found"
    queries = {"match": [found], "not_found": [missing], "batch": [found, missing] * 16}[case]
    benchmark.extra_info.update(
        revision=source.archive.index.revision,
        publication=source.publication,
        variants=source.archive.statistics.variants,
        sample_size=len(queries),
        sample_sha256=sha256(repr(queries).encode()).hexdigest(),
    )
    if case == "batch":
        results = benchmark(lambda: [service.lookup(*query) for query in queries])
        assert [result.status for result in results] == ["match", "not_found"] * 16
    else:
        assert benchmark(service.lookup, *queries[0]).status == case


def test_metadata_validation(benchmark: BenchmarkFixture) -> None:
    """Раздельные замеры времени и памяти на одном банке без SQLite и сети."""
    rows = [pitch(1, term=f"語{i}") for i in range(2000)]
    for row in rows:
        row[2]["pitches"].append({"position": 0})
    name = "term-meta-bank-v3"
    parser._validate(name, rows[:1], "bank")
    benchmark.pedantic(parser._validate, args=(name, rows, "bank"), rounds=3)
    if tracemalloc.is_tracing():
        pytest.skip("Для замера нужен отдельный запуск без внешней трассировки памяти.")
    enabled = gc.isenabled()
    gc.disable()
    try:
        tracemalloc.start()
        parser._validate(name, rows, "bank")
        retained, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
        if enabled:
            gc.enable()
    benchmark.extra_info.update(records=len(rows), retained_bytes=retained, peak_bytes=peak)
