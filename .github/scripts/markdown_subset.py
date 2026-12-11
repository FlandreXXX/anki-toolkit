#!/usr/bin/env python3
"""Общий разбор Markdown-подмножества для проверок публикаций.

Поддерживается ровно то, что требуется контрактам описания PR и отчёта
CodeRabbit: ATX- и Setext-заголовки, ограждённый и отступный код,
HTML-комментарии и HTML-блоки, цитаты, списки, GFM-таблицы и абзацы. Это не
универсальный Markdown-движок: конструкция вне подмножества не принимается за
структуру молча.

Классификация блочных конструкций одна на всех потребителей: заголовки,
видимый текст, таблицы и правило физических строк используют один разбор, а
различаются только критериями допустимости. Исходная строка сохраняется рядом
с её видимым текстом: по GFM границы ячеек таблицы находятся до обработки
встроенной разметки.

Перенесено и адаптировано из `anki-deck-toolkit` (ревизия 0ffbb13), GNU AGPL v3.
"""

import re
from dataclasses import dataclass, replace

# Заголовок ATX: до трёх пробелов отступа, 1–6 «#», затем пробел или конец строки.
ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
# Ограждённый код: маркер и необязательная информационная строка.
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
# Голый маркер закрытия: применяется к строке без ведущих пробелов, а их
# допустимый отступ проверяется отдельно с учётом контейнера.
FENCE_CLOSE = re.compile(r"^(`{3,}|~{3,})[ \t]*$")
LIST_MARKER = re.compile(r"^( {0,3})((?:[-*+]|(?:\d{1,9}[.)])))[ \t]+")
HORIZONTAL_RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
# Подчёркивание Setext: «=» или «-» после абзаца делают его заголовком.
SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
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
# Прерывать абзац могут типы 1–6, тип 7 — нет.
_HTML_START = (
    (
        "tag",
        True,
        re.compile(r"^ {0,3}<(?:script|pre|style|textarea)(?:[ \t>]|$)", re.IGNORECASE),
    ),
    ("comment", True, re.compile(r"^ {0,3}<!--")),
    ("pi", True, re.compile(r"^ {0,3}<\?")),
    ("cdata", True, re.compile(r"^ {0,3}<!\[CDATA\[")),
    ("decl", True, re.compile(r"^ {0,3}<![A-Za-z]")),
    (
        "blank",
        True,
        re.compile(r"^ {0,3}</?(?:" + _BLOCK_TAG_NAMES + r")(?:[ \t]|/?>|$)", re.IGNORECASE),
    ),
    (
        "blank",
        False,
        re.compile(r"^ {0,3}</?[A-Za-z][A-Za-z0-9-]*(?:[ \t][^<>]*)?/?>[ \t]*$"),
    ),
)
_HTML_END = {
    "tag": re.compile(r"</(?:script|pre|style|textarea)[ \t]*>", re.IGNORECASE),
    "pi": re.compile(r"\?>"),
    "cdata": re.compile(r"\]\]>"),
    "decl": re.compile(r">"),
}
# Структуру Markdown определяет GFM: комментарий завершается только на `-->`.
COMMENT_END = "-->"
# Браузер завершает комментарий и на `--!>`: для валидатора это неоднозначность.
BROWSER_COMMENT_END = "--!>"

BLANK = "blank"
TEXT = "text"
HEADING = "heading"
SETEXT_HEADING = "setext_heading"
SETEXT_LINE = "setext_line"
LIST = "list"
QUOTE_LINE = "quote"
CODE = "code"
FENCE_LINE = "fence"
HTML = "html"
RULE = "rule"
TABLE_HEADER = "table_header"
TABLE_DELIMITER = "table_delimiter"
TABLE_ROW = "table_row"

CONTAINED = frozenset({QUOTE_LINE, CODE, FENCE_LINE, HTML, RULE, SETEXT_LINE, BLANK})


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
    ambiguous: bool = False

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


def closes_fence(line: str, char: str, length: int, base: int = 0) -> bool:
    """Строка закрывает ограждённый блок того же символа и достаточной длины.

    ``base`` — отступ содержимого контейнера, в котором открыт блок: закрывающий
    маркер может быть сдвинут на три пробела относительно него, а не только
    относительно начала строки.
    """
    expanded = line.expandtabs(4)
    stripped = expanded.lstrip(" ")
    indent = len(expanded) - len(stripped)
    if not (indent <= 3 or base <= indent <= base + 3):
        return False
    close = FENCE_CLOSE.match(stripped)
    return bool(close and close.group(1)[0] == char and len(close.group(1)) >= length)


def _fence_open(line: str) -> tuple[str, int] | None:
    """Символ и длина открывающего маркера ограждения."""
    opening = FENCE.match(line.expandtabs(4))
    if not opening:
        return None
    token = opening.group(1)
    # В блоке с обратными кавычками информационная строка не содержит такую кавычку.
    if token[0] == "`" and "`" in opening.group(2):
        return None
    return token[0], len(token)


def _html_start(line: str) -> tuple[str, bool] | None:
    """Вид завершения HTML-блока и признак допустимого прерывания абзаца."""
    for end_kind, interrupt, pattern in _HTML_START:
        if pattern.match(line):
            return end_kind, interrupt
    return None


def _html_ends(end_kind: str, line: str) -> bool:
    if end_kind == "comment":
        return COMMENT_END in line
    return bool(_HTML_END[end_kind].search(line))


def _code_spans(text: str) -> list[tuple[int, int]]:
    """Границы встроенного кода: серия обратных кавычек и равная ей закрывающая."""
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


def _mask_comments(raw: str) -> tuple[str, bool, bool]:
    """Скрыть комментарии одной строки.

    Возвращает видимый текст, признак незакрытого комментария и признак
    неоднозначного терминатора `--!>`, который браузер принимает, а GFM нет.
    Буквальный `<!--` во встроенном коде комментарий не открывает.
    """
    chars = list(raw)
    spans = _code_spans(raw)
    position = 0
    ambiguous = False
    while position < len(raw):
        start = raw.find("<!--", position)
        if start < 0:
            break
        literal = next((end for begin, end in spans if begin <= start < end), None)
        if literal is not None:
            position = literal
            continue
        end = raw.find(COMMENT_END, start + 4)
        tail = raw[start : end if end >= 0 else len(raw)]
        ambiguous = ambiguous or BROWSER_COMMENT_END in tail
        if end < 0:
            chars[start:] = " " * (len(chars) - start)
            return "".join(chars), True, ambiguous
        chars[start : end + 3] = " " * (end + 3 - start)
        position = end + 3
    return "".join(chars), False, ambiguous


def _ordered_marker(marker: re.Match[str]) -> int | None:
    token = marker.group(2)
    return int(token[:-1]) if token[0].isdigit() else None


def _block_start(line: str) -> bool:
    """Строка начинает новый блочный элемент и прерывает цитату, список или таблицу."""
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
    ambiguous: bool = False,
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
        ambiguous=ambiguous,
    )


def _row(number: int, raw: str, masked: str, kind: str, ambiguous: bool = False) -> Line:
    return _line(
        number,
        raw,
        masked,
        kind,
        cells=table_cells(raw) or (),
        masked_cells=_masked_cells(raw, masked),
        ambiguous=ambiguous,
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
    text_run = 0
    index = 0
    while index < len(source):
        raw = source[index]
        number = index + 1
        expanded = raw.expandtabs(4)
        index += 1

        # Ограждённый код: содержимое буквально, комментарии не разбираются.
        if fence is not None:
            char, length, base = fence
            if closes_fence(expanded, char, length, base):
                fence = None
            lines.append(_line(number, raw, raw, FENCE_LINE))
            previous = FENCE_LINE
            continue

        # HTML-блок: типы 1–5 завершаются своим маркером, типы 6–7 — пустой строкой.
        if html is not None and (html != "blank" or expanded.strip()):
            lines.append(_line(number, raw, raw, HTML))
            if html != "blank" and _html_ends(html, expanded):
                html = None
            previous = HTML
            continue
        if html is not None:
            html = None

        # Комментарий, открытый на предыдущей строке, скрывает строку целиком:
        # по GFM вся строка с терминатором принадлежит HTML-блоку.
        if comment:
            closed = COMMENT_END in raw
            stop = raw.find(COMMENT_END)
            ambiguous = BROWSER_COMMENT_END in (raw if stop < 0 else raw[:stop])
            if not closed and lists and _indent(raw) < lists[-1]:
                # Комментарий внутри пункта списка заканчивается вместе с контейнером.
                comment = False
            else:
                lines.append(
                    Line(number=number, source=raw, text="", kind=BLANK, ambiguous=ambiguous)
                )
                comment = not closed
                table = False
                expected_delimiter = False
                quote = False
                previous = BLANK
                continue

        if not expanded.strip():
            lines.append(Line(number=number, source=raw, text="", kind=BLANK))
            comment = False
            table = False
            expected_delimiter = False
            quote = False
            previous = BLANK
            continue

        indent = _indent(raw)

        # Цитата: её содержимое скрыто, а встроенные комментарии в ней не
        # распространяются на остальной документ.
        if quote:
            if QUOTE.match(expanded):
                lines.append(_line(number, raw, expanded, QUOTE_LINE))
                previous = QUOTE_LINE
                continue
            if not _block_start(expanded):
                # Ленивое продолжение абзаца цитаты остаётся внутри цитаты.
                lines.append(_line(number, raw, expanded, QUOTE_LINE))
                previous = QUOTE_LINE
                continue
            quote = False

        # Границы списка: ленивое продолжение пункта сохраняет контейнер.
        marker = LIST_MARKER.match(expanded)
        if marker and previous == TEXT and _ordered_marker(marker) not in (None, 1):
            # Нумерованный пункт с номером ≠ 1 не прерывает абзац: это текст.
            marker = None
        lazy = marker is None and previous == LIST and not _block_start(expanded)
        if marker is None and not lazy:
            while lists and indent < lists[-1]:
                lists.pop()
        if marker:
            while lists and len(marker.group(1)) < lists[-1]:
                lists.pop()
            lists.append(len(marker.group(0)))
            table = False
        base = lists[-1] if lists else 0
        # Содержимое пункта начинается сразу после маркера, у продолжения — после
        # отступа контейнера; ленивая строка остаётся без относительного среза.
        relative = expanded[base:] if marker is not None or indent >= base else expanded
        in_container = bool(lists) and (indent >= lists[-1] or lazy)

        # Ограждение распознаётся до маскировки: информационная строка буквальна.
        opening = _fence_open(relative)
        if opening is not None:
            fence = (opening[0], opening[1], base)
            table = False
            lines.append(_line(number, raw, raw, FENCE_LINE))
            previous = FENCE_LINE
            continue

        # Отступный код тоже распознаётся до маскировки: `<!--` в нём буквален.
        if indent >= base + 4 and previous not in (TEXT, LIST):
            table = False
            lines.append(Line(number=number, source=raw, text=raw.strip(), kind=CODE))
            previous = CODE
            continue

        masked, opened, ambiguous = _mask_comments(raw)
        comment = opened
        masked_expanded = masked.expandtabs(4)
        relative_masked = masked_expanded[base:] if indent >= base else masked_expanded
        if not masked.strip():
            lines.append(Line(number=number, source=raw, text="", kind=BLANK, ambiguous=ambiguous))
            table = False
            expected_delimiter = False
            previous = BLANK
            continue
        text = masked.strip()

        # HTML-блок: типы 1–6 прерывают абзац, тип 7 — только на его границе.
        start = _html_start(relative_masked)
        if start is not None and (start[1] or previous != TEXT):
            end_kind = start[0]
            if end_kind == "blank" or not _html_ends(end_kind, relative_masked):
                html = end_kind
            table = False
            lines.append(_line(number, raw, raw, HTML, ambiguous=ambiguous))
            previous = HTML
            continue

        if not in_container:
            if expected_delimiter:
                lines.append(_row(number, raw, masked, TABLE_DELIMITER, ambiguous))
                expected_delimiter = False
                previous = TABLE_DELIMITER
                continue
            cells = table_cells(raw)
            if cells is not None and previous != TEXT:
                following = table_cells(source[index]) if index < len(source) else None
                if _delimiter_row(following):
                    table = len(cells) == len(following or ())
                    lines.append(_row(number, raw, masked, TABLE_HEADER, ambiguous))
                    expected_delimiter = True
                    previous = TABLE_HEADER
                    continue
            if table:
                if not _block_start(masked):
                    lines.append(
                        _row(number, raw, masked, TABLE_ROW, ambiguous)
                        if cells is not None
                        else Line(
                            number=number,
                            source=raw,
                            text=text,
                            kind=TABLE_ROW,
                            ambiguous=ambiguous,
                        )
                    )
                    previous = TABLE_ROW
                    continue
                table = False
            if cells is not None and _delimiter_row(cells):
                lines.append(_row(number, raw, masked, TABLE_DELIMITER, ambiguous))
                previous = TABLE_DELIMITER
                continue
            match = ATX.match(masked_expanded)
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
                        ambiguous=ambiguous,
                    )
                )
                previous = HEADING
                continue
            if previous == TEXT and SETEXT.match(masked_expanded):
                # Подчёркивание Setext превращает текущий абзац в заголовок.
                for position in range(text_run, len(lines)):
                    lines[position] = replace(lines[position], kind=SETEXT_HEADING)
                table = False
                lines.append(_line(number, raw, masked, SETEXT_LINE, ambiguous=ambiguous))
                previous = SETEXT_LINE
                continue
            if HORIZONTAL_RULE.match(masked_expanded):
                table = False
                lines.append(_line(number, raw, masked, RULE, ambiguous=ambiguous))
                previous = RULE
                continue
            if QUOTE.match(masked):
                table = False
                quote = True
                lines.append(_line(number, raw, masked, QUOTE_LINE, ambiguous=ambiguous))
                previous = QUOTE_LINE
                continue
        if marker is not None or in_container:
            lines.append(
                Line(
                    number=number,
                    source=raw,
                    text=text,
                    kind=LIST,
                    ambiguous=ambiguous,
                )
            )
            previous = LIST
            continue
        if previous != TEXT:
            text_run = len(lines)
        lines.append(Line(number=number, source=raw, text=text, kind=TEXT, ambiguous=ambiguous))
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


def ambiguous_lines(lines: list[Line]) -> list[int]:
    """Строки с конструкцией, которую GFM и браузер разбирают по-разному."""
    return [line.number for line in lines if line.ambiguous]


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
