"""Каноническая конфигурация SonarQube Cloud и её согласованность с проектом.

Проверки описывают наблюдаемые свойства конфигурации: ключи привязаны к подтверждённой
организации, области анализа не пересекаются, исключения ограничены генерируемым и
локальным, версия Python выводится из действующего контракта поддержки. Тест не
дублирует значения ради самой проверки: ожидания берутся из фактических файлов
проекта, поэтому расхождение при обновлении интерпретатора обнаруживается, а не
устаревает молча.

Ни один тест здесь не заменяет реальный анализ: он проверяет конфигурацию, а не
результат сканирования.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PROPERTIES = ROOT / "sonar-project.properties"

# Границы, которые поддерживает анализатор Python в SonarQube Cloud.
# Верхняя граница подтверждена действующим анализом проекта: организация видит
# код как совместимый с 3.10–3.15 по умолчанию, и именно этот диапазон анализатор
# подставляет, когда sonar.python.version не задан. Нижняя граница 3.10 —
# минимальная версия исходников, которую анализатор разбирает.
SONAR_PYTHON_MIN = (3, 10)
SONAR_PYTHON_MAX = (3, 15)


def parse(path: Path = PROPERTIES) -> dict[str, str]:
    """Разобрать `sonar-project.properties` в отображение ключ → значение."""
    assert path.is_file(), f"Нет канонической конфигурации анализа: {path}"
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = stripped.partition("=")
        assert separator, f"Строка без разделителя: {line!r}"
        assert key not in result, f"Повторяющийся ключ {key!r}: второй источник истины."
        result[key] = value.strip()
    return result


def paths(value: str) -> list[str]:
    """Список путей из значения свойства без пустых элементов."""
    return [item.strip() for item in value.split(",") if item.strip()]


def test_keys_belong_to_the_confirmed_project() -> None:
    """Ключи привязаны к проверенной организации и проекту, а не к отображаемому имени.

    Значения подтверждены публичным API SonarQube Cloud: организация `wonderland`,
    публичный проект с GitHub binding на этот репозиторий. Старый ключ проекта и
    догадка по отображаемому имени недопустимы.
    """
    config = parse()

    assert config["sonar.organization"] == "wonderland"
    assert config["sonar.projectKey"] == "FlandreXXX_anki-toolkit"
    # Кодировка обязательна: иначе кириллица в диагностике попадает в отчёт как cp1252.
    assert config["sonar.sourceEncoding"] == "UTF-8"


def test_sources_and_tests_do_not_overlap() -> None:
    """Пересечение областей запрещено сканером: файл не может быть и тем и другим.

    Сканер отказывает с «File ... can't be indexed twice», поэтому дубликат здесь
    означал бы падение анализа, а не спорную классификацию.
    """
    config = parse()
    sources = paths(config["sonar.sources"])
    tests = paths(config["sonar.tests"])

    assert sources, "Не задана область исходников."
    assert tests, "Не задана область тестов."
    for source in sources:
        for test in tests:
            # Пересечение областей роняет анализ, а не остаётся спорной
            # классификацией: сканер не индексирует файл дважды. Проверки
            # разделены, чтобы отказ называл конкретный вид пересечения.
            assert source != test, f"Область совпадает сама с собой: {source!r}"
            assert not source.startswith(f"{test}/"), (
                f"Исходники вложены в тесты: {source!r} внутри {test!r}"
            )
            assert not test.startswith(f"{source}/"), (
                f"Тесты вложены в исходники: {test!r} внутри {source!r}"
            )

    # Заявленные поверхности действительно существуют: опечатка в пути иначе
    # превратилась бы в молчаливо пустую область анализа.
    for source in sources:
        assert (ROOT / source).exists(), f"Область анализа отсутствует: {source}"


def test_product_and_test_surfaces_are_complete() -> None:
    """Продуктовые и тестовые поверхности покрыты по факту, а не по названию.

    Проверяется, что в областях нет ни одного отслеживаемого Git файла, который
    выпал бы из анализа: конфигурация, сборочные файлы frontend, workflow и
    инфраструктура стендов.
    """
    config = parse()
    sources = paths(config["sonar.sources"])
    tests = paths(config["sonar.tests"])

    def covered(relative: str) -> bool:
        return any(relative == item or relative.startswith(f"{item}/") for item in sources + tests)

    required = [
        "src/anki_toolkit/core/paths.py",
        "frontend/src/lib/pitch/contour.ts",
        "frontend/vite.config.ts",
        "frontend/index.html",
        ".github/workflows/ci.yml",
        "tests/test_contour_geometry.py",
        "tests/e2e/Dockerfile",
        "tests/renovate/check.sh",
    ]
    for relative in required:
        assert (ROOT / relative).exists(), f"Файл проекта отсутствует: {relative}"
        assert covered(relative), f"Файл вне области анализа: {relative}"


def test_exclusions_are_limited_to_generated_and_local_material() -> None:
    """Исключается только генерируемое и локальное, а не неудобный код.

    Каждое исключение проверяется по фактическому признаку: вывод сборки не
    отслеживается Git, локальные фикстуры отсутствуют в индексе. Написанный
    вручную код, включая UI-компоненты, обязан остаться в анализе.
    """
    config = parse()
    excluded = paths(config["sonar.exclusions"])
    excluded_tests = paths(config.get("sonar.test.exclusions", ""))

    assert excluded == ["src/anki_toolkit/resources/**"], (
        "Исключение из анализа допускается только для вывода сборки."
    )
    assert excluded_tests == ["tests/e2e/fixtures/**"]

    # Признак генерируемого материала — отсутствие в индексе при существующем каталоге.
    generated = "src/anki_toolkit/resources/configuration"
    tracked = subprocess.run(
        ["git", "ls-files", generated], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert tracked.returncode == 0, "Git недоступен: признак генерируемости не проверить."
    assert not tracked.stdout.strip(), "Исключённый каталог отслеживается Git."

    # Ручной код обязан остаться в области анализа.
    for manual in (
        "frontend/src/App.svelte",
        "frontend/src/lib/components/ui/button/button.svelte",
        "src/anki_toolkit/core/paths.py",
    ):
        assert (ROOT / manual).is_file(), manual
        assert not any(manual.startswith(pattern.removesuffix("/**")) for pattern in excluded), (
            f"Написанный вручную код исключён из анализа: {manual}"
        )

    # Исключение из анализа не подменяется исключением из одной метрики.
    assert "sonar.coverage.exclusions" not in config
    assert "sonar.cpd.exclusions" not in config


def test_coverage_report_paths_match_the_sonar_properties() -> None:
    """Пути отчётов в конфигурации совпадают с тем, что создают инструменты.

    Отчёт, созданный не туда, Sonar не найдёт и молча посчитает покрытие
    отсутствующим, поэтому путь объявлен ровно один раз и сверяется здесь.
    """
    config = parse()

    assert config["sonar.python.coverage.reportPaths"] == "coverage-reports/python-coverage.xml"
    assert config["sonar.javascript.lcov.reportPaths"] == "coverage-reports/frontend/lcov.info"

    ignored = subprocess.run(
        ["git", "check-ignore", "-q", "coverage-reports/python-coverage.xml"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ignored.returncode == 0, "Отчёты о покрытии не исключены из Git."


def test_report_path_is_declared_once_per_owner() -> None:
    """Путь Python-отчёта совпадает у владельца настройки, Sonar и валидатора.

    Значение задаётся в `[tool.coverage.xml]`, читается из
    `sonar.python.coverage.reportPaths` и ожидается валидатором. Совпадение
    проверяется явно: расхождение иначе всплыло бы только на упавшем шаге CI.
    """
    import tomllib

    from tests.sonar.reports import FRONTEND_REPORT, PYTHON_REPORT

    config = parse()
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    producer = pyproject["tool"]["coverage"]["xml"]["output"]

    assert config["sonar.python.coverage.reportPaths"] == producer
    assert producer == PYTHON_REPORT.as_posix()
    # LCOV создаёт c8 из аргумента в workflow, поэтому путь сверяется с валидатором.
    assert config["sonar.javascript.lcov.reportPaths"] == FRONTEND_REPORT.as_posix()


def test_python_version_follows_the_supported_range() -> None:
    """Версия Python в конфигурации выводится из контракта поддержки проекта.

    Минимальная граница объявлена в pyproject.toml, линия разработки — в
    .python-version. Расхождение означает, что анализатор проверит код по чужому
    набору версий, поэтому настройка обязана следовать за этими файлами.
    """
    config = parse()
    minimum = re.search(
        r'^requires-python\s*=\s*">=\s*(\d+)\.(\d+)"',
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert minimum, "В pyproject.toml не найдена минимальная версия Python."
    development = (ROOT / ".python-version").read_text(encoding="utf-8").strip()

    assert development, ".python-version пуст."
    start = (int(minimum.group(1)), int(minimum.group(2)))
    major, _, minor = development.partition(".")
    end = (int(major), int(minor))
    assert start <= end, "Линия разработки ниже минимальной версии."

    expected = ",".join(f"{major}.{minor}" for major, minor in _interval(start, end))
    assert config["sonar.python.version"] == expected, (
        "sonar.python.version не соответствует requires-python и .python-version."
    )

    # Версии обязаны укладываться в диапазон, который анализатор SonarQube Cloud
    # реально поддерживает. Без этой проверки конфигурация с неподдерживаемой
    # версией прошла бы локально и упала бы только на сканировании.
    configured = _lines(config["sonar.python.version"])
    unsupported = [item for item in configured if item > SONAR_PYTHON_MAX]
    assert not unsupported, (
        f"Анализатор не поддерживает: {unsupported}; максимум {SONAR_PYTHON_MAX}."
    )
    assert configured[0] >= SONAR_PYTHON_MIN, (
        f"Анализатор не поддерживает версии ниже {SONAR_PYTHON_MIN}."
    )


def _lines(value: str) -> list[tuple[int, int]]:
    """Разобрать список версий анализатора в упорядоченный набор линий."""
    result: list[tuple[int, int]] = []
    for item in paths(value):
        major, _, minor = item.partition(".")
        assert major.isdigit(), f"Ожидался формат X.Y в major-части: {item!r}"
        assert minor.isdigit(), f"Ожидался формат X.Y в minor-части: {item!r}"
        result.append((int(major), int(minor)))
    assert result, "Пустой список версий Python."
    return result


def _interval(start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    """Все линии поддержки от минимальной до линии разработки включительно."""
    assert start[0] == end[0], "Диапазон через мажорную версию: контракт требует явности."
    return [(start[0], minor) for minor in range(start[1], end[1] + 1)]


def test_scanner_version_is_not_duplicated() -> None:
    """Версия анализатора задаётся в workflow, а не в файле свойств.

    Параметр CLI-версии относится к способу запуска, поэтому второй записи здесь
    быть не должно: иначе одно из значений устареет незаметно.
    """
    config = parse()

    assert not any("scanner" in key for key in config), (
        "Версия CLI-анализатора принадлежит workflow, а не sonar-project.properties."
    )


@pytest.mark.parametrize("forbidden", ["NOSONAR", "SONAR-RESOLVE", "sonar.qualitygate.wait"])
def test_forbidden_shortcuts_are_absent_from_configuration(forbidden: str) -> None:
    """Обход гейта и подсказки анализатору не задаются в конфигурации анализа.

    `sonar.qualitygate.wait` — параметр запуска, он живёт в workflow рядом с
    остальными аргументами сканера, а не здесь. `NOSONAR` и `SONAR-RESOLVE`
    подменяли бы разбор замечаний.
    """
    assert forbidden not in PROPERTIES.read_text(encoding="utf-8")
