"""Проверка отчётов о покрытии до отправки в SonarQube Cloud.

Отчёт, который scanner не смог прочитать, не роняет анализ: Sonar просто сообщает
об отсутствии покрытия, а Quality Gate получает ложное «всё чисто». Поэтому оба
отчёта проверяются до сканирования, а несоответствие роняет прогон с понятной
причиной. Проверяется именно то, что испортилось бы незаметно: наличие файла,
формат, непустота, разрешимость путей к файлам проекта и присутствие измерений.

Модуль не зависит от pytest и Sonar: его вызывают и тесты, и шаг CI.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path

# Отчёт о покрытии Python, созданный pytest-cov с relative_files = true.
PYTHON_REPORT = Path("coverage-reports") / "python-coverage.xml"
# Отчёт о покрытии TypeScript, созданный c8 по существующему Node-сценарию.
FRONTEND_REPORT = Path("coverage-reports") / "frontend" / "lcov.info"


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


def _resolve(filename: str, root: Path) -> Path:
    """Путь из отчёта разрешается относительно корня проекта.

    Абсолютный путь рабочей копии в отчёте означает, что относительный режим
    coverage не включён: на другой машине такой путь не совпадёт ни с одним
    файлом проекта, и покрытие пропадёт молча.
    """
    candidate = Path(filename)
    if candidate.is_absolute():
        raise ReportError(
            f"Абсолютный путь в отчёте: {filename}. Нужен относительный путь от корня проекта."
        )
    resolved = (root / candidate).resolve()
    if not resolved.is_file():
        raise ReportError(f"Файл из отчёта не найден в проекте: {filename}")
    return resolved


def python_summary(path: Path = PYTHON_REPORT, root: Path | None = None) -> Summary:
    """Разобрать Cobertura XML и подтвердить его пригодность."""
    path = _require(path)
    root = root or Path.cwd()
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
    for element in classes:
        filename = element.get("filename")
        if not filename:
            raise ReportError("Класс без атрибута filename: пути не разрешить.")
        _resolve(filename, root)
        for line in element.findall("./lines/line"):
            lines += 1
            if int(line.get("hits", "0")) > 0:
                covered += 1
            # Условие в Cobertura описано парой «покрыто/всего» в скобках, например
            # "50% (1/2)". Отдельных записей о ветвях формат не содержит.
            condition = line.get("condition-coverage")
            if condition:
                inside = condition.partition("(")[2].partition(")")[0]
                done, _, total = inside.partition("/")
                if not (done.isdigit() and total.isdigit()):
                    raise ReportError(f"Некорректное условие покрытия: {condition}")
                branches += int(total)
                covered_branches += int(done)

    if lines == 0:
        raise ReportError("В отчёте нет измеренных строк: покрытие не посчитано.")
    return Summary(len(classes), lines, covered, branches, covered_branches)


def frontend_summary(path: Path = FRONTEND_REPORT, root: Path | None = None) -> Summary:
    """Разобрать LCOV и подтвердить его пригодность.

    c8 без `--all` описывает только исполненные файлы, поэтому непокрытый
    производственный код исчезает из отчёта и покрытие выглядит лучше реального.
    Отчёт такого вида проходит любые проверки измерений: файлов больше нуля, строки
    и ветви есть, попадания есть. Поэтому охват проверяется сравнением с фактическим
    составом исходников: производственный TypeScript/JavaScript, который сканер
    анализирует, обязан присутствовать в отчёте, даже с нулевым покрытием.
    """
    path = _require(path)
    root = root or Path.cwd()

    files: set[str] = set()
    lines = covered = branches = covered_branches = 0
    current: str | None = None
    executed = False

    for raw in path.read_text(encoding="utf-8").splitlines():
        record = raw.strip()
        if record.startswith("SF:"):
            current = record[3:]
            if not current:
                raise ReportError("Запись SF: без пути к файлу.")
            _resolve(current, root)
            if current in files:
                raise ReportError(f"Файл описан в отчёте дважды: {current}")
            files.add(current)
        elif record.startswith("DA:"):
            if current is None:
                raise ReportError("Запись DA: до первого SF:.")
            fields = record[3:].split(",")
            if len(fields) < 2 or not fields[0].isdigit() or not fields[1].isdigit():
                raise ReportError(f"Некорректная запись DA: {record}")
            lines += 1
            if int(fields[1]) > 0:
                covered += 1
                executed = True
        elif record.startswith("BRDA:"):
            fields = record[5:].split(",")
            if len(fields) < 4:
                raise ReportError(f"Некорректная запись BRDA: {record}")
            branches += 1
            # Ветвь без попаданий помечается нулём или прочерком.
            if fields[3] not in {"-", "0"}:
                covered_branches += 1
        elif record == "end_of_record":
            # Записи после закрытия файла не должны приписываться предыдущему.
            current = None

    if not files:
        raise ReportError("В LCOV нет ни одного файла: измерять нечего.")
    if lines == 0:
        raise ReportError("В LCOV нет измеренных строк: покрытие не посчитано.")
    if branches == 0:
        raise ReportError("В LCOV нет ветвей: условия Quality Gate считались бы только по строкам.")
    if not executed:
        raise ReportError("Все строки LCOV с нулевыми попаданиями: сценарий не исполнял код.")

    missing = _analyzed_but_absent(files, root)
    if missing:
        sample = ", ".join(sorted(missing)[:5])
        raise ReportError(
            f"В LCOV отсутствуют файлы проекта ({len(missing)}), покрытие завышено: {sample}. "
            "Нужен запуск c8 с --all по всему frontend/src."
        )
    return Summary(len(files), lines, covered, branches, covered_branches)


# Расширения, которые разбирает анализатор JavaScript/TypeScript в SonarQube Cloud.
# c8 покрывает то же семейство; `.svelte` не входит ни в один из списков.
_COVERED_SUFFIXES = frozenset({".js", ".jsx", ".cjs", ".mjs", ".ts", ".tsx", ".cts", ".mts"})
# Каталог производственного кода интерфейса: единственная поверхность, которую
# измеряет существующий Node-сценарий.
_FRONTEND_SOURCE = Path("frontend") / "src"


def _analyzed_but_absent(recorded: set[str], root: Path) -> set[str]:
    """Файлы производственного кода, отсутствующие в отчёте.

    Сравнение идёт по фактическому дереву, а не по списку в конфигурации: иначе
    добавленный файл молча выпадал бы из покрытия. Пути приводятся к одному виду,
    потому что LCOV пишется с разделителями той ОС, где снималось покрытие.
    """
    normalized = {item.replace("\\", "/") for item in recorded}
    missing: set[str] = set()
    source = root / _FRONTEND_SOURCE
    if not source.is_dir():
        return missing
    for candidate in source.rglob("*"):
        if not candidate.is_file() or candidate.suffix not in _COVERED_SUFFIXES:
            continue
        relative = candidate.relative_to(root).as_posix()
        if relative not in normalized:
            missing.add(relative)
    return missing


def verify(root: Path | None = None) -> tuple[Summary, Summary]:
    """Проверить оба отчёта. Используется шагом CI перед сканированием."""
    root = root or Path.cwd()
    python = python_summary(root / PYTHON_REPORT, root)
    frontend = frontend_summary(root / FRONTEND_REPORT, root)
    return python, frontend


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
