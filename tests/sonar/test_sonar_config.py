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
import tomllib

import pytest

from tests.sonar.properties import ROOT, parse_properties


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
    config = parse_properties()

    assert config["sonar.organization"] == "wonderland"
    assert config["sonar.projectKey"] == "FlandreXXX_anki-toolkit"
    # Кодировка обязательна: иначе кириллица в диагностике попадает в отчёт как cp1252.
    assert config["sonar.sourceEncoding"] == "UTF-8"


def test_sources_and_tests_do_not_overlap() -> None:
    """Пересечение областей запрещено сканером: файл не может быть и тем и другим.

    Сканер отказывает с «File ... can't be indexed twice», поэтому дубликат здесь
    означал бы падение анализа, а не спорную классификацию.
    """
    config = parse_properties()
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
    config = parse_properties()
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
    config = parse_properties()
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
    config = parse_properties()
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
        for pattern in (
            "src/anki_toolkit",
            "frontend/src",
            ".github/workflows",
            "frontend/index.html",
            "frontend/vite.config.ts",
        )
        for item in tracked(pattern)
        if not item.startswith("src/anki_toolkit/resources/")
    ]
    assert handwritten, "Git не вернул рукописных файлов поверхности."
    for relative in handwritten:
        assert not matches(relative, excluded), (
            f"Написанный вручную код исключён из анализа: {relative}"
        )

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
    config = parse_properties()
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


def _python_lines(specifier: str, development: str) -> list[str]:
    release = r"(\d+)\.(\d+)(?:\.(\d+))?"
    minimum = re.fullmatch(r">=\s*" + release, specifier.strip())
    assert minimum, f"Неподдерживаемый requires-python: {specifier!r}"
    current = re.fullmatch(release, development)
    assert current, f"Ожидалась версия X.Y или X.Y.Z: {development!r}"
    start = tuple(int(part) for part in minimum.groups(default="0"))
    end = tuple(int(part) for part in current.groups(default="0"))
    assert start <= end, "Версия разработки ниже минимальной поддерживаемой."
    assert start[0] == end[0], "Диапазон анализатора должен оставаться в одной основной версии."
    return [f"{start[0]}.{minor}" for minor in range(start[1], end[1] + 1)]


def test_python_version_follows_the_supported_contract() -> None:
    config = parse_properties()
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    development = (ROOT / ".python-version").read_text(encoding="utf-8").strip()

    assert paths(config["sonar.python.version"]) == _python_lines(
        settings["project"]["requires-python"], development
    )


def test_python_version_uses_patch_before_selecting_minor_lines() -> None:
    assert _python_lines(">=3.13.2", "3.13.2") == ["3.13"]
    with pytest.raises(AssertionError, match="ниже минимальной"):
        _python_lines(">=3.13.2", "3.13.1")


@pytest.mark.parametrize("specifier", [">=3.13,<3.15", ">=3.13.1rc2", "==3.13.*", ">=3.13bogus"])
def test_unhandled_python_specifiers_are_rejected(specifier: str) -> None:
    with pytest.raises(AssertionError, match="Неподдерживаемый requires-python"):
        _python_lines(specifier, "3.15.2")


def test_scanner_version_is_not_duplicated() -> None:
    """Версия анализатора задаётся в workflow, а не в файле свойств.

    Параметр CLI-версии относится к способу запуска, поэтому второй записи здесь
    быть не должно: иначе одно из значений устареет незаметно.
    """
    assert not any("scanner" in key for key in parse_properties()), (
        "Версия CLI-анализатора принадлежит workflow, а не sonar-project.properties."
    )


def test_cpd_and_coverage_exclusions_are_not_used_to_hide_files() -> None:
    """Исключение из анализа не подменяется исключением из одной метрики.

    `sonar.coverage.exclusions` убрал бы файл из покрытия, оставив его в анализе,
    и скрыл бы непокрытый код. Наличие таких ключей проверяется здесь один раз,
    потому что владелец настройки — этот файл.
    """
    config = parse_properties()

    assert "sonar.coverage.exclusions" not in config
    assert "sonar.cpd.exclusions" not in config
