"""Пригодность отчётов о покрытии: утвердительные и отрицательные сценарии.

Тестовые отчёты описывают небольшое дерево проекта в форматах Cobertura и LCOV.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.sonar.producer import python_statements
from tests.sonar.reports import (
    FRONTEND_REPORT,
    PYTHON_REPORT,
    ReportError,
    Summary,
    frontend_summary,
    python_summary,
)

# Пути внутри измеряемых поверхностей: пакет Python и исходники интерфейса.
PYTHON_SOURCE = "src/anki_toolkit/example.py"
FRONTEND_SOURCE = "frontend/src/example.ts"

COBERTURA = """<?xml version="1.0" ?>
<coverage version="7.0" timestamp="0" lines-valid="2" lines-covered="1"
          branches-valid="2" branches-covered="1" line-rate="0.5" branch-rate="0.5">
  <sources><source></source></sources>
  <packages>
    <package name="src.anki_toolkit" line-rate="0.5" branch-rate="0.5">
      <classes>
        <class name="example.py" filename="{filename}" line-rate="0.5" branch-rate="0.5">
          <lines>
            <line number="1" hits="1"/>
            <line number="2" hits="0" branch="true" condition-coverage="50% (1/2)"/>
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
"""

LCOV = """TN:
SF:{filename}
FN:1,example
FNDA:1,example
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
    """Проект с одним файлом пакета и одним файлом интерфейса."""
    write(tmp_path / PYTHON_SOURCE, "value = 1\nother = 2\n")
    write(tmp_path / FRONTEND_SOURCE, "export const one = 1;\nexport const two = 2;\n")
    return tmp_path


def write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def python_report(project: Path, content: str) -> Path:
    return write(project / PYTHON_REPORT, content)


def frontend_report(project: Path, content: str) -> Path:
    return write(project / FRONTEND_REPORT, content)


def test_usable_reports_are_accepted(project: Path) -> None:
    """Корректные отчёты принимаются и дают ожидаемые измерения.

    Это утвердительный контроль: без него отрицательные сценарии ниже не
    доказывали бы, что отказ вызван именно дефектом отчёта.
    """
    python = python_summary(
        python_report(project, COBERTURA.format(filename=PYTHON_SOURCE)), project
    )
    frontend = frontend_summary(
        frontend_report(project, LCOV.format(filename=FRONTEND_SOURCE)), project
    )

    assert isinstance(python, Summary)
    assert (python.files, python.lines, python.covered) == (1, 2, 1)
    assert (python.branches, python.covered_branches) == (2, 1)
    assert (frontend.files, frontend.lines, frontend.covered) == (1, 2, 1)
    assert (frontend.branches, frontend.covered_branches) == (2, 1)


@pytest.mark.parametrize(
    "without_statements",
    [
        "",
        "# Комментарий\n",
        '"""Строка документации."""\n',
        "if TYPE_CHECKING:\n    import x\n",
        "def unused():  # pragma: no cover\n    return 1\n",
    ],
)
def test_uncovered_file_is_accepted(project: Path, without_statements: str) -> None:
    """Исполненные строки и измерения ветвей требуются от отчёта целиком."""
    write(project / "src/anki_toolkit/unused.py", "unused = 1\n")
    write(project / "src/anki_toolkit/empty.py", without_statements)
    document = (
        COBERTURA.format(filename=PYTHON_SOURCE)
        .replace("50% (1/2)", "0% (0/2)")
        .replace('branches-covered="1"', 'branches-covered="0"')
        .replace('lines-valid="2"', 'lines-valid="3"')
        .replace(
            "</classes>",
            '<class filename="src/anki_toolkit/unused.py"><lines>'
            '<line number="1" hits="0"/></lines></class>'
            '<class filename="src/anki_toolkit/empty.py"><lines/></class></classes>',
        )
    )

    summary = python_summary(
        python_report(project, document), project, python_statements=python_statements
    )

    assert summary == Summary(3, 3, 1, 2, 0)


@pytest.mark.parametrize("entries", ["", '<line number="1" hits="0"/>'])
def test_missing_measurements_in_one_python_file_are_rejected(project: Path, entries: str) -> None:
    filename = "src/anki_toolkit/lost.py"
    write(project / filename, "value = 1\nother = 2\n")
    document = COBERTURA.format(filename=PYTHON_SOURCE).replace(
        "</classes>", f'<class filename="{filename}"><lines>{entries}</lines></class></classes>'
    )
    if entries:
        document = document.replace('lines-valid="2"', 'lines-valid="3"')
    path = python_report(project, document)

    with pytest.raises(ReportError, match=r"Измеренные строки Cobertura не совпадают.*lost\.py"):
        python_summary(path, project, python_statements=python_statements)


@pytest.mark.parametrize(
    ("edits", "reason"),
    [
        (
            [('hits="1"', 'hits="0"'), ('lines-covered="1"', 'lines-covered="0"')],
            "нулевыми попаданиями",
        ),
        (
            [
                (' branch="true" condition-coverage="50% (1/2)"', ""),
                (
                    'branches-valid="2" branches-covered="1"',
                    'branches-valid="0" branches-covered="0"',
                ),
            ],
            "нет измерений ветвей",
        ),
        ([('lines-valid="2"', "")], "Нет обязательного поля lines-valid"),
        ([(' branch="true"', "")], "Несогласованные данные о ветвях"),
    ],
)
def test_python_report_requires_usable_measurements(
    project: Path, edits: list[tuple[str, str]], reason: str
) -> None:
    document = COBERTURA.format(filename=PYTHON_SOURCE)
    for old, new in edits:
        document = document.replace(old, new)

    path = python_report(project, document)
    with pytest.raises(ReportError, match=reason):
        python_summary(path, project)


def test_cobertura_filenames_are_relative_to_sources(project: Path) -> None:
    document = COBERTURA.format(filename="example.py").replace(
        "<source></source>", "<source>src/anki_toolkit</source>"
    )
    assert python_summary(python_report(project, document), project).files == 1

    document = document.replace('filename="example.py"', f'filename="{PYTHON_SOURCE}"')
    path = python_report(project, document)
    with pytest.raises(ReportError, match="не найден в проекте"):
        python_summary(path, project)


def test_cobertura_ambiguous_sources_are_rejected(project: Path) -> None:
    write(project / "example.py", "value = 1\nother = 2\n")
    document = COBERTURA.format(filename="example.py").replace(
        "<source></source>", "<source>.</source><source>src/anki_toolkit</source>"
    )

    path = python_report(project, document)
    with pytest.raises(ReportError, match="Путь неоднозначен"):
        python_summary(path, project)


@pytest.mark.parametrize("missing", [PYTHON_REPORT, FRONTEND_REPORT])
def test_missing_report_fails(project: Path, missing: Path) -> None:
    """Отсутствующий отчёт — отказ: иначе анализ пройдёт без покрытия."""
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


def test_unparsable_report_fails(project: Path) -> None:
    """Обрезанный XML не должен давать пустую сводку."""
    path = python_report(project, "<coverage><packages>")

    with pytest.raises(ReportError, match="не разбирается"):
        python_summary(path, project)


def test_report_of_another_format_fails(project: Path) -> None:
    """Отчёт чужой формы — отказ, а не попытка разобрать его наугад."""
    path = python_report(project, '<?xml version="1.0"?><report><file/></report>')

    with pytest.raises(ReportError, match="Ожидался элемент coverage"):
        python_summary(path, project)


@pytest.mark.parametrize(
    ("surface", "document"),
    [
        (
            PYTHON_SOURCE,
            '<coverage version="7.0"><packages><package name="p">'
            "<classes/></package></packages></coverage>",
        ),
        (FRONTEND_SOURCE, "TN:\n"),
    ],
)
def test_report_without_measurements_fails(project: Path, surface: str, document: str) -> None:
    """Формально корректный отчёт без единого файла измерять нечего."""
    if surface == PYTHON_SOURCE:
        path = python_report(project, document)
        with pytest.raises(ReportError, match="ни одного класса"):
            python_summary(path, project)
    else:
        path = frontend_report(project, document)
        with pytest.raises(ReportError, match="ни одного файла"):
            frontend_summary(path, project)


def test_class_without_lines_fails(project: Path) -> None:
    """Класс без измеренных строк не подтверждает измерение."""
    document = (
        f'<coverage version="7.0"><packages><package name="p"><classes>'
        f'<class name="e" filename="{PYTHON_SOURCE}"><lines/></class>'
        f"</classes></package></packages></coverage>"
    )
    path = python_report(project, document)

    with pytest.raises(ReportError, match="нет измеренных строк"):
        python_summary(path, project)


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        (
            LCOV.format(filename=FRONTEND_SOURCE).replace("BRDA:2,0,0,1\nBRDA:2,0,1,0\n", ""),
            "ветвей",
        ),
        (
            LCOV.format(filename=FRONTEND_SOURCE)
            .replace("DA:1,1", "DA:1,0")
            .replace("LH:1", "LH:0")
            .replace("BRDA:2,0,0,1", "BRDA:2,0,0,0")
            .replace("BRH:1", "BRH:0"),
            "нулевыми попаданиями",
        ),
    ],
)
def test_report_without_required_measurements_fails(
    project: Path, document: str, reason: str
) -> None:
    """Без ветвей или без исполненных строк отчёт не описывает измерение.

    LCOV без ветвей завышал бы покрытие условий Quality Gate, а отчёт, где ни одна
    строка не исполнялась, означает сбой сценария, а не реальный ноль.
    """
    path = frontend_report(project, document)

    with pytest.raises(ReportError, match=reason):
        frontend_summary(path, project)


def test_absolute_paths_are_rejected(project: Path) -> None:
    """Абсолютный путь рабочей копии не переносится и не сопоставим в Sonar."""
    absolute = (project / PYTHON_SOURCE).resolve().as_posix()
    path = python_report(project, COBERTURA.format(filename=absolute))

    with pytest.raises(ReportError, match="Абсолютный путь"):
        python_summary(path, project)


def test_path_escaping_the_root_is_rejected(project: Path, tmp_path: Path) -> None:
    """`..` за корень проекта ведёт к существующему файлу, но не к файлу проекта."""
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    write(outside / "example.ts", "export const x = 1;\n")
    relative = Path("..") / outside.name / "example.ts"
    path = frontend_report(project, LCOV.format(filename=relative.as_posix()))

    with pytest.raises(ReportError, match=r"за корень проекта|не принадлежит"):
        frontend_summary(path, project)


def test_missing_file_is_rejected(project: Path) -> None:
    """Ссылка на несуществующий файл — отказ, а не пропуск записи.

    Sonar отбрасывает неразрешимые записи молча, поэтому расхождение путей
    обязано обнаруживаться здесь.
    """
    path = frontend_report(project, LCOV.format(filename="frontend/src/missing.ts"))

    with pytest.raises(ReportError, match="не найден в проекте"):
        frontend_summary(path, project)


@pytest.mark.parametrize(
    ("surface", "filename", "writer"),
    [
        (PYTHON_SOURCE, "tests/example.py", "python"),
        (FRONTEND_SOURCE, "tests/example.ts", "frontend"),
    ],
)
def test_record_outside_the_measured_surface_is_rejected(
    project: Path, surface: str, filename: str, writer: str
) -> None:
    """Тестовый файл не может быть засчитан как покрытый продуктовый код."""
    write(project / filename, "value = 1\n")
    if writer == "python":
        path = python_report(project, COBERTURA.format(filename=filename))
        with pytest.raises(ReportError, match="вне измеряемой поверхности"):
            python_summary(path, project)
    else:
        path = frontend_report(project, LCOV.format(filename=filename))
        with pytest.raises(ReportError, match="вне измеряемой поверхности"):
            frontend_summary(path, project)


def test_duplicate_file_is_rejected(project: Path) -> None:
    """Один файл дважды — признак смешения несовместимых данных."""
    record = LCOV.format(filename=FRONTEND_SOURCE)
    path = frontend_report(project, record + record)

    with pytest.raises(ReportError, match="дважды"):
        frontend_summary(path, project)


def test_existing_unmeasured_python_resource_is_rejected(project: Path) -> None:
    filename = "src/anki_toolkit/resources/asset.py"
    write(project / filename, "value = 1\nother = 2\n")
    document = COBERTURA.format(filename=PYTHON_SOURCE).replace(
        "</classes>", f'<class filename="{filename}"><lines/></class></classes>'
    )

    path = python_report(project, document)
    with pytest.raises(ReportError, match="вне измеряемой поверхности"):
        python_summary(path, project)


def test_incomplete_frontend_coverage_is_rejected(project: Path) -> None:
    """Отчёт, описывающий только исполненные файлы, обязан быть отвергнут.

    Так выглядит запуск c8 без `--all`: непокрытый код не попадает в отчёт, и
    покрытие лучше реального. Проверки измерений такой отчёт проходит.
    """
    write(project / "frontend" / "src" / "unused.ts", "export const unused = 2;\n")
    path = frontend_report(project, LCOV.format(filename=FRONTEND_SOURCE))

    with pytest.raises(ReportError, match=r"отсутствуют файлы проекта \(1\)"):
        frontend_summary(path, project)


def test_incomplete_python_coverage_is_rejected(project: Path) -> None:
    """Пропуск файла пакета в Cobertura так же завышает покрытие."""
    write(project / "src" / "anki_toolkit" / "unused.py", "unused = 1\n")
    path = python_report(project, COBERTURA.format(filename=PYTHON_SOURCE))

    with pytest.raises(ReportError, match=r"отсутствуют файлы пакета \(1\)"):
        python_summary(path, project)


def test_missing_surface_is_not_a_passing_check(tmp_path: Path) -> None:
    """Отсутствие каталога исходников не означает успешную проверку полноты."""
    write(tmp_path / "src" / "anki_toolkit" / "example.py", "value = 1\n")
    path = frontend_report(tmp_path, LCOV.format(filename=FRONTEND_SOURCE))

    with pytest.raises(ReportError, match=r"поверхность отсутствует|не найден в проекте"):
        frontend_summary(path, tmp_path)


@pytest.mark.parametrize(
    ("field", "value"),
    [("hits", "abc"), ("hits", "-1"), ("number", "x")],
)
def test_invalid_numeric_python_fields_fail_clearly(project: Path, field: str, value: str) -> None:
    """Испорченное число — диагностический отказ, а не необработанное исключение."""
    document = COBERTURA.format(filename=PYTHON_SOURCE).replace(
        f'{field}="1"', f'{field}="{value}"'
    )
    path = python_report(project, document)

    with pytest.raises(ReportError, match=r"Некорректное|Нет обязательного поля"):
        python_summary(path, project)


def test_line_outside_the_file_fails(project: Path) -> None:
    """Номер строки за концом файла описывает код, которого нет."""
    document = COBERTURA.format(filename=PYTHON_SOURCE).replace('number="2"', 'number="9"')
    path = python_report(project, document)

    with pytest.raises(ReportError, match="Номер строки вне файла"):
        python_summary(path, project)


def test_summary_disagreeing_with_records_fails(project: Path) -> None:
    """Сводка корня — независимое представление тех же величин."""
    document = COBERTURA.format(filename=PYTHON_SOURCE).replace(
        'lines-covered="1"', 'lines-covered="2"'
    )
    path = python_report(project, document)

    with pytest.raises(ReportError, match="не совпадает с записями"):
        python_summary(path, project)


def test_impossible_branch_counts_fail(project: Path) -> None:
    """Покрытых ветвей не может быть больше, чем всего."""
    document = COBERTURA.format(filename=PYTHON_SOURCE).replace(
        'condition-coverage="50% (1/2)"', 'condition-coverage="50% (3/2)"'
    )
    path = python_report(project, document)

    with pytest.raises(ReportError, match="Невозможное покрытие ветвей"):
        python_summary(path, project)


def test_malformed_condition_coverage_fails(project: Path) -> None:
    """Строка вместо пары «покрыто/всего» не описывает ветвление."""
    document = COBERTURA.format(filename=PYTHON_SOURCE).replace(
        'condition-coverage="50% (1/2)"', 'condition-coverage="half"'
    )
    path = python_report(project, document)

    with pytest.raises(ReportError, match="Некорректное условие покрытия"):
        python_summary(path, project)


def test_malformed_lcov_record_fails(project: Path) -> None:
    """Испорченная запись DA не должна молча выпадать из подсчёта."""
    path = frontend_report(project, f"TN:\nSF:{FRONTEND_SOURCE}\nDA:abc\nend_of_record\n")

    with pytest.raises(ReportError, match="Некорректная запись DA"):
        frontend_summary(path, project)


def test_record_before_sf_fails(project: Path) -> None:
    """Запись до первого SF: не принадлежит ни одному файлу."""
    path = frontend_report(project, "TN:\nDA:1,1\nBRDA:1,0,0,1\n")

    with pytest.raises(ReportError, match="вне записи SF"):
        frontend_summary(path, project)


def test_unterminated_record_fails(project: Path) -> None:
    """Незакрытая запись смешала бы измерения соседних файлов."""
    path = frontend_report(project, f"TN:\nSF:{FRONTEND_SOURCE}\nDA:1,1\nBRDA:1,0,0,1\n")

    with pytest.raises(ReportError, match="не завершена end_of_record"):
        frontend_summary(path, project)


@pytest.mark.parametrize("taken", ["-", "00"])
def test_branch_without_hits_is_not_covered(project: Path, taken: str) -> None:
    document = (
        LCOV.format(filename=FRONTEND_SOURCE)
        .replace("BRDA:2,0,0,1", f"BRDA:2,0,0,{taken}")
        .replace("BRH:1", "BRH:0")
    )
    summary = frontend_summary(frontend_report(project, document), project)

    assert (summary.branches, summary.covered_branches) == (2, 0)


def test_branch_on_unmeasured_line_fails(project: Path) -> None:
    """Ветвь на строке, которой нет в измерениях, — признак чужой записи."""
    write(
        project / FRONTEND_SOURCE,
        "export const one = 1;\nexport const two = 2;\nexport const three = 3;\n",
    )
    document = LCOV.format(filename=FRONTEND_SOURCE).replace("BRDA:2,0,0,1", "BRDA:3,0,0,1")
    path = frontend_report(project, document)

    with pytest.raises(ReportError, match="неизмеренной строке"):
        frontend_summary(path, project)


def test_invalid_lcov_counter_fails(project: Path) -> None:
    """Произвольная строка в счётчике попаданий не является измерением."""
    document = LCOV.format(filename=FRONTEND_SOURCE).replace("BRDA:2,0,1,0", "BRDA:2,0,1,many")
    path = frontend_report(project, document)

    with pytest.raises(ReportError, match="Некорректное значение"):
        frontend_summary(path, project)


def test_lcov_summary_disagreeing_with_records_fails(project: Path) -> None:
    """Сводки LF/LH/BRF/BRH сверяются с подсчитанным по записям."""
    document = LCOV.format(filename=FRONTEND_SOURCE).replace("LH:1", "LH:2")
    path = frontend_report(project, document)

    with pytest.raises(ReportError, match="не совпадает с записями"):
        frontend_summary(path, project)


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("BRF:2", "BRDA:2,0,1,0\nBRF:3", "Ветвь .* дважды"),
        ("BRH:1", "BRH:1\nBRH:1", "Сводка BRH объявлена дважды"),
        ("BRH:1\n", "", "Нет обязательного поля BRH"),
    ],
)
def test_lcov_fields_have_one_record(project: Path, old: str, new: str, reason: str) -> None:
    document = LCOV.format(filename=FRONTEND_SOURCE).replace(old, new)

    path = frontend_report(project, document)
    with pytest.raises(ReportError, match=reason):
        frontend_summary(path, project)


def test_declaration_file_is_not_measured(project: Path) -> None:
    """Объявления типов c8 не измеряет: их отсутствие в отчёте — норма."""
    write(project / "frontend" / "src" / "types.d.ts", "export type A = number;\n")
    document = LCOV.format(filename=FRONTEND_SOURCE)

    summary = frontend_summary(frontend_report(project, document), project)

    assert summary.files == 1


@pytest.mark.parametrize(
    "name",
    ["example.test.ts", "example-test.ts", "test.ts", "test-unit.ts", "test/example.ts"],
)
def test_test_files_are_not_required_in_the_report(project: Path, name: str) -> None:
    """Тестовые файлы c8 исключает по умолчанию, поэтому их нет в ожиданиях.

    Шаблоны `**/*{.,-}test.{ext}` и `test{,-*}.{ext}` из `@istanbuljs/schema`
    убирают эти имена из отчёта. Если ожидание строится только по расширению,
    законный отчёт отвергается как неполный.
    """
    path = write(project / "frontend" / "src" / name, "export const testOnly = 1;\n" * 2)

    summary = frontend_summary(
        frontend_report(project, LCOV.format(filename=FRONTEND_SOURCE)), project
    )

    assert summary.files == 1
    extra = LCOV.format(filename=FRONTEND_SOURCE) + LCOV.format(
        filename=path.relative_to(project).as_posix()
    )
    path = frontend_report(project, extra)
    with pytest.raises(ReportError, match="вне измеряемой поверхности"):
        frontend_summary(path, project)


@pytest.mark.parametrize(
    "name",
    [
        "ab-test-result.ts",
        "nested/tests/example.ts",
        "nested/test-unit.ts",
        "nested/example.spec.ts",
    ],
)
def test_name_containing_test_is_still_required(project: Path, name: str) -> None:
    """Шаблоны c8 для test{,-*} и каталога tests относятся к корню --src."""
    write(project / "frontend" / "src" / name, "export const ab = 1;\n")
    report = frontend_report(project, LCOV.format(filename=FRONTEND_SOURCE))

    with pytest.raises(ReportError, match=r"отсутствуют файлы проекта \(1\)"):
        frontend_summary(report, project)


def test_empty_source_file_is_accepted(project: Path) -> None:
    """Пустой файл получает у c8 синтетическую первую строку — это не дефект.

    `v8-to-istanbul` обрезает хвостовые пробелы и строит для пустого источника
    одну строку, поэтому в LCOV появляется `DA:1,0`. Сравнение номера с числом
    строк файла (ноль) отвергало бы законный вывод закреплённого инструмента.
    """
    write(project / "frontend" / "src" / "empty.ts", "")
    document = LCOV.format(filename=FRONTEND_SOURCE) + (
        "TN:\nSF:frontend/src/empty.ts\nDA:1,0\nBRDA:1,0,0,0\n"
        "BRF:1\nBRH:0\nLF:1\nLH:0\nend_of_record\n"
    )

    summary = frontend_summary(frontend_report(project, document), project)

    assert (summary.files, summary.lines, summary.covered) == (2, 3, 1)


def test_lcov_requires_every_line_before_trailing_whitespace(project: Path) -> None:
    write(project / FRONTEND_SOURCE, "export const one = 1;\n\nexport const three = 3;\n  \n")
    document = LCOV.format(filename=FRONTEND_SOURCE).replace("BRDA:2", "BRDA:3")
    complete = document.replace("DA:2,0\n", "DA:2,0\nDA:3,0\n").replace("LF:2", "LF:3")
    assert frontend_summary(frontend_report(project, complete), project).lines == 3

    incomplete = document.replace("DA:2,0", "DA:3,0")
    path = frontend_report(project, incomplete)
    with pytest.raises(ReportError, match="Измерены не все строки LCOV"):
        frontend_summary(path, project)


def test_extensions_c8_does_not_measure_are_not_required(project: Path) -> None:
    """`.cts` и `.mts` не входят в расширения c8 и не требуются в отчёте.

    Список расширений c8 берёт из `@istanbuljs/schema`; этих двух в нём нет.
    Требование измерять их отвергало бы полный отчёт как неполный на файле,
    которого закреплённый инструмент не измеряет.
    """
    for name in ("example.mts", "example.cts"):
        write(project / "frontend" / "src" / name, "export const value = 1;\n")

    summary = frontend_summary(
        frontend_report(project, LCOV.format(filename=FRONTEND_SOURCE)), project
    )

    assert summary.files == 1


def test_omitted_production_file_still_fails_next_to_a_test_file(project: Path) -> None:
    """Исключение тестов не отменяет полноту: пропуск продуктового файла — отказ."""
    write(project / "frontend" / "src" / "example.test.ts", "export const testOnly = 1;\n")
    write(project / "frontend" / "src" / "unused.ts", "export const unused = 2;\n")
    report = frontend_report(project, LCOV.format(filename=FRONTEND_SOURCE))

    with pytest.raises(ReportError, match=r"отсутствуют файлы проекта \(1\)"):
        frontend_summary(report, project)
