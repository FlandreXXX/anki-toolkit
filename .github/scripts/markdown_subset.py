#!/usr/bin/env python3
"""Общий разбор Markdown-подмножества для проверок публикаций.

Поддерживается ровно то, что требуется контрактам описания PR и отчёта
CodeRabbit: ATX-заголовки, ограждённый и отступный код, HTML-комментарии и
HTML-блоки, цитаты, списки, GFM-таблицы и абзацы. Это не универсальный
Markdown-движок: конструкция вне подмножества не принимается за структуру
молча.

Классификация блочных конструкций одна на всех потребителей: заголовки,
видимый текст, таблицы и правило физических строк используют один разбор, а
различаются только критериями допустимости. Исходная строка сохраняется рядом
с её видимым текстом: по GFM границы ячеек таблицы находятся до обработки
встроенной разметки.

Перенесено и адаптировано из `anki-deck-toolkit` (ревизия 0ffbb13), GNU AGPL v3.
"""

import re
from dataclasses import dataclass

# Заголовок ATX: до трёх пробелов отступа, 1–6 «#», затем пробел или конец строки.
ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
# Ограждённый код: маркер и необязательная информационная строка.
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
# Закрывающая граница не допускает информационную строку: ```python — содержимое.
FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
LIST_MARKER = re.compile(r"^( {0,3})((?:[-*+])|(?:\d{1,9}[.)]))[ \t]+")
HORIZONTAL_RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
QUOTE = re.compile(r"^ {0,3}>")
DELIMITER_CELL = re.compile(r"^:?-+:?$")
FIELD = re.compile(
    r"^(?:[-*+][ \t]+)?(?:\*\*)?(?P<name>[^:|*\n]+?)(?:\*\*)?:(?:\*\*)?(?P<value>.*)$"
)

_BLOCK_TAG_NAMES = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|"
    "dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|"
    "frameset|h1|h2|h3|h4|h5|h6|head|header|hr|html|iframe|legend|li|link|main|menu|"
    "menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|"
    "tbody|td|tfoot|th|thead|title|tr|track|ul"
)
# Порядок важен: типы 1–5 завершаются своим маркером, типы 6–7 — пустой строкой.
_HTML_START = (
    (
        "tag",
        re.compile(r"^ {0,3}<(?:script|pre|style|textarea)(?:[ \t>]|$)", re.IGNORECASE),
    ),
    ("comment", re.compile(r"^ {0,3}<!--")),
    ("pi", re.compile(r"^ {0,3}<\?")),
    ("cdata", re.compile(r"^ {0,3}<!\[CDATA\[")),
    ("decl", re.compile(r"^ {0,3}<![A-Za-z]")),
    (
        "blank",
        re.compile(r"^ {0,3}</?(?:" + _BLOCK_TAG_NAMES + r")(?:[ \t]|/?>|$)", re.IGNORECASE),
    ),
    (
        "blank",
        re.compile(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:[ \t][^<>]*)?/?>[ \t]*$"),
    ),
)
_HTML_END = {
    "tag": re.compile(r"</(?:script|pre|style|textarea)[ \t]*>", re.IGNORECASE),
    # Браузер и GitHub закрывают комментарий и последовательностью `--!>`.
    "comment": re.compile(r"--!?>"),
    "pi": re.compile(r"\?>"),
    "cdata": re.compile(r"\]\]>"),
    "decl": re.compile(r">"),
}

BLANK = "blank"
TEXT = "text"
HEADING = "heading"
LIST = "list"
QUOTE_LINE = "quote"
CODE = "code"
FENCE_LINE = "fence"
HTML = "html"
RULE = "rule"
TABLE_HEADER = "table_header"
TABLE_DELIMITER = "table_delimiter"
TABLE_ROW = "table_row"

CONTAINED = frozenset({QUOTE_LINE, CODE, FENCE_LINE, HTML, RULE, BLANK})


@dataclass(frozen=True)
class Line:
    """Одна физическая строка документа в установленном блочном контексте."""

    number: int
    source: str
    text: str
    kind: str
    level: int = 0
    name: str = ""
    cells: tuple[str, ...] = ()
    masked_cells: tuple[str, ...] = ()

    @property
    def visible(self) -> bool:
        """Строка отображается как текст, заголовок, пункт списка или таблица."""
        return self.kind not in CONTAINED


@dataclass(frozen=True)
class Section:
    """Раздел второго уровня: имя заголовка и строки его содержимого."""

    name: str
    heading_line: int
    lines: tuple[Line, ...] = ()

    @property
    def content(self) -> str:
        return "\n".join(line.text if line.visible else "" for line in self.lines)


def normalize(text: str) -> str:
    """Привести переводы строк к LF; длина считается по кодовым точкам."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _indent(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def _unescaped_bars(text: str) -> list[int]:
    """Позиции «|», непосредственно перед которыми нет обратной косой черты."""
    return [
        index
        for index, char in enumerate(text)
        if char == "|" and (not index or text[index - 1] != "\\")
    ]


def _cell_spans(line: str) -> list[tuple[int, int]] | None:
    """Границы исходных ячеек; необязательный внешний «|» ячейку не создаёт."""
    if not _unescaped_bars(line):
        return None
    start, end = 0, len(line)
    while start < end and line[start].isspace():
        start += 1
    while end > start and line[end - 1].isspace():
        end -= 1
    if line[start:end].startswith("|"):
        start += 1
    if line[start:end].endswith("|") and not line[start:end].endswith("\\|"):
        end -= 1
    spans: list[tuple[int, int]] = []
    cell_start = start
    for position in range(start, end):
        if line[position] == "|" and (not position or line[position - 1] != "\\"):
            spans.append((cell_start, position))
            cell_start = position + 1
    spans.append((cell_start, end))
    return spans


def table_cells(line: str) -> tuple[str, ...] | None:
    """Исходные ячейки строки таблицы или None, если строка ею быть не может."""
    if _indent(line) > 3:
        return None
    spans = _cell_spans(line)
    if spans is None:
        return None
    return tuple(line[start:end].strip() for start, end in spans)


def _masked_cells(source: str, masked: str) -> tuple[str, ...]:
    return tuple(masked[start:end].strip() for start, end in _cell_spans(source) or ())


def _delimiter_row(cells: tuple[str, ...] | None) -> bool:
    return bool(cells) and all(DELIMITER_CELL.match(cell) for cell in cells)


def heading_name(content: str | None) -> str:
    """Имя ATX-заголовка без закрывающей последовательности «#»."""
    return re.sub(r"[ \t]+#+[ \t]*$", "", content or "").strip()


def closes_fence(line: str, char: str, length: int, limit: int = 3) -> bool:
    """Строка закрывает ограждённый блок того же символа и достаточной длины."""
    expanded = line.expandtabs(4)
    if _indent(line) > limit:
        return False
    close = FENCE_CLOSE.match(expanded)
    return bool(close and close.group(1)[0] == char and len(close.group(1)) >= length)


def _fence_open(line: str) -> tuple[str, int] | None:
    """Символ и длина открывающего маркера ограждения."""
    opening = FENCE.match(line.expandtabs(4))
    if not opening:
        return None
    token = opening.group(1)
    # У backtick-fence информационная строка не может содержать обратную кавычку.
    if token[0] == "`" and "`" in opening.group(2):
        return None
    return token[0], len(token)


def _html_start(line: str) -> str | None:
    for end_kind, pattern in _HTML_START:
        if pattern.match(line):
            return end_kind
    return None


def _html_ends(end_kind: str, line: str) -> bool:
    return bool(_HTML_END[end_kind].search(line))


def _code_spans(text: str) -> list[tuple[int, int]]:
    """Границы inline-кода: серия обратных кавычек и равная ей закрывающая."""
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(text):
        start = text.find("`", index)
        if start < 0:
            break
        opening = len(text[start:]) - len(text[start:].lstrip("`"))
        position = start + opening
        closed = False
        while position < len(text):
            closing = text.find("`" * opening, position)
            if closing < 0:
                break
            run = len(text[closing:]) - len(text[closing:].lstrip("`"))
            if run == opening:
                spans.append((start, closing + opening))
                index = closing + opening
                closed = True
                break
            position = closing + run
        if not closed:
            index = start + opening
    return spans


def _mask_comments(raw: str, open_comment: bool) -> tuple[str, bool]:
    """Заменить HTML-комментарии пробелами, сохранив длину и позиции символов.

    Буквальный `<!--` внутри inline-кода комментарий не открывает.
    """
    chars = list(raw)
    spans = [] if open_comment else _code_spans(raw)
    position = 0
    while position < len(raw):
        if open_comment:
            end = _HTML_END["comment"].search(raw, position)
            if end is None:
                chars[position:] = " " * (len(chars) - position)
                return "".join(chars), True
            chars[position : end.end()] = " " * (end.end() - position)
            open_comment = False
            position = end.end()
            continue
        start = raw.find("<!--", position)
        if start < 0:
            break
        literal = next((end for begin, end in spans if begin <= start < end), None)
        if literal is not None:
            position = literal
            continue
        open_comment = True
        position = start
    return "".join(chars), open_comment


def _ordered_marker(marker: re.Match[str]) -> int | None:
    token = marker.group(2)
    return int(token[:-1]) if token[0].isdigit() else None


def _block_start(line: str) -> bool:
    """Строка начинает новый блочный элемент и прерывает цитату или таблицу."""
    expanded = line.expandtabs(4)
    return bool(
        ATX.match(expanded)
        or _fence_open(expanded)
        or _html_start(expanded)
        or LIST_MARKER.match(expanded)
        or HORIZONTAL_RULE.match(expanded)
        or QUOTE.match(expanded)
    )


def _line(
    number: int,
    raw: str,
    masked: str,
    kind: str,
    level: int = 0,
    name: str = "",
    cells: tuple[str, ...] = (),
    masked_cells: tuple[str, ...] = (),
) -> Line:
    return Line(
        number=number,
        source=raw,
        text=masked.strip(),
        kind=kind,
        level=level,
        name=name,
        cells=cells,
        masked_cells=masked_cells,
    )


def _row(number: int, raw: str, masked: str, kind: str) -> Line:
    return _line(
        number,
        raw,
        masked,
        kind,
        cells=table_cells(raw) or (),
        masked_cells=_masked_cells(raw, masked),
    )


def parse(body: str) -> list[Line]:
    """Единый разбор документа: по одной записи на физическую строку."""
    source = normalize(body).split("\n")
    lines: list[Line] = []
    fence: tuple[str, int, int] | None = None
    html: str | None = None
    comment = False
    quote = False
    lists: list[int] = []
    table = False
    expected_delimiter = False
    previous = BLANK
    index = 0
    while index < len(source):
        raw = source[index]
        number = index + 1
        expanded = raw.expandtabs(4)
        index += 1

        if fence is not None:
            char, length, limit = fence
            if closes_fence(raw, char, length, limit):
                fence = None
            lines.append(_line(number, raw, raw, FENCE_LINE))
            previous = FENCE_LINE
            continue

        if html is not None and (html != "blank" or expanded.strip()):
            lines.append(_line(number, raw, raw, HTML))
            if html != "blank" and _html_ends(html, expanded):
                html = None
            previous = HTML
            continue
        if html is not None:
            html = None

        masked, comment = _mask_comments(raw, comment)
        text = masked.strip()
        if not text:
            lines.append(Line(number=number, source=raw, text="", kind=BLANK))
            table = False
            expected_delimiter = False
            quote = False
            previous = BLANK
            continue

        indent = _indent(raw)
        if quote:
            if QUOTE.match(masked):
                lines.append(_line(number, raw, masked, QUOTE_LINE))
                previous = QUOTE_LINE
                continue
            if not _block_start(masked):
                # Ленивое продолжение абзаца цитаты остаётся внутри цитаты.
                lines.append(_line(number, raw, masked, QUOTE_LINE))
                previous = QUOTE_LINE
                continue
            quote = False

        while lists and indent < lists[-1]:
            lists.pop()
        marker = LIST_MARKER.match(expanded)
        if marker and previous == TEXT and _ordered_marker(marker) not in (None, 1):
            # Нумерованный пункт с номером ≠ 1 не прерывает абзац: это текст.
            marker = None
        elif marker:
            while lists and len(marker.group(1)) < lists[-1]:
                lists.pop()
            lists.append(len(marker.group(0)))
            table = False

        base = lists[-1] if lists else 0
        relative = expanded[base:] if len(expanded) >= base else ""
        opening = _fence_open(relative)
        if opening is not None:
            fence = (opening[0], opening[1], base + 3)
            table = False
            lines.append(_line(number, raw, masked, FENCE_LINE))
            previous = FENCE_LINE
            continue

        end_kind = _html_start(relative)
        if end_kind is not None and not (previous == TEXT and end_kind == "blank"):
            # Типы 1–5 прерывают абзац, типы 6–7 открываются только на его границе.
            if end_kind == "blank" or not _html_ends(end_kind, relative):
                html = end_kind
            table = False
            lines.append(_line(number, raw, raw, HTML))
            previous = HTML
            continue

        in_container = bool(lists) and indent >= lists[-1]
        if not in_container:
            if expected_delimiter:
                lines.append(_row(number, raw, masked, TABLE_DELIMITER))
                expected_delimiter = False
                previous = TABLE_DELIMITER
                continue
            cells = table_cells(raw)
            if cells is not None and previous != TEXT:
                following = table_cells(source[index]) if index < len(source) else None
                if _delimiter_row(following):
                    table = len(cells) == len(following or ())
                    lines.append(_row(number, raw, masked, TABLE_HEADER))
                    expected_delimiter = True
                    previous = TABLE_HEADER
                    continue
            if table:
                if not _block_start(raw):
                    lines.append(
                        _row(number, raw, masked, TABLE_ROW)
                        if cells is not None
                        else Line(number=number, source=raw, text=text, kind=TABLE_ROW)
                    )
                    previous = TABLE_ROW
                    continue
                table = False
            if cells is not None and _delimiter_row(cells):
                lines.append(_row(number, raw, masked, TABLE_DELIMITER))
                previous = TABLE_DELIMITER
                continue
            match = ATX.match(expanded)
            if match:
                table = False
                lines.append(
                    _line(
                        number,
                        raw,
                        masked,
                        HEADING,
                        level=len(match.group(1)),
                        name=heading_name(match.group(2)),
                    )
                )
                previous = HEADING
                continue
            if HORIZONTAL_RULE.match(expanded):
                table = False
                lines.append(_line(number, raw, masked, RULE))
                previous = RULE
                continue
            if QUOTE.match(masked):
                table = False
                quote = True
                lines.append(_line(number, raw, masked, QUOTE_LINE))
                previous = QUOTE_LINE
                continue
        if marker is not None or in_container:
            lines.append(Line(number=number, source=raw, text=text, kind=LIST))
            previous = LIST
            continue
        if indent >= 4 and previous != TEXT:
            # Отступный код открывается только на границе блока, а не посреди абзаца.
            lines.append(Line(number=number, source=raw, text=text, kind=CODE))
            previous = CODE
            continue
        lines.append(Line(number=number, source=raw, text=text, kind=TEXT))
        previous = TEXT
    return lines


def split_sections(lines: list[Line]) -> list[Section]:
    """Разбить разобранные строки на разделы видимых заголовков второго уровня."""
    starts = [
        (position, line)
        for position, line in enumerate(lines)
        if line.kind == HEADING and line.level == 2
    ]
    result: list[Section] = []
    for position, (start, line) in enumerate(starts):
        stop = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        result.append(Section(line.name, line.number, tuple(lines[start + 1 : stop])))
    return result


def visible_lines(body: str) -> list[str]:
    """Текст, который GitHub показывает вне комментариев, кода, цитат и HTML-блоков.

    Число строк сохраняется: скрытая конструкция заменяется пустой строкой,
    поэтому номер строки в диагностике остаётся исходным.
    """
    return [line.text if line.visible else "" for line in parse(body)]


def field_line(text: str) -> tuple[str, str] | None:
    """Разобрать строку «Имя: значение»; вернуть имя и значение."""
    match = FIELD.match(text.strip())
    if not match:
        return None
    value = match.group("value").strip().strip("*`").strip()
    return match.group("name").strip(), value


def fields(lines: tuple[Line, ...] | list[Line]) -> dict[str, list[str]]:
    """Значения полей из подходящего видимого контекста раздела.

    Поля поставляют обычный текст и пункты списка. Код, цитаты, HTML-блоки и
    таблицы (в том числе без внешних «|») полей не поставляют: совпадение
    регулярного выражения в произвольном тексте не является полем.
    """
    found: dict[str, list[str]] = {}
    for line in lines:
        if line.kind not in (TEXT, LIST):
            continue
        parsed = field_line(line.text)
        if parsed is not None:
            found.setdefault(parsed[0], []).append(parsed[1])
    return found


def scenario_blocks(lines: tuple[Line, ...] | list[Line]) -> list[tuple[str, list[Line]]]:
    """Блоки `### …` отдельных сценариев производительности по порядку."""
    blocks: list[tuple[str, list[Line]]] = []
    for line in lines:
        if line.kind == HEADING and line.level == 3:
            blocks.append((line.name, []))
        elif blocks:
            blocks[-1][1].append(line)
    return blocks
