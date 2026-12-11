#!/usr/bin/env python3
"""Общий разбор Markdown-подмножества для проверок публикаций.

Поддерживается ровно то, что требуется контрактам PR body и отчёта CodeRabbit:
ATX-заголовки, fenced- и indented-код, HTML-комментарии и raw HTML-блоки,
цитаты, списки, GFM-таблицы и абзацы. Это не универсальный Markdown-движок:
конструкция вне подмножества не принимается за структуру молча.

Перенесено и адаптировано из `anki-deck-toolkit` (ревизия 0ffbb13), GNU AGPL v3.
"""

import re

HEADING = re.compile(r"^ {0,3}##(?!#)\s+(.+?)(?:\s+#+)?\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# Закрывающая граница не допускает info string: ```python — содержимое блока.
FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
LIST_MARKER = re.compile(r"^( {0,3})((?:[-*+])|(?:\d{1,9}[.)])) +")
TASK_BOX = re.compile(r"^\[[ xX]\]\s*")
HORIZONTAL_RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
QUOTE = re.compile(r"^ {0,3}>")
DELIMITER_CELL = re.compile(r"^:?-+:?$")
_HTML_BLOCK_TAGS = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|"
    "dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|"
    "frameset|h1|h2|h3|h4|h5|h6|head|header|hr|html|iframe|legend|li|link|main|menu|"
    "menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|"
    "tbody|td|tfoot|th|thead|title|tr|track|ul"
)
HTML_BLOCK = re.compile(
    r"^ {0,3}(?:"
    r"<(?:script|pre|style|textarea)(?:\s|>|$)"
    r"|</?(?:" + _HTML_BLOCK_TAGS + r")(?:\s|/?>|$)"
    r"|</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>\s*$"
    r"|<[!?]|<!\[CDATA\["
    r")",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    """Привести переводы строк к LF; длина считается по code points."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _indent(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def closes_fence(line: str, char: str, length: int) -> bool:
    """Строка закрывает fenced-блок того же символа и достаточной длины."""
    close = FENCE_CLOSE.match(line)
    return bool(close and close.group(1)[0] == char and len(close.group(1)) >= length)


def mask_list_fences(lines: list[str]) -> list[str]:
    """Скрыть fenced-блоки внутри пунктов списка до разбора комментариев.

    Отступ маркера блока считается относительно содержимого пункта; при выходе
    из списка незакрытый блок заканчивается вместе с контейнером.
    """
    result: list[str] = []
    indents: list[int] = []
    fence_char = ""
    fence_len = 0
    fence_indent = 0
    outer_char = ""
    outer_len = 0
    in_comment = False
    for line in lines:
        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(" "))
        if outer_char:
            closing = FENCE_CLOSE.match(expanded)
            if closing and closing.group(1)[0] == outer_char and len(closing.group(1)) >= outer_len:
                outer_char = ""
            result.append(line)
            continue
        if fence_char:
            if expanded.strip() and indent < fence_indent:
                fence_char = ""
            else:
                if closes_fence(expanded[fence_indent:], fence_char, fence_len):
                    fence_char = ""
                result.append(" " * len(line))
                continue
        # Маркеры внутри комментария не открывают блоки. Исходная строка
        # сохраняется: окончательное удаление комментариев делает strip_comments.
        was_in_comment = in_comment
        visible = ""
        rest = expanded
        while rest:
            if in_comment:
                end = rest.find("-->")
                if end < 0:
                    break
                in_comment = False
                rest = rest[end + 3 :]
            else:
                start = rest.find("<!--")
                if start < 0:
                    visible += rest
                    break
                visible += rest[:start]
                in_comment = True
                rest = rest[start + 4 :]
        expanded = visible
        indent = len(expanded) - len(expanded.lstrip(" "))
        if expanded.strip():
            while indents and indent < indents[-1]:
                indents.pop()
        base = indents[-1] if indents else 0
        relative = expanded[base:]
        marker = re.match(r"^ {0,3}(?:[-*+]|\d{1,9}[.)]) +", relative)
        if marker:
            base += marker.end()
            indents.append(base)
            relative = expanded[base:]
        opening = FENCE.match(relative)
        if opening:
            token = opening.group(1)
            # У backtick-fence info string не может содержать обратную кавычку.
            if token[0] != "`" or "`" not in relative[opening.end() :]:
                in_comment = was_in_comment
                if indents:
                    fence_char, fence_len, fence_indent = token[0], len(token), base
                    result.append(" " * len(line))
                    continue
                outer_char, outer_len = token[0], len(token)
        result.append(line)
    return result


def strip_comments(lines: list[str]) -> list[str]:
    """Убрать HTML-комментарии построчно, не трогая содержимое код-блоков."""
    result: list[str] = []
    inside = False
    fence_char = ""
    fence_len = 0
    for line in mask_list_fences(lines):
        if fence_char:
            if closes_fence(line, fence_char, fence_len):
                fence_char = ""
            result.append(line)
            continue
        if opening := FENCE.match(line):
            fence_char, fence_len = opening.group(1)[0], len(opening.group(1))
            result.append(line)
            continue
        visible = ""
        rest = line
        while rest:
            if inside:
                end = rest.find("-->")
                if end < 0:
                    rest = ""
                    continue
                inside = False
                rest = rest[end + 3 :]
                continue
            start = rest.find("<!--")
            if start < 0:
                visible += rest
                rest = ""
                continue
            visible += rest[:start]
            inside = True
            rest = rest[start + 4 :]
        result.append(visible)
    return result


def visible_lines(body: str) -> list[str]:
    """Строки, которые GitHub показывает как текст, без скрытых конструкций.

    Число строк сохраняется: скрытая конструкция заменяется пустой строкой,
    поэтому номер строки в диагностике остаётся исходным. Скрыты HTML-комментарии,
    fenced- и indented-код, цитаты и raw HTML-блоки.
    """
    lines = strip_comments(normalize(body).split("\n"))
    result: list[str] = []
    fence_char = ""
    fence_len = 0
    html_block = False
    list_stack: list[int] = []
    for line in lines:
        if fence_char:
            if closes_fence(line, fence_char, fence_len):
                fence_char = ""
            result.append("")
            continue
        if html_block:
            if not line.strip():
                html_block = False
            result.append("")
            continue
        opening = FENCE.match(line)
        if opening:
            fence_char, fence_len = opening.group(1)[0], len(opening.group(1))
            result.append("")
            continue
        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(" "))
        if not expanded.strip():
            result.append("")
            continue
        while list_stack and indent < list_stack[-1]:
            list_stack.pop()
        marker = LIST_MARKER.match(expanded)
        if marker:
            while list_stack and len(marker.group(1)) < list_stack[-1]:
                list_stack.pop()
            list_stack.append(len(marker.group(0)))
            result.append(line)
            continue
        in_list = bool(list_stack) and indent >= list_stack[-1]
        if not in_list and indent >= 4:
            result.append("")
            continue
        if HTML_BLOCK.match(expanded):
            if not re.search(r"</(?:script|pre|style|textarea)\s*>", expanded, re.IGNORECASE):
                html_block = True
            result.append("")
            continue
        if QUOTE.match(expanded):
            result.append("")
            continue
        result.append(line)
    return result


def section_blocks(body: str) -> list[tuple[str, str, int]]:
    """Видимые заголовки второго уровня, текст раздела и номер строки заголовка."""
    lines = strip_comments(normalize(body).split("\n"))
    blocks: list[tuple[str, str, int]] = []
    active: list[str] = []
    fence_char = ""
    fence_len = 0
    html_block = False
    quote = False
    list_stack: list[int] = []

    def flush() -> None:
        if blocks:
            blocks[-1] = (blocks[-1][0], "\n".join(active), blocks[-1][2])

    for number, line in enumerate(lines, 1):
        if fence_char:
            if closes_fence(line, fence_char, fence_len):
                fence_char = ""
            continue
        if html_block:
            if not line.strip():
                html_block = False
            continue
        opening = FENCE.match(line)
        if opening:
            fence_char, fence_len = opening.group(1)[0], len(opening.group(1))
            continue
        expanded = line.expandtabs(4)
        indent = len(expanded) - len(expanded.lstrip(" "))
        if not expanded.strip():
            quote = False
            if blocks:
                active.append(line)
            continue
        while list_stack and indent < list_stack[-1]:
            list_stack.pop()
        marker = LIST_MARKER.match(expanded)
        if marker:
            while list_stack and len(marker.group(1)) < list_stack[-1]:
                list_stack.pop()
            list_stack.append(len(marker.group(0)))
            if blocks:
                active.append(line)
            continue
        in_list = bool(list_stack) and indent >= list_stack[-1]
        if not in_list and indent >= 4:
            if blocks:
                active.append(line)
            continue
        if HTML_BLOCK.match(expanded):
            if not re.search(r"</(?:script|pre|style|textarea)\s*>", expanded, re.IGNORECASE):
                html_block = True
            if blocks:
                active.append("")
            continue
        if QUOTE.match(expanded):
            quote = True
            if blocks:
                active.append(line)
            continue
        match = HEADING.match(line)
        if match and not quote and not in_list:
            flush()
            blocks.append((match.group(1).strip(), "", number))
            active = []
            continue
        # Ленивое продолжение цитаты: обычная строка без маркера остаётся текстом
        # цитаты, а не заголовком. Блочный маркер выше цитату закрывает.
        if blocks:
            active.append(line)
    flush()
    return blocks


def fields(content: str) -> dict[str, list[str]]:
    """Значения строк «Имя: значение» вне таблиц по имени поля."""
    found: dict[str, list[str]] = {}
    for line in content.split("\n"):
        if line.lstrip().startswith("|"):
            continue
        match = re.match(
            r"^\s*(?:[-*+]\s+)?(?:\*\*)?(?P<name>[^:|*\n]+?)(?:\*\*)?:(?:\*\*)?(?P<value>.*)$",
            line,
        )
        if match:
            value = match.group("value").strip().strip("*").strip()
            found.setdefault(match.group("name").strip(), []).append(value)
    return found


def table_cells(row: str) -> list[str]:
    """Ячейки строки таблицы Markdown: делит только неэкранированная «|»."""
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", row.strip().strip("|"))]


def table_row(line: str) -> list[str] | None:
    """Ячейки строки таблицы GFM; None — строка не может быть строкой таблицы."""
    if not line.strip() or _indent(line) > 3 or not re.search(r"(?<!\\)\|", line):
        return None
    return table_cells(line)


def setext_or_rule(line: str) -> bool:
    """Setext-подчёркивание или горизонтальная линия, а не обычный текст."""
    return HORIZONTAL_RULE.match(line) is not None


def list_marker(line: str) -> re.Match[str] | None:
    """Маркер пункта списка с содержимым в той же строке."""
    return LIST_MARKER.match(line.expandtabs(4))
