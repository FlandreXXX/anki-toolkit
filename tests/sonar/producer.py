"""Проверка отчётов в окружении, где они созданы."""

import sys
from pathlib import Path

from coverage import Coverage, CoverageException

from tests.sonar.reports import ReportError, main


def python_statements(path: Path) -> set[int]:
    """Coverage.py учитывает исключения и определяет строки без импорта исходника."""
    analyzer = Coverage(data_file=None)
    try:
        _, statements, _, _ = analyzer.analysis(str(path))
    except CoverageException as error:
        raise ReportError(f"Не удалось проверить измеряемые строки: {path} ({error})") from error
    finally:
        # Закрывает БД анализатора в памяти.
        analyzer.erase()
    return set(statements)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv, python_statements=python_statements))
