#!/usr/bin/env python3
"""Общий разбор Markdown-подмножества для проверок публикаций.

Поддерживается ровно то, что требуется контрактам описания PR и отчёта
CodeRabbit: ATX- и Setext-заголовки, ограждённый и отступный код,
HTML-комментарии и HTML-блоки, цитаты, списки, GFM-таблицы и абзацы. Это не
универсальный Markdown-движок: конструкция вне подмножества не принимается за
структуру молча.

Тип блока и контекст контейнера хранятся независимо: `Line.kind` описывает
абзац, заголовок, таблицу, код или HTML, а `Line.context` — вложенность цитат и
пунктов списка. Один и тот же тип внутри контейнера не поставляет
верхнеуровневую структуру, но сохраняет собственные правила видимости.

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
# Голый маркер закрытия: применяется к строке без ведущих пробелов.
FENCE_CLOSE = re.compile(r"^(`{3,}|~{3,})[ \t]*$")
LIST_MARKER = re.compile(r"^( {0,3})((?:[-*+]|(?:\d{1,9}[.)])))([ \t]+)")
HORIZONTAL_RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
# Подчёркивание Setext: «=» или «-» после абзаца делают его заголовком.
SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
QUOTE = re.compile(r"^ {0,3}>")
# Префикс цитаты вместе с одним необязательным пробелом после «>».
QUOTE_INNER = re.compile(r"^ {0,3}> ?")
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
CODE = "code"
FENCE_LINE = "fence"
HTML = "html"
RULE = "rule"
TABLE_HEADER = "table_header"
TABLE_DELIMITER = "table_delimiter"
TABLE_ROW = "table_row"

CONTAINED = frozenset({CODE, FENCE_LINE, HTML, RULE, SETEXT_LINE, BLANK})
TOP = ()


@dataclass(frozen=True)
class Line:
    """Одна физическая строка документа в установленном блочном контексте."""

    number: int
    source: str
    text: str
    kind: str
    context: tuple[str, ...] = TOP
    level: int = 0
    name: str = ""
    cells: tuple[str, ...] = ()
    masked_cells: tuple[str, ...] = ()
    ambiguous: bool = False
    # Комментарий, завершённый выходом из контейнера: GitHub может скрыть
    # остаток документа, поэтому это неоднозначная конструкция.
    unterminated: bool = False
    # Строка открывает HTML-блок, а не продолжает уже открытый.
    html_start: bool = False

    @property
    def visible(self) -> bool:
        """Строка отображается как текст, заголовок или таблица."""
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


@dataclass(frozen=True)
class _Frame:
    """Контейнер строки: цитата либо пункт списка с отступом содержимого."""

    kind: str
    indent: int = 0


@dataclass(frozen=True)
class _Block:
    """Активный вложенный блок и контейнер, в котором он открыт."""

    kind: str
    frames: tuple[_Frame, ...]
    start: int
    fence: tuple[str, int] = ("", 0)
    html: str = ""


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


def closes_fence(line: str, char: str, length: int) -> bool:
    """Строка закрывает ограждённый блок того же символа и достаточной длины."""
    stripped = line.lstrip(" ")
    if len(line) - len(stripped) > 3:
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


def _content_start(marker: re.Match[str]) -> int:
    """Смещение содержимого пункта: 1–4 пробела после маркера, иначе один."""
    spacing = len(marker.group(3))
    return len(marker.group(1)) + len(marker.group(2)) + (spacing if spacing <= 4 else 1)


def _block_start(line: str) -> bool:
    """Строка начинает новый блочный элемент и прерывает таблицу."""
    expanded = line.expandtabs(4)
    return bool(
        ATX.match(expanded)
        or _fence_open(expanded)
        or _html_start(expanded)
        or LIST_MARKER.match(expanded)
        or HORIZONTAL_RULE.match(expanded)
        or QUOTE.match(expanded)
    )


def _interrupts_paragraph(line: str) -> bool:
    """Строка прерывает текущий абзац; тип 7 HTML и номер списка ≠ 1 — нет."""
    expanded = line.expandtabs(4)
    marker = LIST_MARKER.match(expanded)
    if marker is not None:
        return _ordered_marker(marker) in (None, 1)
    start = _html_start(expanded)
    return bool(
        ATX.match(expanded)
        or _fence_open(expanded)
        or (start is not None and start[1])
        or HORIZONTAL_RULE.match(expanded)
        or SETEXT.match(expanded)
        or QUOTE.match(expanded)
    )


def _match_frames(expanded: str, frames: tuple[_Frame, ...]) -> tuple[int, int]:
    """Сопоставить строку контейнерам: позиция содержимого и число совпадений."""
    position = 0
    for index, frame in enumerate(frames):
        rest = expanded[position:]
        if frame.kind == "quote":
            marker = QUOTE_INNER.match(rest)
            if marker is None:
                return position, index
            position += marker.end()
        else:
            if rest.strip() and _indent(rest) < frame.indent:
                return position, index
            if rest.strip():
                position += frame.indent
    return position, len(frames)


def _frame_content(expanded: str, frames: tuple[_Frame, ...]) -> str | None:
    """Содержимое строки, если она целиком принадлежит указанным контейнерам."""
    position, matched = _match_frames(expanded, frames)
    return expanded[position:] if matched == len(frames) else None


def _context(frames: tuple[_Frame, ...]) -> tuple[str, ...]:
    return tuple(frame.kind for frame in frames)


def _line(
    number: int,
    raw: str,
    masked: str,
    kind: str,
    context: tuple[str, ...] = TOP,
    level: int = 0,
    name: str = "",
    cells: tuple[str, ...] = (),
    masked_cells: tuple[str, ...] = (),
    ambiguous: bool = False,
    unterminated: bool = False,
    html_start: bool = False,
) -> Line:
    return Line(
        number=number,
        source=raw,
        text=masked.strip(),
        kind=kind,
        context=context,
        level=level,
        name=name,
        cells=cells,
        masked_cells=masked_cells,
        ambiguous=ambiguous,
        unterminated=unterminated,
        html_start=html_start,
    )


def _row(
    number: int,
    raw: str,
    content: str,
    masked: str,
    kind: str,
    context: tuple[str, ...],
    ambiguous: bool = False,
) -> Line:
    return _line(
        number,
        raw,
        masked,
        kind,
        context=context,
        cells=table_cells(content) or (),
        masked_cells=_masked_cells(content, masked),
        ambiguous=ambiguous,
    )


def parse(body: str) -> list[Line]:
    """Единый разбор документа: по одной записи на физическую строку."""
    source = normalize(body).split("\n")
    lines: list[Line] = []
    frames: list[_Frame] = []
    block: _Block | None = None
    paragraph = False
    paragraph_start = 0
    table = False
    table_frames: tuple[_Frame, ...] = ()
    expected_delimiter = False
    index = 0
    while index < len(source):
        raw = source[index]
        number = index + 1
        expanded = raw.expandtabs(4)
        index += 1
        blank = not expanded.strip()

        # Активный блок продолжается только в своём контейнере: выход из него
        # завершает блок, а текущая строка обрабатывается во внешнем контексте.
        if block is not None:
            block_frames = tuple(block.frames)
            block_context = _context(block_frames)
            content = _frame_content(expanded, block.frames)
            inside = content is not None
            if inside and block.kind == "html" and block.html == "blank" and blank:
                # HTML-блок типов 6–7 завершается пустой строкой.
                inside = False
            if not inside:
                if block.kind == "comment" or (block.kind == "html" and block.html == "comment"):
                    lines[block.start] = replace(lines[block.start], unterminated=True)
                block = None
            elif block.kind == "fence":
                char, length = block.fence
                if closes_fence(content or "", char, length):
                    block = None
                lines.append(_line(number, raw, raw, FENCE_LINE, block_context))
                paragraph = False
                continue
            elif block.kind == "html":
                lines.append(_line(number, raw, raw, HTML, block_context))
                if block.html != "blank" and _html_ends(block.html, content or ""):
                    block = None
                paragraph = False
                continue
            else:
                # По GFM вся строка с терминатором принадлежит HTML-блоку.
                body_content = content or ""
                stop = body_content.find(COMMENT_END)
                tail = body_content if stop < 0 else body_content[:stop]
                ambiguous = BROWSER_COMMENT_END in tail
                lines.append(
                    Line(
                        number=number,
                        source=raw,
                        text="",
                        kind=BLANK,
                        context=block_context,
                        ambiguous=ambiguous,
                    )
                )
                if COMMENT_END in body_content:
                    block = None
                table = False
                expected_delimiter = False
                paragraph = False
                continue

        position, matched = _match_frames(expanded, frames)
        rest = expanded[position:]
        if matched < len(frames):
            if not blank and paragraph and not _interrupts_paragraph(rest):
                # Ленивое продолжение абзаца остаётся в текущем контейнере.
                masked, opened, ambiguous = _mask_comments(rest)
                text = masked.strip()
                lines.append(
                    Line(
                        number=number,
                        source=raw,
                        text=text,
                        kind=TEXT if text else BLANK,
                        context=_context(frames),
                        ambiguous=ambiguous,
                    )
                )
                if opened:
                    block = _Block("comment", tuple(frames), len(lines) - 1)
                    table = False
                if not text:
                    paragraph = False
                continue
            frames = frames[:matched]
            paragraph = False
        if blank:
            table = False
            expected_delimiter = False
            paragraph = False
            lines.append(
                Line(number=number, source=raw, text="", kind=BLANK, context=_context(frames))
            )
            continue

        # Открытая таблица получает строки только в своём контейнере; новый блок её закрывает.
        if table and _context(frames) == _context(table_frames):
            masked, opened, ambiguous = _mask_comments(rest)
            if expected_delimiter:
                cells = table_cells(rest)
                if _delimiter_row(cells):
                    lines.append(
                        _row(
                            number,
                            raw,
                            rest,
                            masked,
                            TABLE_DELIMITER,
                            _context(frames),
                            ambiguous,
                        )
                    )
                    expected_delimiter = False
                    paragraph = False
                    if opened:
                        block = _Block("comment", tuple(frames), len(lines) - 1)
                        table = False
                    continue
                expected_delimiter = False
            if not _block_start(rest):
                lines.append(
                    _row(number, raw, rest, masked, TABLE_ROW, _context(frames), ambiguous)
                )
                paragraph = False
                if opened:
                    block = _Block("comment", tuple(frames), len(lines) - 1)
                    table = False
                continue
        table = False
        expected_delimiter = False

        # Префиксы цитат и пунктов списка определяют контейнер строки.
        while True:
            marker = QUOTE_INNER.match(rest)
            if marker is not None:
                frames.append(_Frame("quote"))
                rest = rest[marker.end() :]
                paragraph = False
                continue
            marker = LIST_MARKER.match(rest)
            if marker is not None and not (paragraph and _ordered_marker(marker) not in (None, 1)):
                start = _content_start(marker)
                frames.append(_Frame("list", start))
                rest = rest[start:]
                paragraph = False
                continue
            break
        context = _context(frames)

        # Ограждение распознаётся до маскировки: информационная строка буквальна.
        opening = _fence_open(rest)
        if opening is not None:
            lines.append(_line(number, raw, raw, FENCE_LINE, context))
            block = _Block("fence", tuple(frames), len(lines) - 1, fence=opening)
            paragraph = False
            table = False
            continue

        # Отступный код тоже распознаётся до маскировки: `<!--` в нём буквален.
        if _indent(rest) >= 4 and not paragraph:
            lines.append(
                Line(number=number, source=raw, text=raw.strip(), kind=CODE, context=context)
            )
            paragraph = False
            table = False
            continue

        # HTML-блок: типы 1–6 прерывают абзац, тип 7 — только на его границе.
        # Строка, начинающаяся с комментария, тоже является HTML-блоком.
        start = _html_start(rest)
        if start is not None and (start[1] or not paragraph):
            end_kind = start[0]
            stop = rest.find(COMMENT_END)
            tail = rest if stop < 0 else rest[:stop]
            ambiguous = end_kind == "comment" and BROWSER_COMMENT_END in tail
            lines.append(
                _line(number, raw, raw, HTML, context, ambiguous=ambiguous, html_start=True)
            )
            if end_kind == "blank" or not _html_ends(end_kind, rest):
                block = _Block("html", tuple(frames), len(lines) - 1, html=end_kind)
            paragraph = False
            table = False
            continue

        masked, opened, ambiguous = _mask_comments(rest)
        if opened:
            # Незакрытый встроенный комментарий скрывает последующие строки;
            # текущая строка ещё классифицируется по видимой части.
            block = _Block("comment", tuple(frames), len(lines))
            table = False
            expected_delimiter = False
        text = masked.strip()
        if not text:
            lines.append(
                Line(
                    number=number,
                    source=raw,
                    text="",
                    kind=BLANK,
                    context=context,
                    ambiguous=ambiguous,
                )
            )
            paragraph = False
            table = False
            expected_delimiter = False
            continue

        if paragraph and SETEXT.match(masked):
            # Подчёркивание Setext превращает текущий абзац в заголовок.
            for position in range(paragraph_start, len(lines)):
                if lines[position].context == context and lines[position].kind == TEXT:
                    lines[position] = replace(lines[position], kind=SETEXT_HEADING)
            lines.append(_line(number, raw, masked, SETEXT_LINE, context, ambiguous=ambiguous))
            paragraph = False
            table = False
            continue

        match = ATX.match(masked)
        if match:
            lines.append(
                _line(
                    number,
                    raw,
                    masked,
                    HEADING,
                    context,
                    level=len(match.group(1)),
                    name=heading_name(match.group(2)),
                    ambiguous=ambiguous,
                )
            )
            paragraph = False
            table = False
            continue

        if HORIZONTAL_RULE.match(masked):
            lines.append(_line(number, raw, masked, RULE, context, ambiguous=ambiguous))
            paragraph = False
            table = False
            continue

        cells = table_cells(rest)
        if not paragraph and not opened and cells is not None:
            following_raw = source[index] if index < len(source) else ""
            following = _frame_content(following_raw.expandtabs(4), tuple(frames))
            following_cells = table_cells(following or "")
            if (
                following is not None
                and _delimiter_row(following_cells)
                and not _block_start(following or "")
            ):
                table = len(cells) == len(following_cells or ())
                table_frames = tuple(frames)
                lines.append(_row(number, raw, rest, masked, TABLE_HEADER, context, ambiguous))
                expected_delimiter = True
                paragraph = False
                continue
            if _delimiter_row(cells):
                lines.append(_row(number, raw, rest, masked, TABLE_DELIMITER, context, ambiguous))
                paragraph = False
                continue

        lines.append(
            Line(
                number=number,
                source=raw,
                text=text,
                kind=TEXT,
                context=context,
                ambiguous=ambiguous,
            )
        )
        if not paragraph:
            paragraph_start = len(lines) - 1
        paragraph = True
    return lines


def split_sections(lines: list[Line]) -> list[Section]:
    """Разбить разобранные строки на разделы видимых заголовков второго уровня."""
    starts = [
        (position, line)
        for position, line in enumerate(lines)
        if line.kind == HEADING and line.level == 2 and not line.context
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


def unterminated_lines(lines: list[Line]) -> list[int]:
    """Строки, где HTML-комментарий завершён выходом из контейнера."""
    return [line.number for line in lines if line.unterminated]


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
    таблицы (в том числе вложенные) полей не поставляют.
    """
    found: dict[str, list[str]] = {}
    for line in lines:
        if line.kind != TEXT or "quote" in line.context:
            continue
        parsed = field_line(line.text)
        if parsed is not None:
            found.setdefault(parsed[0], []).append(parsed[1])
    return found


def scenario_blocks(lines: tuple[Line, ...] | list[Line]) -> list[tuple[str, list[Line]]]:
    """Блоки `### …` отдельных сценариев производительности по порядку."""
    blocks: list[tuple[str, list[Line]]] = []
    for index, line in enumerate(lines):
        if line.kind == HEADING and line.level == 3 and not line.context:
            if not blocks and "Сценарий" in fields(lines[:index]):
                blocks.append(("", list(lines[:index])))
            blocks.append((line.name, []))
        elif blocks:
            blocks[-1][1].append(line)
    return blocks
