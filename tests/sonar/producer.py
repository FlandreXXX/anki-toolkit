"""Проверка отчётов в окружении, где они созданы."""

import sys
from pathlib import Path

from coverage import Coverage, CoverageException

from tests.sonar.reports import ReportError, main


def check_empty_python(path: Path) -> None:
    """Coverage.py учитывает исключения и определяет строки без импорта исходника."""
    analyzer = Coverage(data_file=None)
    try:
        _, statements, _, _ = analyzer.analysis(str(path))
    except CoverageException as error:
        raise ReportError(f"Не удалось проверить измеряемые строки: {path} ({error})") from error
    finally:
        # Закрывает БД анализатора в памяти.
        analyzer.erase()
    if statements:
        raise ReportError(f"Потеряны измерения строк файла: {path}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv, check_empty_python=check_empty_python))
