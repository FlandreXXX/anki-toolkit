"""Негативные сценарии валидатора отчётов о покрытии.

Валидатор существует ради одного свойства: отсутствующий, пустой или испорченный
отчёт не должен приводить к анализу с ложным покрытием. Sonar такой отчёт не
роняет — он просто сообщает об отсутствии покрытия, и Quality Gate остаётся
зелёным. Поэтому проверяется именно отказ: каждый сценарий здесь описывает
реальный способ испортить отчёт, а не выдуманную порчу.

Ожидания заданы независимо от реализации: используется минимальный рукописный
отчёт, а не результат того же инструмента, который создаёт настоящие файлы.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.sonar.reports import (
    FRONTEND_REPORT,
    PYTHON_REPORT,
    ReportError,
    Summary,
    frontend_summary,
    python_summary,
)

# Минимальный корректный проект: один исходный файл, на который ссылаются отчёты.
SOURCE = "src/example.py"

COBERTURA = """<?xml version="1.0" ?>
<coverage version="7.0" timestamp="0" lines-valid="2" lines-covered="1" line-rate="0.5">
  <sources><source></source></sources>
  <packages>
    <package name="pkg">
      <classes>
        <class name="example.py" filename="{filename}">
          <lines>
            <line number="1" hits="1"/>
            <line number="2" hits="0"/>
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
"""

LCOV = """TN:
SF:{filename}
FN:1,first
FNDA:1,first
DA:1,1
DA:2,0
BRDA:2,0,0,1
BRDA:2,0,1,0
BRF:2
BRH:1
LF:2
LH:1
end_of_record
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """Проект с одним исходным файлом и каталогом отчётов."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "example.py").write_text("x = 1\n", encoding="utf-8")
    return tmp_path


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_valid_reports_are_accepted(project: Path) -> None:
    """Корректные отчёты принимаются и дают ожидаемые измерения.

    Это утвердительный контроль: без него негативные сценарии ниже не доказывали
    бы, что отказ вызван именно дефектом отчёта.
    """
    python = python_summary(
        write(project / PYTHON_REPORT, COBERTURA.format(filename=SOURCE)), project
    )
    frontend = frontend_summary(
        write(project / FRONTEND_REPORT, LCOV.format(filename=SOURCE)), project
    )

    assert isinstance(python, Summary)
    assert (python.files, python.lines, python.covered) == (1, 2, 1)
    assert (frontend.files, frontend.lines, frontend.covered) == (1, 2, 1)
    assert (frontend.branches, frontend.covered_branches) == (2, 1)


@pytest.mark.parametrize("missing", [PYTHON_REPORT, FRONTEND_REPORT])
def test_missing_report_fails(project: Path, missing: Path) -> None:
    """Отсутствующий отчёт — отказ: иначе анализ пройдёт без покрытия.

    Это типичный результат упавшего шага покрытия или неверного пути артефакта.
    """
    summary = python_summary if missing == PYTHON_REPORT else frontend_summary

    with pytest.raises(ReportError, match="не создан"):
        summary(project / missing, project)


@pytest.mark.parametrize("empty", [PYTHON_REPORT, FRONTEND_REPORT])
def test_empty_report_fails(project: Path, empty: Path) -> None:
    """Пустой файл — отказ: инструмент создал отчёт, но не записал измерений."""
    path = write(project / empty, "")
    summary = python_summary if empty == PYTHON_REPORT else frontend_summary

    with pytest.raises(ReportError, match="пуст"):
        summary(path, project)


def test_absolute_paths_are_rejected(project: Path) -> None:
    """Абсолютный путь рабочей копии не переносится и не сопоставим в Sonar.

    Такой отчёт означает выключенный `relative_files`: на другой машине покрытие
    исчезло бы целиком, не вызвав ошибки.
    """
    absolute = (project / SOURCE).resolve().as_posix()
    path = write(project / PYTHON_REPORT, COBERTURA.format(filename=absolute))

    with pytest.raises(ReportError, match="Абсолютный путь"):
        python_summary(path, project)


def test_path_outside_the_project_is_rejected(project: Path) -> None:
    """Путь к отсутствующему файлу проекта — отказ, а не пропуск записи.

    Sonar отбрасывает неразрешимые записи молча, поэтому расхождение путей
    обязано обнаруживаться здесь.
    """
    path = write(project / FRONTEND_REPORT, LCOV.format(filename="frontend/src/missing.ts"))

    with pytest.raises(ReportError, match="не найден в проекте"):
        frontend_summary(path, project)


def test_malformed_xml_is_rejected(project: Path) -> None:
    """Обрезанный или повреждённый XML не должен давать пустую сводку."""
    path = write(project / PYTHON_REPORT, "<coverage><packages>")

    with pytest.raises(ReportError, match="не разбирается"):
        python_summary(path, project)


def test_xml_without_classes_is_rejected(project: Path) -> None:
    """Формально корректный XML без единого файла измерять нечего."""
    path = write(
        project / PYTHON_REPORT,
        '<coverage version="7.0"><packages><package name="p">'
        "<classes/></package></packages></coverage>",
    )

    with pytest.raises(ReportError, match="ни одного класса"):
        python_summary(path, project)


def test_xml_without_measured_lines_is_rejected(project: Path) -> None:
    """Класс без строк покрытия не подтверждает измерение."""
    path = write(
        project / PYTHON_REPORT,
        f'<coverage version="7.0"><packages><package name="p"><classes>'
        f'<class name="e" filename="{SOURCE}"><lines/></class>'
        f"</classes></package></packages></coverage>",
    )

    with pytest.raises(ReportError, match="нет измеренных строк"):
        python_summary(path, project)


def test_lcov_without_branches_is_rejected(project: Path) -> None:
    """LCOV без ветвей завышал бы покрытие условий Quality Gate.

    c8 без `--all` и без данных о ветвях описывает только исполненные строки;
    такой отчёт выглядит корректным, но условия гейта посчитались бы неверно.
    """
    path = write(
        project / FRONTEND_REPORT,
        f"TN:\nSF:{SOURCE}\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n",
    )

    with pytest.raises(ReportError, match="нет ветвей"):
        frontend_summary(path, project)


def test_lcov_without_executed_lines_is_rejected(project: Path) -> None:
    """Отчёт, где ни одна строка не исполнялась, означает сбой сценария.

    Такой файл описывает ноль выполненного кода: сценарий не запускался или
    покрытие записано не от того процесса.
    """
    path = write(
        project / FRONTEND_REPORT,
        f"TN:\nSF:{SOURCE}\nDA:1,0\nDA:2,0\nBRDA:2,0,0,0\nBRF:1\nBRH:0\nLF:2\nLH:0\nend_of_record\n",
    )

    with pytest.raises(ReportError, match="с нулевыми попаданиями"):
        frontend_summary(path, project)


def test_lcov_duplicate_file_is_rejected(project: Path) -> None:
    """Один файл дважды в отчёте — признак смешения несовместимых данных."""
    record = f"TN:\nSF:{SOURCE}\nDA:1,1\nBRDA:1,0,0,1\nend_of_record\n"
    path = write(project / FRONTEND_REPORT, record + record)

    with pytest.raises(ReportError, match="дважды"):
        frontend_summary(path, project)


def test_lcov_without_files_is_rejected(project: Path) -> None:
    """Пустой по смыслу LCOV (без записей SF) измерять нечего."""
    path = write(project / FRONTEND_REPORT, "TN:\nLF:0\nLH:0\n")

    with pytest.raises(ReportError, match="ни одного файла"):
        frontend_summary(path, project)


def test_lcov_without_all_fails(project: Path) -> None:
    """Отчёт, описывающий только исполненные файлы, обязан быть отвергнут.

    Такой отчёт получается, если c8 запущен без `--all`: непокрытый код в него не
    попадает, и покрытие выглядит лучше реального. Он проходит проверки измерений
    (файл есть, строки есть, попадания есть), поэтому охват сверяется с фактическим
    составом исходников.
    """
    # Два производственных файла, из которых отчёт описывает только один.
    (project / "frontend" / "src").mkdir(parents=True)
    (project / "frontend" / "src" / "used.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (project / "frontend" / "src" / "unused.ts").write_text(
        "export const b = 2;\n", encoding="utf-8"
    )
    path = write(
        project / FRONTEND_REPORT,
        "TN:\nSF:frontend/src/used.ts\nDA:1,1\nBRDA:1,0,0,1\nend_of_record\n",
    )

    with pytest.raises(ReportError, match=r"отсутствуют файлы проекта \(1\)"):
        frontend_summary(path, project)


def test_lcov_with_every_analyzed_file_is_accepted(project: Path) -> None:
    """Полный отчёт принимается, даже если часть файлов не покрыта.

    Утвердительный контроль к предыдущей проверке: нулевое покрытие файла не
    является дефектом отчёта, отсутствие файла — является.
    """
    (project / "frontend" / "src").mkdir(parents=True)
    (project / "frontend" / "src" / "used.ts").write_text("export const a = 1;\n", encoding="utf-8")
    (project / "frontend" / "src" / "unused.ts").write_text(
        "export const b = 2;\n", encoding="utf-8"
    )
    # `.svelte` не анализируется ни анализатором, ни c8, поэтому не требуется.
    (project / "frontend" / "src" / "Panel.svelte").write_text("<div/>\n", encoding="utf-8")
    path = write(
        project / FRONTEND_REPORT,
        "TN:\n"
        "SF:frontend/src/used.ts\nDA:1,1\nBRDA:1,0,0,1\nend_of_record\n"
        "SF:frontend/src/unused.ts\nDA:1,0\nBRDA:1,0,0,0\nend_of_record\n",
    )

    summary = frontend_summary(path, project)

    assert summary.files == 2
    assert summary.covered == 1


def test_malformed_lcov_record_is_rejected(project: Path) -> None:
    """Испорченная запись DA не должна молча выпадать из подсчёта."""
    path = write(project / FRONTEND_REPORT, f"TN:\nSF:{SOURCE}\nDA:abc\n")

    with pytest.raises(ReportError, match="Некорректная запись DA"):
        frontend_summary(path, project)


def test_cpd_and_coverage_exclusions_are_not_used_to_hide_files() -> None:
    """Исключение из анализа не подменяется исключением из одной метрики.

    Проверяется набор объявленных ключей: `sonar.coverage.exclusions` убрал бы
    файл из покрытия, оставив его в анализе, и скрыл бы непокрытый код.
    """
    from tests.sonar.test_sonar_config import parse

    config = parse()

    assert "sonar.coverage.exclusions" not in config
    assert "sonar.cpd.exclusions" not in config
