"""Проверка отчётов о покрытии до отправки в SonarQube Cloud.

Отчёт, который сканер не смог прочитать, не роняет анализ: Sonar сообщает об
отсутствии покрытия, а Quality Gate получает ложное «всё чисто». Поэтому отчёты
проверяются дважды — при производстве, до публикации артефакта, и после его
получения сканированием. Проверяется пригодность измерений для конкретного
дерева проекта: принадлежность записей измеряемой поверхности, существование
файлов, корректность числовых полей, границы записей и полнота охвата.

Проверяется именно то, что создают закреплённые инструменты: Cobertura от
coverage.py с `relative_files = true` и LCOV от c8 с `--all`. Отчёт другой формы
считается непригодным, а не разбирается «на всякий случай»: принять отчёт,
которого сканер не поймёт, хуже, чем отказать.

Модуль не зависит от pytest и Sonar: его вызывают и тесты, и шаги CI.
"""

from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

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
# Каталоги и файлы, которые c8 исключает собственными настройками по умолчанию:
# собственные тесты и объявления типов не измеряются, поэтому их отсутствие в
# отчёте — норма, а не пропуск. Шаблоны повторяют `@istanbuljs/schema`:
# `test{,-*}.{ext}` и `**/*{.,-}test.{ext}` — это две независимые формы имени,
# и объединять их в одну нельзя. Совмещённый шаблон убирал из ожиданий
# `ab-test-result.ts`, который c8 измеряет, и проверка полноты принимала
# неполный отчёт.
_FRONTEND_TEST_DIRS = frozenset({"test", "tests", "__tests__"})
_FRONTEND_TEST_FILE = re.compile(r"(?:test(?:-.+)?|.*[.-]test)\.(?:js|cjs|mjs|ts|tsx|jsx)")

_COUNT = re.compile(r"\d+")
_CONDITION = re.compile(r"(\d+)%\s*\((\d+)/(\d+)\)")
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
    return int(value)


def _resolve(filename: str, root: Path, surface: Path) -> Path:
    """Путь из отчёта разрешается от корня проекта и внутри ожидаемой поверхности.

    Абсолютный путь рабочей копии означает, что относительный режим не включён:
    на другой машине он не совпадёт ни с одним файлом проекта. Выход за корень
    через `..` или симлинк на внешний файл даёт формально существующий путь,
    который этому дереву не принадлежит.
    """
    candidate = Path(filename)
    if candidate.is_absolute():
        raise ReportError(
            f"Абсолютный путь в отчёте: {filename}. Нужен относительный путь от корня проекта."
        )
    if ".." in candidate.parts:
        raise ReportError(f"Путь выходит за корень проекта: {filename}")
    resolved = (root / candidate).resolve()
    if not resolved.is_file():
        raise ReportError(f"Файл из отчёта не найден в проекте: {filename}")
    if not resolved.is_relative_to(root):
        raise ReportError(f"Путь ведёт за пределы корня проекта: {filename}")
    if not resolved.is_relative_to((root / surface).resolve()):
        raise ReportError(f"Запись вне измеряемой поверхности {surface.as_posix()}: {filename}")
    return resolved


def _line_count(path: Path) -> int:
    """Фактическое число строк файла: граница допустимых номеров в отчёте.

    Пустой источник — не то же самое, что ноль допустимых строк: `v8-to-istanbul`
    обрезает хвостовые пробелы и создаёт для пустого файла синтетическую первую
    строку, поэтому c8 пишет `DA:1,0`. Отказ на таком отчёте отвергал бы законный
    вывод закреплённого инструмента.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ReportError(f"Файл из отчёта не читается как текст: {path} ({error})") from error
    if not text.strip():
        return 1
    return len(text.splitlines())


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
    for candidate in _relative_surface(root, FRONTEND_SURFACE):
        relative = candidate.relative_to(root)
        if candidate.suffix not in _FRONTEND_SUFFIXES or candidate.name.endswith(".d.ts"):
            continue
        if _FRONTEND_TEST_DIRS.intersection(relative.parts) or _FRONTEND_TEST_FILE.fullmatch(
            candidate.name
        ):
            continue
        expected.add(relative.as_posix())
    return expected


def python_summary(path: Path = PYTHON_REPORT, root: Path | None = None) -> Summary:
    """Разобрать Cobertura XML и подтвердить его пригодность."""
    path = _require(path)
    root = (root or Path.cwd()).resolve()
    try:
        tree = ElementTree.parse(path)
    except ElementTree.ParseError as error:
        raise ReportError(f"Отчёт о покрытии не разбирается как XML: {error}") from error

    coverage = tree.getroot()
    if coverage.tag != "coverage":
        raise ReportError(f"Ожидался элемент coverage, получен {coverage.tag!r}.")

    classes = coverage.findall("./packages/package/classes/class")
    if not classes:
        raise ReportError("В отчёте нет ни одного класса: измерять нечего.")

    lines = covered = branches = covered_branches = 0
    recorded: dict[str, str] = {}
    for element in classes:
        filename = element.get("filename")
        if not filename:
            raise ReportError("Класс без атрибута filename: пути не разрешить.")
        resolved = _resolve(filename, root, PYTHON_SURFACE)
        normalized = resolved.relative_to(root).as_posix()
        if normalized in recorded:
            raise ReportError(f"Файл описан в отчёте дважды: {filename}")
        recorded[normalized] = filename
        limit = _line_count(resolved)
        numbers: set[int] = set()
        for line in element.findall("./lines/line"):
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
            if condition is None:
                continue
            matched = _CONDITION.fullmatch(condition.strip())
            if not matched:
                raise ReportError(f"Некорректное условие покрытия: {condition!r}")
            done, total = int(matched.group(2)), int(matched.group(3))
            if total < 1 or done > total:
                raise ReportError(f"Невозможное покрытие ветвей: {condition!r}")
            branches += total
            covered_branches += done

    if lines == 0:
        raise ReportError("В отчёте нет измеренных строк: покрытие не посчитано.")
    # Сводные атрибуты корня — независимое представление тех же величин: их
    # расхождение означает обрезанный или склеенный отчёт.
    _agree(coverage, "lines-valid", lines, "строк")
    _agree(coverage, "lines-covered", covered, "покрытых строк")
    _agree(coverage, "branches-valid", branches, "ветвей")
    _agree(coverage, "branches-covered", covered_branches, "покрытых ветвей")

    missing = _python_surface(root) - set(recorded)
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
    if declared is None:
        return
    if _count(declared, attribute, "coverage") != actual:
        raise ReportError(
            f"Сводка {attribute}={declared} не совпадает с записями: {actual} {what}."
        )


def frontend_summary(path: Path = FRONTEND_REPORT, root: Path | None = None) -> Summary:
    """Разобрать LCOV и подтвердить его пригодность.

    c8 без `--all` описывает только исполненные файлы, поэтому непокрытый
    производственный код исчезает из отчёта. Такой отчёт проходит любые проверки
    измерений: файлов больше нуля, строки и ветви есть, попадания есть. Поэтому
    охват проверяется сравнением с фактическим составом исходников, а пустая
    запись `SF:` не заменяет измерение файла: c8 всегда пишет хотя бы одну строку
    и хотя бы одну ветвь даже для файла без исполняемых строк.
    """
    path = _require(path)
    root = (root or Path.cwd()).resolve()

    recorded: dict[str, str] = {}
    lines = covered = branches = covered_branches = 0
    executed = False
    record: _LcovRecord | None = None

    for raw in path.read_text(encoding="utf-8").splitlines():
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
            resolved = _resolve(name, root, FRONTEND_SURFACE)
            normalized = resolved.relative_to(root).as_posix()
            if normalized in recorded:
                raise ReportError(f"Файл описан в отчёте дважды: {name}")
            if resolved.suffix not in _FRONTEND_SUFFIXES or resolved.name.endswith(".d.ts"):
                raise ReportError(f"Файл не измеряется c8: {name}")
            recorded[normalized] = name
            record = _LcovRecord(name, _line_count(resolved))
            continue
        if line == "end_of_record":
            if record is None:
                raise ReportError("end_of_record без предшествующей записи SF:.")
            totals = record.close()
            lines += totals[0]
            covered += totals[1]
            branches += totals[2]
            covered_branches += totals[3]
            executed = executed or totals[1] > 0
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
    if lines == 0:
        raise ReportError("В LCOV нет измеренных строк: покрытие не посчитано.")
    if not executed:
        raise ReportError("Все строки LCOV с нулевыми попаданиями: сценарий не исполнял код.")

    missing = _frontend_surface(root) - set(recorded)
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
        self.branches = 0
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
            _count(fields[1], "блок ветви", f"{self.name}:{number}")
            _count(fields[2], "ветвь", f"{self.name}:{number}")
            if number not in self.numbers:
                # Ветвь принадлежит строке файла; ссылка на неизмеренную строку
                # означает, что запись собрана из другого отчёта.
                raise ReportError(f"Ветвь на неизмеренной строке {number}: {line} ({self.name}).")
            taken = fields[3].strip()
            # Ветвь без попаданий помечается прочерком; произвольная строка здесь
            # засчитала бы покрытую ветвь, которой не измеряли.
            if taken != "-":
                _count(taken, "попадания ветви", f"{self.name}:{number}")
            self.branches += 1
            if taken not in {"-", "0"}:
                self.covered_branches += 1
        elif code in {"LF", "LH", "BRF", "BRH"}:
            self.declared[code] = _count(payload, "итог", self.name)
        else:
            raise ReportError(f"Неизвестная запись LCOV: {line} ({self.name}).")

    def close(self) -> tuple[int, int, int, int]:
        """Проверить запись и вернуть её вклад в общую сводку."""
        if not self.numbers:
            raise ReportError(f"Запись {self.name} не содержит измеренных строк.")
        if self.branches == 0:
            raise ReportError(f"Запись {self.name} не содержит измерений ветвей.")
        expected = {
            "LF": len(self.numbers),
            "LH": len(self.covered),
            "BRF": self.branches,
            "BRH": self.covered_branches,
        }
        for code, value in self.declared.items():
            if expected[code] != value:
                detail = f"Сводка {code}={value} не совпадает с записями: {expected[code]}"
                raise ReportError(f"{detail} ({self.name}).")
        return len(self.numbers), len(self.covered), self.branches, self.covered_branches

    def _number(self, value: str) -> int:
        number = _count(value, "номер строки", self.name)
        if number < 1 or number > self.limit:
            raise ReportError(
                f"Номер строки вне файла {self.name}: {number} при {self.limit} строках."
            )
        return number


def verify(root: Path | None = None) -> tuple[Summary, Summary]:
    """Проверить оба отчёта. Используется шагом CI перед публикацией и сканированием."""
    root = (root or Path.cwd()).resolve()
    return (
        python_summary(root / PYTHON_REPORT, root),
        frontend_summary(root / FRONTEND_REPORT, root),
    )


def main(argv: list[str]) -> int:
    """Напечатать сводку и вернуть код выхода для шага CI."""
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path.cwd()
    try:
        python, frontend = verify(root)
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
