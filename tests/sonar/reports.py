"""Проверка отчётов о покрытии до отправки в SonarQube Cloud.

Проверяются Cobertura от coverage.py с `relative_files = true` и LCOV от c8
с `--all`. Пригодность отчёта определяется по измерениям и дереву проекта.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

# Отчёт о покрытии Python, созданный pytest-cov с relative_files = true.
PYTHON_REPORT = Path("coverage-reports") / "python-coverage.xml"
# Отчёт о покрытии TypeScript, созданный c8 по существующему Node-сценарию.
FRONTEND_REPORT = Path("coverage-reports") / "frontend" / "lcov.info"

# Измеряемые поверхности: производственный пакет и исходники интерфейса. Запись
# отчёта обязана принадлежать своей поверхности, иначе файл из другого каталога
# (например, из тестов) засчитывался бы как покрытый продуктовый код.
PYTHON_SURFACE = Path("src") / "anki_toolkit"
FRONTEND_SURFACE = Path("frontend") / "src"
# Вывод Vite исключён из анализа в sonar-project.properties, поэтому измеряемых
# файлов там нет и в отчёте их быть не должно.
PYTHON_EXCLUDED = PYTHON_SURFACE / "resources"

# Расширения, которые измеряет c8 с настройками по умолчанию: список берётся из
# `@istanbuljs/schema` (`default-extension.js`), а не из общих соображений о
# TypeScript. `.cts` и `.mts` в нём отсутствуют, поэтому c8 их не измеряет и
# требовать их в LCOV нельзя: полный отчёт отвергался бы как неполный. `.svelte`
# тоже нет — компоненты не могут появиться в LCOV и не требуются при проверке.
_FRONTEND_SUFFIXES = frozenset({".js", ".jsx", ".cjs", ".mjs", ".ts", ".tsx"})
_FRONTEND_TEST_DIRS = frozenset({"test", "tests"})
_FRONTEND_TOOL_CONFIG = re.compile(
    r"(?:(?:ava|babel|nyc)\.config\.[cm]?js|jest\.config\.(?:[cm]?js|ts)"
    r"|(?:karma|rollup|webpack)\.config\.js|\.(?:eslint|mocha)rc\.c?js)"
)

_COUNT = re.compile(r"[0-9]+")
_CONDITION = re.compile(r"(\d+)%\s*\((\d+)/(\d+)\)")
# Символы trimEnd в JavaScript, который v8-to-istanbul применяет к исходнику.
_V8_TRAILING_SPACE = (
    "\t\n\v\f\r \xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008"
    "\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)
_RECORD_START = ("SF:",)
_RECORD_DATA = ("DA:", "BRDA:", "LF:", "LH:", "BRF:", "BRH:")


class ReportError(Exception):
    """Отчёт непригоден: анализ с ложным покрытием недопустим."""


@dataclass(frozen=True)
class Summary:
    """Измеренные величины отчёта: то, ради чего он и создаётся."""

    files: int
    lines: int
    covered: int
    branches: int
    covered_branches: int

    @property
    def line_rate(self) -> float:
        return self.covered / self.lines if self.lines else 0.0

    @property
    def branch_rate(self) -> float:
        return self.covered_branches / self.branches if self.branches else 0.0


def _require(path: Path) -> Path:
    """Файл должен существовать и быть непустым.

    Пустой отчёт — типичный результат упавшего шага покрытия: инструмент создал
    файл, но не записал измерений. Sonar примет такой файл и посчитает покрытие
    нулевым, поэтому отказ должен произойти здесь.
    """
    if not path.is_file():
        raise ReportError(f"Отчёт о покрытии не создан: {path}")
    if path.stat().st_size == 0:
        raise ReportError(f"Отчёт о покрытии пуст: {path}")
    return path


def _count(value: str | None, field: str, where: str) -> int:
    """Разобрать обязательное неотрицательное числовое поле.

    `int()` на произвольной строке даёт необработанное исключение, поэтому формат
    проверяется отдельно: непригодный отчёт обязан давать диагностический отказ,
    а не трассировку.
    """
    if value is None:
        raise ReportError(f"Нет обязательного поля {field} ({where}).")
    if not _COUNT.fullmatch(value.strip()):
        raise ReportError(f"Некорректное значение {field}={value!r} ({where}).")
    try:
        return int(value)
    except ValueError as error:
        raise ReportError(f"Слишком большое значение {field} ({where}).") from error


def _relative_path(filename: str) -> Path:
    candidate = Path(filename.replace("\\", "/"))
    if candidate.is_absolute() or PureWindowsPath(filename).anchor:
        raise ReportError(
            f"Абсолютный путь в отчёте: {filename}. Нужен относительный путь от корня проекта."
        )
    if ".." in candidate.parts:
        raise ReportError(f"Путь выходит за корень проекта: {filename}")
    return candidate


def _resolve(filename: str, root: Path, expected: set[str], bases: list[Path]) -> tuple[Path, str]:
    relative = _relative_path(filename)
    candidates = [base / relative for base in bases if (base / relative).exists()]
    if len(candidates) > 1:
        raise ReportError(f"Путь неоднозначен в каталогах <sources>: {filename}")
    if not candidates or not candidates[0].is_file():
        raise ReportError(f"Файл из отчёта не найден в проекте: {filename}")
    candidate = candidates[0]
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ReportError(f"Путь ведёт за пределы корня проекта: {filename}")
    normalized = resolved.relative_to(root).as_posix()
    if normalized != candidate.relative_to(root).as_posix() or normalized not in expected:
        raise ReportError(f"Запись вне измеряемой поверхности: {filename}")
    return resolved, normalized


def _python_bases(coverage: ElementTree.Element, root: Path) -> list[Path]:
    # Sonar ищет filename в каталогах <sources> и использует корень при пустом списке.
    bases: list[Path] = []
    for group in coverage:
        if group.tag == "packages":
            break
        if group.tag != "sources":
            continue
        bases = []
        for source in group.findall("source"):
            directory = (source.text or "").strip()
            if not directory:
                continue
            base = root / _relative_path(directory)
            if not base.is_dir() or not base.resolve().is_relative_to(root):
                raise ReportError(f"Некорректный каталог <sources>: {directory}")
            bases.append(base)
    return bases or [root]


def _source_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", newline="")
    except (OSError, UnicodeDecodeError) as error:
        raise ReportError(f"Файл из отчёта не читается как текст: {path} ({error})") from error


def _relative_surface(root: Path, surface: Path) -> list[Path]:
    """Фактический состав измеряемой поверхности.

    Сравнение идёт по дереву, а не по списку из конфигурации: иначе добавленный
    файл молча выпадал бы из покрытия, а потеря целого каталога оставалась бы
    самосогласованной ошибкой. Отсутствие каталога источников — отказ, а не
    успешная проверка полноты по пустому множеству.
    """
    base = root / surface
    if not base.is_dir():
        raise ReportError(f"Измеряемая поверхность отсутствует: {surface.as_posix()}")
    return [candidate for candidate in base.rglob("*") if candidate.is_file()]


def _python_surface(root: Path) -> set[str]:
    """Файлы пакета, которые обязан описать отчёт coverage.py."""
    return {
        candidate.relative_to(root).as_posix()
        for candidate in _relative_surface(root, PYTHON_SURFACE)
        if candidate.suffix == ".py" and not candidate.is_relative_to(root / PYTHON_EXCLUDED)
    }


def _frontend_surface(root: Path) -> set[str]:
    """Файлы интерфейса, которые обязан описать отчёт c8 с `--all`."""
    expected: set[str] = set()
    base = root / FRONTEND_SURFACE
    for candidate in _relative_surface(root, FRONTEND_SURFACE):
        relative = candidate.relative_to(base)
        if candidate.suffix not in _FRONTEND_SUFFIXES or candidate.name.endswith(".d.ts"):
            continue
        directories = relative.parts[:-1]
        if {"__tests__", "node_modules"}.intersection(directories):
            continue
        if directories[:1] and directories[0] in _FRONTEND_TEST_DIRS | {"coverage"}:
            continue
        if (
            len(directories) >= 3
            and directories[0] == "packages"
            and directories[2] in _FRONTEND_TEST_DIRS
        ):
            continue
        if (
            (not directories and re.fullmatch(r"test(?:-.*)?", candidate.stem))
            or candidate.stem.endswith((".test", "-test"))
            or _FRONTEND_TOOL_CONFIG.fullmatch(candidate.name)
        ):
            continue
        expected.add((FRONTEND_SURFACE / relative).as_posix())
    return expected


def python_summary(
    path: Path = PYTHON_REPORT,
    root: Path | None = None,
    *,
    python_statements: Callable[[Path], set[int]] | None = None,
) -> Summary:
    """Разобрать Cobertura XML и подтвердить его пригодность."""
    path = _require(path)
    root = (root or Path.cwd()).resolve()
    try:
        tree = ElementTree.parse(path)
    except (ElementTree.ParseError, OSError) as error:
        raise ReportError(f"Отчёт о покрытии не разбирается как XML: {error}") from error

    coverage = tree.getroot()
    if coverage.tag != "coverage":
        raise ReportError(f"Ожидался элемент coverage, получен {coverage.tag!r}.")

    classes = coverage.findall("./packages/package/classes/class")
    if not classes:
        raise ReportError("В отчёте нет ни одного класса: измерять нечего.")

    expected = _python_surface(root)
    bases = _python_bases(coverage, root)
    lines = covered = branches = covered_branches = 0
    recorded: set[str] = set()
    for element in classes:
        filename = element.get("filename")
        if not filename:
            raise ReportError("Класс без атрибута filename: пути не разрешить.")
        resolved, normalized = _resolve(filename, root, expected, bases)
        if normalized in recorded:
            raise ReportError(f"Файл описан в отчёте дважды: {filename}")
        limit = len(_source_text(resolved).splitlines())
        numbers: set[int] = set()
        line_data = element.find("lines")
        if line_data is None:
            raise ReportError(f"Нет элемента lines: {filename}")
        recorded.add(normalized)
        for line in line_data.findall("line"):
            number = _count(line.get("number"), "number", filename)
            if number < 1 or number > limit:
                raise ReportError(
                    f"Номер строки вне файла {filename}: {number} при {limit} строках."
                )
            if number in numbers:
                raise ReportError(f"Строка {number} описана в отчёте дважды: {filename}")
            numbers.add(number)
            lines += 1
            if _count(line.get("hits"), "hits", f"{filename}:{number}") > 0:
                covered += 1
            # Условие в Cobertura описано парой «покрыто/всего» в скобках, например
            # "50% (1/2)". Отдельных записей о ветвях формат не содержит.
            condition = line.get("condition-coverage")
            if (line.get("branch") == "true") != (condition is not None):
                raise ReportError(f"Несогласованные данные о ветвях ({filename}:{number}).")
            if condition is None:
                continue
            matched = _CONDITION.fullmatch(condition.strip())
            if not matched:
                raise ReportError(f"Некорректное условие покрытия: {condition!r}")
            done = _count(matched.group(2), "покрыто ветвей", filename)
            total = _count(matched.group(3), "всего ветвей", filename)
            if total < 1 or done > total:
                raise ReportError(f"Невозможное покрытие ветвей: {condition!r}")
            branches += total
            covered_branches += done

        if python_statements is not None and numbers != python_statements(resolved):
            raise ReportError(f"Измеренные строки Cobertura не совпадают с исходником: {filename}")

    if lines == 0:
        raise ReportError("В отчёте нет измеренных строк: покрытие не посчитано.")
    # Сводные атрибуты корня — независимое представление тех же величин: их
    # расхождение означает обрезанный или склеенный отчёт.
    _agree(coverage, "lines-valid", lines, "строк")
    _agree(coverage, "lines-covered", covered, "покрытых строк")
    _agree(coverage, "branches-valid", branches, "ветвей")
    _agree(coverage, "branches-covered", covered_branches, "покрытых ветвей")
    if not covered:
        raise ReportError("Все строки Cobertura с нулевыми попаданиями.")
    if not branches:
        raise ReportError("В Cobertura нет измерений ветвей.")

    missing = expected - recorded
    if missing:
        sample = ", ".join(sorted(missing)[:5])
        raise ReportError(
            f"В отчёте отсутствуют файлы пакета ({len(missing)}): {sample}. "
            "Отчёт не описывает всю измеряемую поверхность."
        )
    return Summary(len(recorded), lines, covered, branches, covered_branches)


def _agree(element: ElementTree.Element, attribute: str, actual: int, what: str) -> None:
    """Сводное значение корня обязано совпадать с подсчитанным по записям."""
    declared = element.get(attribute)
    if _count(declared, attribute, "coverage") != actual:
        raise ReportError(
            f"Сводка {attribute}={declared} не совпадает с записями: {actual} {what}."
        )


def frontend_summary(path: Path = FRONTEND_REPORT, root: Path | None = None) -> Summary:
    """Разобрать LCOV и подтвердить его пригодность.

    Без `--all` c8 пропускает непокрытые файлы, поэтому проверяется полный состав.
    """
    path = _require(path)
    root = (root or Path.cwd()).resolve()

    expected = _frontend_surface(root)
    recorded: set[str] = set()
    lines = covered = branches = covered_branches = 0
    record: _LcovRecord | None = None

    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ReportError(f"Отчёт LCOV не читается как текст: {error}") from error
    for raw in content.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(_RECORD_START):
            if record is not None:
                raise ReportError(
                    f"Запись {record.name} не завершена end_of_record: "
                    "измерения соседних файлов смешались бы."
                )
            name = line[3:].strip()
            if not name:
                raise ReportError("Запись SF: без пути к файлу.")
            resolved, normalized = _resolve(name, root, expected, [root])
            if normalized in recorded:
                raise ReportError(f"Файл описан в отчёте дважды: {name}")
            recorded.add(normalized)
            # v8-to-istanbul выдаёт DA для каждой строки после trimEnd, включая
            # синтетическую DA:1,0 для пустого исходника.
            limit = _source_text(resolved).rstrip(_V8_TRAILING_SPACE).count("\n") + 1
            record = _LcovRecord(name, limit)
            continue
        if line == "end_of_record":
            if record is None:
                raise ReportError("end_of_record без предшествующей записи SF:.")
            totals = record.close()
            lines += totals[0]
            covered += totals[1]
            branches += totals[2]
            covered_branches += totals[3]
            record = None
            continue
        if not line.startswith(_RECORD_DATA):
            # FN/FNDA/TN и прочие служебные записи измерений не описывают.
            continue
        if record is None:
            raise ReportError(f"Запись {line.split(':', 1)[0]}: вне записи SF:.")
        record.accept(line)

    if record is not None:
        raise ReportError(f"Запись {record.name} не завершена end_of_record.")
    if not recorded:
        raise ReportError("В LCOV нет ни одного файла: измерять нечего.")
    if not covered:
        raise ReportError("Все строки LCOV с нулевыми попаданиями: сценарий не исполнял код.")

    missing = expected - recorded
    if missing:
        sample = ", ".join(sorted(missing)[:5])
        raise ReportError(
            f"В LCOV отсутствуют файлы проекта ({len(missing)}), покрытие завышено: {sample}. "
            "Нужен запуск c8 с --all по всему frontend/src."
        )
    return Summary(len(recorded), lines, covered, branches, covered_branches)


class _LcovRecord:
    """Одна запись LCOV между `SF:` и `end_of_record`.

    Сводки `LF`/`LH`/`BRF`/`BRH` c8 пишет рядом с данными, поэтому они сверяются с
    подсчитанным: расхождение означает обрезанную или склеенную запись. Наличие
    измерений обязательно даже для файла с нулевым покрытием — c8 в этом случае
    пишет хотя бы одну строку и одну ветвь, а пустая запись заменила бы измерение
    исполняемого файла.
    """

    def __init__(self, name: str, limit: int) -> None:
        self.name = name
        self.limit = limit
        self.numbers: set[int] = set()
        self.covered: set[int] = set()
        self.branches: set[tuple[int, int, int]] = set()
        self.covered_branches = 0
        self.declared: dict[str, int] = {}

    def accept(self, line: str) -> None:
        code, _, payload = line.partition(":")
        if code == "DA":
            fields = payload.split(",")
            if len(fields) < 2:
                raise ReportError(f"Некорректная запись DA: {line}")
            number = self._number(fields[0])
            if number in self.numbers:
                raise ReportError(f"Строка {number} описана в отчёте дважды: {self.name}")
            self.numbers.add(number)
            if _count(fields[1], "попадания", f"{self.name}:{number}") > 0:
                self.covered.add(number)
        elif code == "BRDA":
            fields = payload.split(",")
            if len(fields) != 4:
                raise ReportError(f"Некорректная запись BRDA: {line}")
            number = self._number(fields[0])
            where = f"{self.name}:{number}"
            block = _count(fields[1], "блок ветви", where)
            branch = _count(fields[2], "ветвь", where)
            if number not in self.numbers:
                # Ветвь принадлежит строке файла; ссылка на неизмеренную строку
                # означает, что запись собрана из другого отчёта.
                raise ReportError(f"Ветвь на неизмеренной строке {number}: {line} ({self.name}).")
            identity = number, block, branch
            if identity in self.branches:
                raise ReportError(f"Ветвь {identity} описана в отчёте дважды: {self.name}")
            self.branches.add(identity)
            taken = fields[3].strip()
            if taken != "-" and _count(taken, "попадания ветви", where) > 0:
                self.covered_branches += 1
        elif code in {"LF", "LH", "BRF", "BRH"}:
            if code in self.declared:
                raise ReportError(f"Сводка {code} объявлена дважды: {self.name}")
            self.declared[code] = _count(payload, "итог", self.name)
        else:
            raise ReportError(f"Неизвестная запись LCOV: {line} ({self.name}).")

    def close(self) -> tuple[int, int, int, int]:
        """Проверить запись и вернуть её вклад в общую сводку."""
        if not self.numbers:
            raise ReportError(f"Запись {self.name} не содержит измеренных строк.")
        if not self.branches:
            raise ReportError(f"Запись {self.name} не содержит измерений ветвей.")
        if len(self.numbers) != self.limit:
            raise ReportError(f"Измерены не все строки LCOV: {self.name}")
        expected = {
            "LF": len(self.numbers),
            "LH": len(self.covered),
            "BRF": len(self.branches),
            "BRH": self.covered_branches,
        }
        for code, actual in expected.items():
            if code not in self.declared:
                raise ReportError(f"Нет обязательного поля {code} ({self.name}).")
            value = self.declared[code]
            if actual != value:
                detail = f"Сводка {code}={value} не совпадает с записями: {actual}"
                raise ReportError(f"{detail} ({self.name}).")
        return len(self.numbers), len(self.covered), len(self.branches), self.covered_branches

    def _number(self, value: str) -> int:
        number = _count(value, "номер строки", self.name)
        if number < 1 or number > self.limit:
            raise ReportError(
                f"Номер строки вне файла {self.name}: {number} при {self.limit} строках."
            )
        return number


def verify(
    root: Path | None = None, *, python_statements: Callable[[Path], set[int]] | None = None
) -> tuple[Summary, Summary]:
    """Проверить оба отчёта. Используется шагом CI перед публикацией и сканированием."""
    root = (root or Path.cwd()).resolve()
    return (
        python_summary(root / PYTHON_REPORT, root, python_statements=python_statements),
        frontend_summary(root / FRONTEND_REPORT, root),
    )


def main(argv: list[str], *, python_statements: Callable[[Path], set[int]] | None = None) -> int:
    """Напечатать сводку и вернуть код выхода для шага CI."""
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path.cwd()
    try:
        python, frontend = verify(root, python_statements=python_statements)
    except ReportError as error:
        print(f"Отчёт о покрытии непригоден: {error}", file=sys.stderr)
        return 1
    print(
        f"Python: файлов {python.files}, строк {python.covered}/{python.lines} "
        f"({python.line_rate:.2%}), ветвей {python.covered_branches}/{python.branches} "
        f"({python.branch_rate:.2%})"
    )
    print(
        f"TypeScript: файлов {frontend.files}, строк {frontend.covered}/{frontend.lines} "
        f"({frontend.line_rate:.2%}), ветвей {frontend.covered_branches}/{frontend.branches} "
        f"({frontend.branch_rate:.2%})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
