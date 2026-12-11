#!/usr/bin/env python3
# Адаптировано из anki-deck-toolkit, AGPL-3.0: 0ffbb13db03301a615e4187d0d2745146d547f7e.
"""Проверка структуры описания PR (стандартная библиотека)."""

import argparse
import re
import sys
from pathlib import Path

REQUIRED = ("Цель", "Изменения", "Проверки", "CI", "Ограничения")
BOT_BRANCHES = {"renovate[bot]": "renovate/", "dependabot[bot]": "dependabot/"}
HEADING = re.compile(r"^ {0,3}##[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
LIST = re.compile(r"^ {0,3}(?:[-*+]|[0-9]{1,9}[.)])(?:[ \t]+|$)")
PLACEHOLDERS = {"", "todo", "tbd", "заполнить", "уточнить", "…", "...", "—", "–", "-", "?"}
MAX_BODY_LENGTH = 10_000


def normalize(body: str) -> str:
    return body.replace("\r\n", "\n").replace("\r", "\n")


def visible_lines(body: str, marker: str = "") -> list[str]:
    """Сохраняет позиции строк, исключая скрытые и вложенные блоки."""
    result: list[str] = []
    fence = ""
    fence_indent = 0
    html_end = ""
    html_block = False
    list_indent = 0
    in_comment = False
    quote_lazy = False
    for raw in normalize(body).split("\n"):
        line = raw.expandtabs(4)
        indent = len(line) - len(line.lstrip(" "))
        if fence and fence_indent and line.strip() and indent < fence_indent:
            fence = ""
        if fence:
            close = FENCE_CLOSE.fullmatch(line[fence_indent:])
            if close and close[1][0] == fence[0] and len(close[1]) >= len(fence):
                fence = ""
            result.append("")
            continue
        if html_end:
            if re.search(html_end, line, re.I):
                html_end = ""
            result.append("")
            continue
        if html_block:
            if not line.strip():
                html_block = False
            result.append("")
            continue
        if line.strip() and indent < list_indent:
            list_indent = 0
        nested = bool(list_indent and indent >= list_indent)
        relative = line[list_indent:] if nested else line
        if not in_comment and re.match(r"^ {0,3}>", relative):
            quote_lazy = bool(relative.lstrip(" >").strip())
            result.append("")
            continue
        if quote_lazy:
            if not line.strip() or re.match(
                r"^ {0,3}(?:#{1,6}[ \t]|`{3,}|~{3,}|[-*+] |[0-9]+[.)] )", line
            ):
                quote_lazy = False
            else:
                result.append("")
                continue
        item = LIST.match(relative) if not in_comment else None
        if item:
            list_indent = (list_indent if nested else 0) + max(item.end(), 2)
            relative = relative[item.end() :]
        if not in_comment:
            opening = FENCE.fullmatch(relative)
            if opening and (opening[1][0] != "`" or "`" not in opening[2]):
                fence = opening[1]
                fence_indent = list_indent if item or nested else 0
                result.append("")
                continue
            if indent >= 4 and not nested and not item:
                result.append("")
                continue
            if marker and raw == marker and not nested and not item:
                result.append(marker)
                continue
            stripped = relative.lstrip(" ")
            raw_tag = re.match(r"<(script|pre|style|textarea)(?:\s|>|$)", stripped, re.I)
            end = ""
            if raw_tag:
                end = r"</" + raw_tag[1] + r"\s*>"
            elif stripped.startswith("<?"):
                end = r"\?>"
            elif stripped.startswith("<![CDATA["):
                end = r"\]\]>"
            elif re.match(r"<![A-Z]", stripped):
                end = ">"
            if end:
                if not re.search(end, stripped, re.I):
                    html_end = end
                result.append("")
                continue
            if re.match(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s|/?>|$)", stripped):
                html_block = True
                result.append("")
                continue
        visible = ""
        rest = line
        was_hidden = in_comment
        while rest:
            if in_comment:
                end_index = rest.find("-->")
                if end_index < 0:
                    break
                in_comment = False
                rest = rest[end_index + 3 :]
            else:
                start = rest.find("<!--")
                if start < 0:
                    visible += rest
                    break
                visible += rest[:start]
                in_comment = True
                rest = rest[start + 4 :]
        # Удаление комментария не должно создавать заголовок или строку таблицы.
        if (
            was_hidden
            or (visible != line and re.match(r"^ {0,3}#", visible))
            or (marker and raw.lstrip().startswith("<!--"))
        ):
            visible = ""
        if (nested and HEADING.fullmatch(relative)) or (marker and (nested or item)):
            visible = ""
        result.append(visible)
    return result


def substantive(line: str) -> bool:
    text = line.strip()
    while True:
        if re.fullmatch(r"(?:[-*_][ \t]*){3,}", text):
            return False
        item = LIST.match(text)
        if not item:
            break
        text = text[item.end() :].strip()
    text = re.sub(r"^\[[ xX]\](?:\s+|$)", "", text).strip()
    if re.fullmatch(r"(?:[-*_][ \t]*){3,}", text) or re.match(r"^#{1,6}(?:\s|$)", text):
        return False
    text = text.strip("`*_~ ").casefold()
    return text not in PLACEHOLDERS and not re.fullmatch(r"<[^<>]*>", text)


def validate(body: str) -> list[str]:
    body = normalize(body)
    if len(body) > MAX_BODY_LENGTH:
        return [f"PR body: {len(body)} символов, максимум {MAX_BODY_LENGTH}"]
    blocks: list[tuple[str, list[str]]] = []
    for line in visible_lines(body):
        match = HEADING.fullmatch(line)
        if match:
            blocks.append((match[1].strip(), []))
        elif blocks:
            blocks[-1][1].append(line)
    names = [name for name, _ in blocks]
    errors: list[str] = []
    for name in REQUIRED:
        if names.count(name) != 1:
            errors.append(f"Требуется ровно один видимый заголовок: ## {name}")
    if [name for name in names if name in REQUIRED] != list(REQUIRED):
        errors.append("Неверный порядок обязательных разделов")
    for name, lines in blocks:
        if not any(substantive(line) for line in lines):
            errors.append(f"Пустой раздел или заглушка: ## {name}")
    return errors


def is_automation_pr(payload: dict) -> bool:
    pr = payload.get("pull_request") or {}
    user = pr.get("user") or {}
    branch = (pr.get("head") or {}).get("ref", "")
    return user.get("type") == "Bot" and branch.startswith(
        BOT_BRANCHES.get(user.get("login"), "\0")
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--body-file", required=True, type=Path)
    args = parser.parse_args()
    try:
        problems = validate(args.body_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        print("Не удалось прочитать PR body", file=sys.stderr)
        return 2
    for problem in problems:
        print("Ошибка: " + re.sub(r"[\x00-\x1f\x7f]", " ", problem), file=sys.stderr)
    if not problems:
        print("Структура PR body соответствует контракту")
    return int(bool(problems))


if __name__ == "__main__":
    sys.exit(main())
