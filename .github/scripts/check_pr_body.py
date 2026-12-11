#!/usr/bin/env python3
"""Проверка контракта описания ручного PR (только стандартная библиотека).

Перенесено и адаптировано из `anki-deck-toolkit` (ревизия 0ffbb13), GNU AGPL v3.
Локальный режим принимает точное содержимое в UTF-8 через `--body-file`,
событийный режим — JSON события GitHub `pull_request` или `pull_request_target`.

Коды возврата: 0 — документ валиден, 1 — нарушение контракта,
2 — проверка не выполнена.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from markdown_subset import (
    HEADING,
    LIST,
    LIST_MARKER,
    QUOTE_LINE,
    TABLE_DELIMITER,
    TABLE_HEADER,
    TABLE_ROW,
    TEXT,
    Line,
    Section,
    ambiguous_lines,
    field_line,
    fields,
    normalize,
    parse,
    scenario_blocks,
    split_sections,
)

REQUIRED = (
    "Цель",
    "Область изменений",
    "Реализация",
    "Проверки",
    "Производительность",
    "CI",
    "Готовность",
    "Ограничения",
)
# Исключение узкое: проверенный аккаунт бота и ожидаемый префикс его ветки.
BOT_BRANCHES = {"renovate[bot]": "renovate/"}
PERFORMANCE = "Производительность"
STATUSES = ("измерено", "не применимо", "не измерено")
MEASURED_FIELDS = ("Сценарий", "База", "Кандидат", "Результат", "Вывод", "Регрессии")
MAX_BODY_LENGTH = 10_000
NO_EVIDENCE = ("Доказательство производительности", "отсутствует")
PLACEHOLDERS = {
    "",
    "-",
    "—",
    "–",
    "n/a",
    "na",
    "none",
    "нет",
    "todo",
    "tbd",
    "...",
    "…",
    "не применимо",
    "заполнить",
    "уточнить",
    "см. ниже",
    "см. выше",
    "?",
}
TASK_BOX = re.compile(r"^\[[ xX]\]\s*")
# Префикс цитаты: сам символ «>» содержанием раздела не является.
QUOTE_PREFIX = re.compile(r"^(?: {0,3}>[ \t]?)+")
# Числовой результат с единицей: миллисекунды, проценты, размеры, операции.
RESULT_UNIT = (
    r"(?:ms|µs|μs|us|ns|s|%|KiB|MiB|GiB|B|bytes?|count|ops/s|ops|мс|мкс|нс|с|"
    r"КиБ|МиБ|ГиБ|байт(?:а|ов)?|оп/с|x|×)"
)
RESULT_NUMBER = re.compile(rf"\d[\d\s.,]*\s*(?:{RESULT_UNIT})(?!\w)|\d\s*%", re.IGNORECASE)
IMPLICIT_HASH = re.compile(r"(?<![\w#/\\])#(\d+)\b")
IMPLICIT_REPO = re.compile(r"(?<![\w/.\\-])([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(\d+)\b")
INLINE_CODE = re.compile(r"(`+)(.*?)\1")
INLINE_LINK = re.compile(r"!?\[[^\]]*\]\([^)]*\)")
REFERENCE_LINK = re.compile(r"\[[^\]]*\]\[[^\]]*\]")
AUTOLINK = re.compile(r"<[^<>\s]+>")
BARE_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


def placeholder(value: str) -> bool:
    """Значение — очевидная заглушка, а не содержательный текст."""
    text = value.strip().strip("`*_ ").casefold()
    return text in PLACEHOLDERS or re.fullmatch(r"<[^<>]*>", text) is not None


def substantive(values: list[str]) -> bool:
    """Есть хотя бы одно конкретное пояснение; минимум длины не задаётся."""
    return any(value.strip() and not placeholder(value) for value in values)


def section_has_content(section: Section) -> bool:
    """Видимый содержательный текст раздела без разметки, кода и заглушек.

    Текст цитаты отображается читателю, поэтому считается содержанием, но сам
    символ цитирования, строка разделителя таблицы и пустые ячейки им не являются.
    """
    for line in section.lines:
        if line.kind == HEADING or line.kind == TABLE_DELIMITER:
            continue
        if line.kind in (TABLE_HEADER, TABLE_ROW):
            cells = line.masked_cells or (line.text,)
            if any(cell and not placeholder(cell) for cell in cells):
                return True
            continue
        if line.kind == QUOTE_LINE:
            text = QUOTE_PREFIX.sub("", line.text)
        elif line.visible:
            text = line.text
        else:
            continue
        if line.kind == LIST and (marker := LIST_MARKER.match(text)):
            text = text[marker.end() :]
        text = TASK_BOX.sub("", text).strip().strip("*_` ").strip()
        if text and not placeholder(text):
            return True
    return False


def _single_field(found: dict[str, list[str]], name: str, where: str = "") -> str | None:
    """Ровно одна строка поля: дубли и противоречия недопустимы."""
    values = found.get(name, [])
    return values[0] if len(values) == 1 else None


def validate_performance(section: Section) -> list[str]:
    """Проверить формализованные поля; достоверность чисел требует отдельной сверки."""
    errors: list[str] = []
    found = fields(section.lines)
    if len(found.get("Статус", [])) != 1:
        return [f"{PERFORMANCE}: нужна ровно одна строка «Статус:»"]
    status = found["Статус"][0]
    if status not in STATUSES:
        return [
            f"{PERFORMANCE}: недопустимое значение строки «Статус:»; ожидается "
            "«измерено», «не применимо» или «не измерено»"
        ]
    if status == "не применимо":
        if _single_field(found, "Причина") is None or not substantive(found["Причина"]):
            errors.append(
                f"{PERFORMANCE}: «не применимо» требует одной конкретной причины "
                "в строке «Причина:»"
            )
        return errors
    if status == "не измерено":
        for name in ("Причина", "Диагностика"):
            if _single_field(found, name) is None or not substantive(found[name]):
                errors.append(f"{PERFORMANCE}: «не измерено» требует одной строки «{name}:»")
        evidence = found.get(NO_EVIDENCE[0], [])
        if evidence != [NO_EVIDENCE[1]]:
            errors.append(
                f"{PERFORMANCE}: «не измерено» требует однозначной строки "
                "«Доказательство производительности: отсутствует»"
            )
        return errors
    blocks = scenario_blocks(section.lines) or [("", list(section.lines))]
    for heading, lines in blocks:
        info = fields(lines)
        where = f" ({heading})" if heading else ""
        for name in MEASURED_FIELDS:
            if _single_field(info, name) is None or not substantive(info.get(name, [])):
                errors.append(f"{PERFORMANCE}: для измерения нужна одна строка «{name}:»{where}")
        if not any(RESULT_NUMBER.search(value) for value in info.get("Результат", [])):
            errors.append(
                f"{PERFORMANCE}: «Результат» требует числового значения с единицей{where}"
            )
    return errors


def performance_field_lines(sections: list[Section]) -> set[int]:
    """Номера строк формализованных полей раздела «Производительность»."""
    numbers: set[int] = set()
    for section in sections:
        if section.name != PERFORMANCE:
            continue
        for line in section.lines:
            if line.kind == TEXT and field_line(line.text) is not None:
                numbers.add(line.number)
    return numbers


def _prose_lines(lines: list[Line], field_lines: set[int]) -> list[tuple[int, str]]:
    """Пары подряд идущих строк обычного текста на верхнем уровне блока."""
    violations: list[tuple[int, str]] = []
    previous: Line | None = None
    for line in lines:
        if line.kind != TEXT:
            previous = None
            continue
        if previous is not None and not (
            previous.number in field_lines and line.number in field_lines
        ):
            violations.append((line.number, "абзац разорван физическим переносом строки"))
        previous = line
    return violations


def _visible_text_lines(lines: list[Line]) -> list[tuple[int, str]]:
    """Видимый текст без кода, ссылок, URL и HTML-блоков — для поиска автоссылок."""
    result: list[tuple[int, str]] = []
    for line in lines:
        if not line.visible and line.kind != QUOTE_LINE:
            continue
        text = INLINE_LINK.sub("", line.text)
        text = REFERENCE_LINK.sub("", text)
        text = INLINE_CODE.sub("", text)
        text = AUTOLINK.sub("", text)
        text = BARE_URL.sub("", text)
        result.append((line.number, text))
    return result


def implicit_reference_errors(lines: list[Line]) -> list[str]:
    """Неявные ссылки `#123` и `owner/repo#123` в видимом тексте."""
    errors: list[str] = []
    for number, line in _visible_text_lines(lines):
        for match in list(IMPLICIT_HASH.finditer(line)) + list(IMPLICIT_REPO.finditer(line)):
            errors.append(
                f"Строка {number}: неявная ссылка «{match.group(0)}»; "
                "используйте «№» для номера или явную ссылку"
            )
    return errors


def table_errors(lines: list[Line]) -> list[str]:
    """Строка-разделитель GFM-таблицы обязана совпадать с заголовком по числу ячеек."""
    errors: list[str] = []
    for position, line in enumerate(lines):
        if line.kind != TABLE_DELIMITER:
            continue
        previous = lines[position - 1] if position else None
        if previous is None or len(previous.cells) != len(line.cells):
            errors.append(
                f"Строка {line.number}: строка-разделитель таблицы не совпадает с заголовком "
                "по числу ячеек"
            )
    return errors


def header_errors(sections: list[Section]) -> list[str]:
    """Обязательные заголовки: наличие, уникальность и порядок."""
    errors: list[str] = []
    names = [section.name for section in sections]
    for name in REQUIRED:
        count = names.count(name)
        if count == 0:
            errors.append(f"Отсутствует обязательный заголовок: ## {name}")
        elif count > 1:
            errors.append(f"Заголовок повторяется: ## {name}")
    if all(name in names for name in REQUIRED):
        positions = [names.index(name) for name in REQUIRED]
        if positions != sorted(positions):
            errors.append("Обязательные разделы расположены не в установленном порядке")
    return errors


def validate(body: str) -> list[str]:
    """Детерминированный список ошибок; пустой список — контракт соблюдён."""
    body = normalize(body)
    if len(body) > MAX_BODY_LENGTH:
        return [f"Описание PR: {len(body)} символов, максимум {MAX_BODY_LENGTH}"]
    lines = parse(body)
    sections = split_sections(lines)
    errors = header_errors(sections)
    names = [section.name for section in sections]
    for section in sections:
        if section.name not in REQUIRED:
            continue
        if section.name == PERFORMANCE and names.count(PERFORMANCE) == 1:
            if section.content.strip():
                errors.extend(validate_performance(section))
            else:
                errors.append(f"Пустой обязательный раздел: ## {section.name}")
            continue
        if not section_has_content(section):
            errors.append(
                f"Пустой обязательный раздел или заглушка: ## {section.name} "
                f"(строка {section.heading_line})"
            )
    errors.extend(
        f"Строка {number}: {problem}"
        for number, problem in _prose_lines(lines, performance_field_lines(sections))
    )
    errors.extend(
        f"Строка {number}: «--!>» не завершает HTML-комментарий в GFM; "
        "структура неоднозначна, используйте «-->»"
        for number in ambiguous_lines(lines)
    )
    errors.extend(implicit_reference_errors(lines))
    errors.extend(table_errors(lines))
    return errors


def is_automation_pr(payload: dict) -> bool:
    """Узкое исключение: PR зависимостей от проверенного бота из его префикса ветки.

    Неверный тип используемых полей — некорректный вход, а не обычный PR:
    иначе исключение бота сработало бы по повреждённым данным.
    """
    pull_request = payload.get("pull_request")
    if not isinstance(pull_request, dict):
        raise ValueError("Нет объекта pull_request в событии")
    user = pull_request.get("user")
    head = pull_request.get("head")
    if not isinstance(user, dict) or not isinstance(head, dict):
        raise ValueError("Некорректные объекты user/head события pull_request")
    login = user.get("login")
    branch = head.get("ref")
    if not isinstance(login, str) or not isinstance(branch, str):
        raise ValueError("Некорректные поля login/ref события pull_request")
    prefix = BOT_BRANCHES.get(login)
    return prefix is not None and branch.startswith(prefix)


def event_body(payload: dict) -> str:
    """Описание PR из корректного события; ``null`` — пустое описание."""
    if not isinstance(payload, dict):
        raise ValueError("Событие должно быть объектом JSON")
    pull_request = payload.get("pull_request")
    if not isinstance(pull_request, dict):
        raise ValueError("Нет объекта pull_request в событии")
    body = pull_request.get("body")
    if body is None:
        return ""
    if not isinstance(body, str):
        raise ValueError("Некорректный тип поля body события pull_request")
    return body


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--body-file", type=Path, help="локальный источник описания в Markdown")
    source.add_argument("--event-path", type=Path, help="JSON события GitHub pull_request")
    args = parser.parse_args(argv)
    try:
        if args.body_file is not None:
            body = args.body_file.read_text(encoding="utf-8")
        else:
            payload = json.loads(args.event_path.read_text(encoding="utf-8"))
            body = event_body(payload)
            if is_automation_pr(payload):
                print("PR с обновлением зависимостей от бота: формат ручных PR не применяется")
                return 0
        problems = validate(body)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Не удалось проверить описание PR: {exc}", file=sys.stderr)
        return 2
    if problems:
        for problem in problems:
            print(f"Ошибка: {problem}", file=sys.stderr)
        return 1
    print("Описание PR соответствует контракту")
    return 0


if __name__ == "__main__":
    sys.exit(main())
