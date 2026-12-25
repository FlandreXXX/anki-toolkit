"""Явный запуск замеров и подключение локальных практических данных."""

import sqlite3
import sys
from importlib.metadata import version
from pathlib import Path

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

from anki_toolkit import __version__


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("pitch-accent-benchmarks")
    group.addoption(
        "--frequency-corpora",
        type=Path,
        nargs=3,
        help="BCCWJ, CEJC и подтверждённая японская выгрузка Tatoeba.",
    )
    group.addoption("--frequency-store", type=Path, help="Хранилище для чтения в замере.")
    group.addoption("--pitch-benchmark-archive", type=Path, help="Локальный ZIP реального словаря.")
    group.addoption(
        "--pitch-benchmark-deck",
        action="append",
        type=Path,
        help="Проверенные входы колоды в JSON.",
    )
    group.addoption("--pitch-benchmark-jmdict", type=Path, help="Локальный выпуск JMdict.")
    group.addoption(
        "--pitch-benchmark-user-entries", type=Path, help="Пользовательские записи сценария."
    )


@pytest.fixture(autouse=True, scope="module")
def benchmark_only(pytestconfig: pytest.Config) -> None:
    if not pytestconfig.getoption("benchmark_only"):
        pytest.skip("Замеры запускаются отдельно с --benchmark-only.")


@pytest.fixture(autouse=True)
def versions(benchmark_only: None, benchmark: BenchmarkFixture) -> None:
    benchmark.extra_info.update(
        product=__version__,
        python=sys.version,
        sqlite=sqlite3.sqlite_version,
        pytest_benchmark=version("pytest-benchmark"),
    )
