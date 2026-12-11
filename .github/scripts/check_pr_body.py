#!/usr/bin/env python3
"""Проверка контракта описания ручного PR (только стандартная библиотека).

Перенесено и адаптировано из `anki-deck-toolkit` (ревизия 0ffbb13), GNU AGPL v3.
Локальный режим принимает точный UTF-8 payload через `--body-file`, событийный
режим — JSON события GitHub `pull_request` или `pull_request_target`.

Коды возврата: 0 — документ валиден, 1 — нарушение контракта,
2 — проверка не выполнена.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from markdown_subset import (
    DELIMITER_CELL as DELIMITER,
)
from markdown_subset import (
    FENCE,
    HEADING,
    HORIZONTAL_RULE,
    LIST_MARKER,
    SETEXT,
    TASK_BOX,
    closes_fence,
    fields,
    normalize,
    section_blocks,
    strip_comments,
    table_row,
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
ATX = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")


def placeholder(value: str) -> bool:
    """Значение — очевидная заглушка, а не содержательный текст."""
    text = value.strip().strip("`*_ ").casefold()
    return text in PLACEHOLDERS or re.fullmatch(r"<[^<>]*>", text) is not None


def substantive(values: list[str]) -> bool:
    """Есть хотя бы одно конкретное пояснение; минимум длины не задаётся."""
    return any(value.strip() and not placeholder(value) for value in values)


def section_has_content(content: str) -> bool:
    """Видимый содержательный текст раздела без заголовков, кода и заглушек."""
    fence_char = ""
    fence_len = 0
    html_block = False
    for line in content.split("\n"):
        if fence_char:
            if closes_fence(line, fence_char, fence_len):
                fence_char = ""
            continue
        opening = FENCE.match(line)
        if opening:
            fence_char, fence_len = opening.group(1)[0], len(opening.group(1))
            continue
        if html_block:
            if not line.strip():
                html_block = False
            continue
        if HEADING.match(line) or line.lstrip().startswith("###"):
            continue
        text = line.expandtabs(4)
        if not text.strip() or HORIZONTAL_RULE.match(text):
            continue
        if len(text) - len(text.lstrip(" ")) >= 4:
            continue
        if re.match(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>\s*$", text):
            if not re.match(r"^ {0,3}<(?:hr|br)\b", text, re.IGNORECASE):
                html_block = True
            continue
        if marker := LIST_MARKER.match(text):
            text = text[marker.end() :]
        text = TASK_BOX.sub("", text).strip().strip("*_` ").strip()
        if text and not placeholder(text):
            return True
    return False


def scenario_blocks(content: str) -> list[tuple[str, str]]:
    """Блоки `### …` отдельных сценариев производительности по порядку."""
    blocks: list[tuple[str, list[str]]] = []
    for line in content.split("\n"):
        if line.startswith("### "):
            blocks.append((line[4:].strip(), []))
        elif blocks:
            blocks[-1][1].append(line)
    return [(heading, "\n".join(lines)) for heading, lines in blocks]


def validate_performance(content: str) -> list[str]:
    """Проверить формализованные поля; достоверность чисел требует отдельной сверки."""
    errors: list[str] = []
    found = fields(content)
    statuses = [value.strip("`").casefold() for value in found.get("Статус", [])]
    if len(statuses) != 1:
        return [f"{PERFORMANCE}: нужна ровно одна строка «Статус:»"]
    status = statuses[0]
    if status not in STATUSES:
        return [
            f"{PERFORMANCE}: недопустимое значение строки «Статус:»; ожидается "
            "«измерено», «не применимо» или «не измерено»"
        ]
    if status == "не применимо":
        if not substantive(found.get("Причина", [])):
            errors.append(
                f"{PERFORMANCE}: «не применимо» требует конкретной причины в строке «Причина:»"
            )
        return errors
    if status == "не измерено":
        for name in ("Причина", "Диагностика"):
            if not substantive(found.get(name, [])):
                errors.append(f"{PERFORMANCE}: «не измерено» требует строки «{name}:»")
        evidence = [value.casefold() for value in found.get(NO_EVIDENCE[0], [])]
        if NO_EVIDENCE[1] not in evidence:
            errors.append(
                f"{PERFORMANCE}: «не измерено» требует строки "
                "«Доказательство производительности: отсутствует»"
            )
        return errors
    blocks = scenario_blocks(content) or [("", content)]
    for heading, block in blocks:
        info = fields(block)
        where = f" ({heading})" if heading else ""
        for name in MEASURED_FIELDS:
            values = info.get(name, [])
            if len(values) != 1 or not substantive(values):
                errors.append(f"{PERFORMANCE}: для измерения нужна строка «{name}:»{where}")
        if not any(RESULT_NUMBER.search(value) for value in info.get("Результат", [])):
            errors.append(
                f"{PERFORMANCE}: «Результат» требует числового значения с единицей{where}"
            )
    return errors


def _prose_lines(lines: list[str]) -> list[tuple[int, str]]:
    """Пары подряд идущих строк обычного текста на верхнем уровне блока."""
    violations: list[tuple[int, str]] = []
    fence_char = ""
    fence_len = 0
    html_block = False
    quote = False
    list_stack: list[int] = []
    table_open = False
    previous_prose = False
    previous_field = False
    for number, line in enumerate(lines, 1):
        if fence_char:
            if closes_fence(line, fence_char, fence_len):
                fence_char = ""
            previous_prose = False
            continue
        if html_block:
            if not line.strip():
                html_block = False
            previous_prose = False
            continue
        opening = FENCE.match(line)
        if opening:
            fence_char, fence_len = opening.group(1)[0], len(opening.group(1))
            previous_prose = False
            continue
        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(" "))
        if not expanded.strip():
            previous_prose = False
            table_open = False
            quote = False
            continue
        if quote and not re.match(r"^ {0,3}>", expanded):
            if ATX.match(line) or LIST_MARKER.match(expanded) or HORIZONTAL_RULE.match(expanded):
                quote = False
            else:
                previous_prose = False
                continue
        while list_stack and indent < list_stack[-1]:
            list_stack.pop()
        marker = LIST_MARKER.match(expanded)
        if marker:
            while list_stack and len(marker.group(1)) < list_stack[-1]:
                list_stack.pop()
            list_stack.append(len(marker.group(0)))
            previous_prose = False
            table_open = False
            continue
        if list_stack and indent >= list_stack[-1]:
            previous_prose = False
            continue
        if indent >= 4 and not previous_prose:
            previous_prose = False
            continue
        if re.match(r"^ {0,3}>", expanded):
            quote = True
            previous_prose = False
            continue
        if re.match(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>\s*$", expanded):
            html_block = True
            previous_prose = False
            continue
        if ATX.match(line) or HORIZONTAL_RULE.match(expanded):
            previous_prose = False
            table_open = False
            continue
        header = table_row(line)
        following = table_row(lines[number]) if number < len(lines) else None
        if header and following and all(DELIMITER.match(cell) for cell in following):
            table_open = True
            previous_prose = False
            continue
        if table_open or line.lstrip().startswith("|"):
            table_open = True
            previous_prose = False
            continue
        if SETEXT.match(expanded):
            previous_prose = False
            continue
        if previous_prose and not (previous_field and fields(expanded)):
            violations.append((number, "абзац разорван физическим переносом строки"))
        previous_prose = True
        previous_field = bool(fields(expanded))
    return violations


def _visible_text_lines(body: str) -> list[tuple[int, str]]:
    """Видимый текст без кода, ссылок, URL и raw HTML — для поиска autolinks."""
    lines = strip_comments(normalize(body).split("\n"))
    result: list[tuple[int, str]] = []
    fence_char = ""
    fence_len = 0
    html_block = False
    for number, line in enumerate(lines, 1):
        if fence_char:
            if closes_fence(line, fence_char, fence_len):
                fence_char = ""
            continue
        opening = FENCE.match(line)
        if opening:
            fence_char, fence_len = opening.group(1)[0], len(opening.group(1))
            continue
        if html_block:
            if not line.strip():
                html_block = False
            continue
        expanded = line.expandtabs(4)
        if len(expanded) - len(expanded.lstrip(" ")) >= 4:
            continue
        if re.match(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>\s*$", expanded):
            if not re.match(r"^ {0,3}<(?:hr|br)\b", expanded, re.IGNORECASE):
                html_block = True
            continue
        text = INLINE_LINK.sub("", expanded)
        text = REFERENCE_LINK.sub("", text)
        text = INLINE_CODE.sub("", text)
        text = AUTOLINK.sub("", text)
        text = BARE_URL.sub("", text)
        result.append((number, text))
    return result


def implicit_reference_errors(body: str) -> list[str]:
    """Неявные ссылки `#123` и `owner/repo#123` в видимом тексте."""
    errors: list[str] = []
    for number, line in _visible_text_lines(body):
        for match in list(IMPLICIT_HASH.finditer(line)) + list(IMPLICIT_REPO.finditer(line)):
            errors.append(
                f"Строка {number}: неявная ссылка «{match.group(0)}»; "
                "используйте «№» для номера или явную ссылку"
            )
    return errors


def table_errors(body: str) -> list[str]:
    """Явно повреждённые GFM-таблицы поддерживаемого синтаксиса."""
    errors: list[str] = []
    lines = strip_comments(normalize(body).split("\n"))
    fence_char = ""
    fence_len = 0
    html_block = False
    for number, line in enumerate(lines, 1):
        if fence_char:
            if closes_fence(line, fence_char, fence_len):
                fence_char = ""
            continue
        opening = FENCE.match(line)
        if opening:
            fence_char, fence_len = opening.group(1)[0], len(opening.group(1))
            continue
        if html_block:
            if not line.strip():
                html_block = False
            continue
        if re.match(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>\s*$", line):
            if not re.match(r"^ {0,3}<(?:hr|br)\b", line, re.IGNORECASE):
                html_block = True
            continue
        row = table_row(line)
        if row is None or not all(DELIMITER.match(cell) for cell in row):
            continue
        previous = table_row(lines[number - 2]) if number >= 2 else None
        if previous is None or len(previous) != len(row):
            errors.append(
                f"Строка {number}: строка-разделитель таблицы не совпадает с заголовком "
                "по числу ячеек"
            )
    return errors


def header_errors(blocks: list[tuple[str, str, int]]) -> list[str]:
    """Обязательные заголовки: наличие, уникальность и порядок."""
    errors: list[str] = []
    names = [heading for heading, _, _ in blocks]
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
        return [f"PR body: {len(body)} символов, максимум {MAX_BODY_LENGTH}"]
    blocks = section_blocks(body)
    errors = header_errors(blocks)
    names = [heading for heading, _, _ in blocks]
    for name, content, number in blocks:
        if name not in REQUIRED:
            continue
        if name == PERFORMANCE and names.count(PERFORMANCE) == 1:
            if content.strip():
                errors.extend(validate_performance(content))
            else:
                errors.append(f"Пустой обязательный раздел: ## {name}")
            continue
        if not section_has_content(content):
            errors.append(f"Пустой обязательный раздел или заглушка: ## {name} (строка {number})")
    errors.extend(
        f"Строка {number}: {problem}"
        for number, problem in _prose_lines(strip_comments(body.split("\n")))
    )
    errors.extend(implicit_reference_errors(body))
    errors.extend(table_errors(body))
    return errors


def is_automation_pr(payload: dict) -> bool:
    """Узкое исключение: PR зависимостей от проверенного бота из его префикса ветки."""
    pull_request = payload.get("pull_request") or {}
    login = (pull_request.get("user") or {}).get("login", "")
    branch = (pull_request.get("head") or {}).get("ref", "")
    prefix = BOT_BRANCHES.get(login)
    return prefix is not None and branch.startswith(prefix)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--body-file", type=Path, help="локальный Markdown-источник body")
    source.add_argument("--event-path", type=Path, help="JSON события GitHub pull_request")
    args = parser.parse_args(argv)
    try:
        if args.body_file is not None:
            body = args.body_file.read_text(encoding="utf-8")
        else:
            payload = json.loads(args.event_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("pull_request"), dict):
                raise ValueError("Нет объекта pull_request в событии")
            if is_automation_pr(payload):
                print("PR dependency-бота: формат ручных PR не применяется")
                return 0
            body = payload["pull_request"].get("body") or ""
        problems = validate(body)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Не удалось проверить PR body: {exc}", file=sys.stderr)
        return 2
    if problems:
        for problem in problems:
            print(f"Ошибка: {problem}", file=sys.stderr)
        return 1
    print("Структура PR body соответствует контракту")
    return 0


if __name__ == "__main__":
    sys.exit(main())
