"""Каноническая конфигурация SonarQube Cloud и её согласованность с проектом.

Проверки описывают наблюдаемые свойства конфигурации: ключи привязаны к
подтверждённой организации, области анализа не пересекаются, исключения ограничены
генерируемым и локальным, версия Python следует действующему контракту поддержки.

Ожидания не выводятся из самой проверяемой настройки: иначе потеря целого каталога
оставалась бы самосогласованной ошибкой. Границы поверхностей берутся из
фактического дерева и из независимых владельцев — `requires-python`,
`.python-version`, Git-индекса.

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

# Минимальная версия Python, которую разбирает анализатор SonarQube Cloud.
# Верхняя граница намеренно не задана: она принадлежит внешнему контракту и
# меняется без участия проекта; следить за ней должен владелец конфигурации, а не
# закреплённое в тесте число, которое устаревает молча.
SONAR_PYTHON_MIN = (3, 0)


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


def tracked(pattern: str) -> list[str]:
    """Файлы Git под шаблоном: независимый владелец фактического состава дерева.

    Разделитель `-z` обязателен: без него Git цитирует имена с не-ASCII, а
    разбиение по пробелам рвёт имя с пробелом на два пути.
    """
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", pattern],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, "Git недоступен: состав дерева не проверить."
    return [item for item in result.stdout.split("\0") if item]


def test_keys_belong_to_the_confirmed_project() -> None:
    """Ключи привязаны к проверенной организации и проекту, а не к отображаемому имени.

    Значения подтверждены публичным API SonarQube Cloud: организация `wonderland`,
    публичный проект с GitHub binding на этот репозиторий.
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
            assert source != test, f"Область совпадает сама с собой: {source!r}"
            assert not source.startswith(f"{test}/"), (
                f"Исходники вложены в тесты: {source!r} внутри {test!r}"
            )
            assert not test.startswith(f"{source}/"), (
                f"Тесты вложены в исходники: {test!r} внутри {source!r}"
            )

    # Заявленные поверхности действительно существуют: опечатка в пути иначе
    # превратилась бы в молчаливо пустую область анализа.
    for surface in sources + tests:
        assert (ROOT / surface).exists(), f"Область анализа отсутствует: {surface}"


def within(relative: str, declared: list[str]) -> bool:
    """Попадает ли файл в одну из перечисленных областей."""
    return any(relative == item or relative.startswith(f"{item}/") for item in declared)


def _glob(pattern: str) -> re.Pattern[str]:
    """Перевести шаблон Sonar (`**`, `*`, `?`) в регулярное выражение.

    `**/` означает ноль или более каталогов, поэтому слэш входит в необязательную
    группу: иначе `tests/**/x.py` требовал бы два слэша и не совпадал бы с
    `tests/x.py`, а исключение, которое Sonar применил бы, проверка бы пропустила.
    """
    parts: list[str] = []
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(parts))


def matches(relative: str, patterns: list[str]) -> bool:
    """Попадает ли файл под один из шаблонов исключений."""
    return any(_glob(pattern).fullmatch(relative) for pattern in patterns)


@pytest.mark.parametrize(
    ("relative", "pattern", "expected"),
    [
        # `**/` означает ноль или более каталогов, а не два слэша подряд.
        ("tests/x.py", "tests/**/x.py", True),
        ("tests/a/b/x.py", "tests/**/x.py", True),
        ("tests/other/y.py", "tests/**/x.py", False),
        # `*` и `?` не переходят через границу каталога.
        ("tests/a/x.py", "tests/*/x.py", True),
        ("tests/a/b/x.py", "tests/*/x.py", False),
        ("tests/ab.py", "tests/?.py", False),
        # Хвостовой `**` покрывает и сам каталог, и вложенность.
        ("tests/e2e/fixtures/word.json", "tests/e2e/fixtures/**", True),
        ("tests/e2e/fixtures/a/word.json", "tests/e2e/fixtures/**", True),
        # Шаблон по расширению обязан задевать тесты в любом каталоге.
        ("tests/__init__.py", "**/*.py", True),
    ],
)
def test_exclusion_glob_semantics(relative: str, pattern: str, expected: bool) -> None:
    """Шаблоны исключений разбираются по правилам Sonar, а не по подобию.

    Иначе проверка исключений пропускает шаблон, который Sonar применит: разница
    между `**` и `**/` оставалась бы невидимой до первого такого исключения.
    """
    assert matches(relative, [pattern]) is expected


def covered(relative: str) -> bool:
    """Попадает ли файл в одну из объявленных областей."""
    config = parse()
    return within(relative, paths(config["sonar.sources"]) + paths(config["sonar.tests"]))


def test_tracked_names_survive_spaces_and_quoting() -> None:
    """Имена файлов из Git берутся целиком, включая пробелы и не-ASCII.

    Разбиение по пробелам рвёт такое имя на два пути, а без `-z` Git ещё и
    цитирует не-ASCII. Оба дефекта делают проверку поверхностей ложно-красной.
    """
    names = tracked("docs")

    assert names, "Git не вернул отслеживаемых файлов: проверять нечего."
    for name in names:
        assert (ROOT / name).exists(), f"Имя из Git не является путём проекта: {name!r}"
        assert "\\" not in name or name.startswith("docs"), f"Имя осталось экранированным: {name!r}"


def test_product_and_test_surfaces_are_complete() -> None:
    """Ни один отслеживаемый файл поверхности не выпадает из анализа.

    Ожидание берётся из фактического дерева, а не из списка текущих файлов:
    добавленный файл обязан попасть в область, а перенос законного файла внутри
    той же поверхности не ломает проверку.
    """
    extensions = (".py", ".ts", ".js", ".tsx", ".jsx", ".svelte", ".html", ".yml", ".yaml")
    config = parse()
    product = paths(config["sonar.sources"])
    surface_tests = paths(config["sonar.tests"])
    candidates = [
        item
        for pattern in ("src/anki_toolkit", "frontend/src", ".github/workflows")
        for item in tracked(pattern)
        if item.endswith(extensions)
    ]

    assert candidates, "Git не вернул файлов поверхности: проверять нечего."
    for relative in candidates:
        # Генерируемый вывод сборки исключается отдельно и проверяется ниже.
        if relative.startswith("src/anki_toolkit/resources/"):
            continue
        assert within(relative, product), f"Файл вне области исходников: {relative}"

    # Сборочная конфигурация интерфейса: сознательно вне LCOV, но внутри анализа.
    for entry in ("frontend/index.html", "frontend/vite.config.ts"):
        assert (ROOT / entry).is_file(), f"Файл проекта отсутствует: {entry}"
        assert within(entry, product), f"Файл вне области исходников: {entry}"

    # Тестовая поверхность не подменяется продуктовой: классификация проверяется
    # независимо от объявления, поэтому перестановка `sonar.sources` и
    # `sonar.tests` обязана ломать проверку.
    for relative in tracked("tests"):
        if not relative.endswith(extensions):
            continue
        assert not relative.startswith(("src/", "frontend/src/")), (
            f"Тестовый файл в продуктовой поверхности: {relative}"
        )
        assert within(relative, surface_tests), f"Тест вне области тестов: {relative}"
        assert not within(relative, product), f"Тест попал в область исходников: {relative}"


def test_exclusions_are_limited_to_generated_and_local_material() -> None:
    """Исключается только генерируемое и локальное, а не неудобный код.

    Признак генерируемости проверяется независимо: такой каталог не отслеживается
    Git. Исключение рукописного кода обнаруживается на фактическом дереве, поэтому
    проверка не зависит от текущего списка компонентов.
    """
    config = parse()
    excluded = paths(config["sonar.exclusions"])
    excluded_tests = paths(config.get("sonar.test.exclusions", ""))

    assert excluded, "Исключения не заданы: проверка исключений ничего не значит."
    assert excluded_tests, "Исключения тестовой поверхности не заданы."

    for pattern in excluded:
        base = pattern.removesuffix("/**").rstrip("/")
        generated = subprocess.run(
            ["git", "ls-files", "--", base],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert generated.returncode == 0, "Git недоступен: признак генерируемости не проверить."
        assert not generated.stdout.strip(), f"Исключённый каталог отслеживается Git: {base}"

    # Рукописный код поверхности обязан остаться в анализе: проверяется на составе
    # дерева, а не на конкретных именах компонентов.
    handwritten = [
        item
        for pattern in ("src/anki_toolkit", "frontend/src")
        for item in tracked(pattern)
        if item.endswith((".py", ".ts", ".svelte"))
    ]
    assert handwritten, "Git не вернул рукописных файлов поверхности."
    for relative in handwritten:
        assert not any(
            relative == pattern.removesuffix("/**")
            or relative.startswith(pattern.removesuffix("/**") + "/")
            for pattern in excluded
        ), f"Написанный вручную код исключён из анализа: {relative}"

    # Исключение из анализа не подменяется исключением из одной метрики.
    assert "sonar.coverage.exclusions" not in config
    assert "sonar.cpd.exclusions" not in config

    # Исключения тестовой поверхности так же не могут задеть рукописные тесты:
    # `**/*.py` проходил проверку наличия и убирал из анализа все тесты Python.
    # Сравнение идёт по отслеживаемым файлам: исключаемое здесь генерируемое и
    # локальное в Git отсутствует, поэтому под шаблон попадать не должно.
    tracked_tests = [
        item for item in tracked("tests") if item.endswith((".py", ".mjs", ".js", ".ts"))
    ]
    assert tracked_tests, "Git не вернул рукописных тестов: проверять нечего."
    for relative in tracked_tests:
        assert not matches(relative, excluded_tests), (
            f"Написанный вручную тест исключён из анализа: {relative}"
        )


def test_coverage_report_paths_belong_to_the_configured_surface() -> None:
    """Пути отчётов объявлены, лежат вне Git и вне области анализа.

    Совпадение значений с производителем проверяется отдельно; здесь — то, что
    отчёт не попадёт в собственную область сканирования и не отслеживается Git.
    """
    config = parse()
    reports = [
        config["sonar.python.coverage.reportPaths"],
        config["sonar.javascript.lcov.reportPaths"],
    ]

    for report in reports:
        assert report, "Путь отчёта не задан."
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", report],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert ignored.returncode == 0, f"Отчёт о покрытии не исключён из Git: {report}"
        assert not covered(report), f"Отчёт попал в область анализа: {report}"


def test_python_version_follows_the_supported_contract() -> None:
    """Версия Python в конфигурации следует контракту поддержки проекта.

    Минимальная граница объявлена в pyproject.toml, линия разработки — в
    `.python-version`, где допускается полная версия `X.Y.Z`. Патч-часть настройкой
    анализатора игнорируется: формат значения — `X.Y` через запятую.
    """
    config = parse()
    minimum = re.search(
        r'^requires-python\s*=\s*">=\s*(\d+)\.(\d+)',
        (ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert minimum, "В pyproject.toml не найдена минимальная версия Python."

    development = re.fullmatch(
        r"(\d+)\.(\d+)(?:\.\d+)?",
        (ROOT / ".python-version").read_text(encoding="utf-8").strip(),
    )
    assert development, ".python-version не содержит версии вида X.Y или X.Y.Z."

    start = (int(minimum.group(1)), int(minimum.group(2)))
    end = (int(development.group(1)), int(development.group(2)))
    assert start <= end, "Линия разработки ниже минимальной версии."

    configured = _lines(config["sonar.python.version"])
    expected = [(start[0], minor) for minor in range(start[1], end[1] + 1)]
    assert configured == expected, (
        "sonar.python.version не соответствует requires-python и .python-version."
    )
    assert configured[0] >= SONAR_PYTHON_MIN, (
        f"Анализатор не поддерживает версии ниже {SONAR_PYTHON_MIN}."
    )


def _lines(value: str) -> list[tuple[int, int]]:
    """Разобрать список версий анализатора в упорядоченный набор линий."""
    result: list[tuple[int, int]] = []
    for item in paths(value):
        matched = re.fullmatch(r"(\d+)\.(\d+)", item.strip())
        assert matched, f"Ожидался формат X.Y: {item!r}"
        result.append((int(matched.group(1)), int(matched.group(2))))
    assert result, "Пустой список версий Python."
    return result


def test_scanner_version_is_not_duplicated() -> None:
    """Версия анализатора задаётся в workflow, а не в файле свойств.

    Параметр CLI-версии относится к способу запуска, поэтому второй записи здесь
    быть не должно: иначе одно из значений устареет незаметно.
    """
    assert not any("scanner" in key for key in parse()), (
        "Версия CLI-анализатора принадлежит workflow, а не sonar-project.properties."
    )


def test_cpd_and_coverage_exclusions_are_not_used_to_hide_files() -> None:
    """Исключение из анализа не подменяется исключением из одной метрики.

    `sonar.coverage.exclusions` убрал бы файл из покрытия, оставив его в анализе,
    и скрыл бы непокрытый код. Наличие таких ключей проверяется здесь один раз,
    потому что владелец настройки — этот файл.
    """
    config = parse()

    assert "sonar.coverage.exclusions" not in config
    assert "sonar.cpd.exclusions" not in config


@pytest.mark.parametrize(
    "key", ["sonar.python.coverage.reportPaths", "sonar.javascript.lcov.reportPaths"]
)
def test_report_paths_are_declared_exactly_once(key: str) -> None:
    """Путь отчёта задаётся ровно в одном месте конфигурации."""
    assert list(parse()).count(key) == 1
