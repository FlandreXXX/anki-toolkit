"""Подготовка поля для общего рендера в карточке Anki Desktop."""

import json
import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Collection
from copy import copy
from dataclasses import dataclass
from html import escape, unescape
from html.parser import HTMLParser
from importlib import import_module
from pathlib import Path
from typing import Any
from uuid import uuid4

from anki_toolkit.anki import card_audio
from anki_toolkit.anki.lifetime import lifetime
from anki_toolkit.anki.localization import host_locale
from anki_toolkit.core.config import Config, DisplayConfig, default_config
from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.core.diagnostics import operation
from anki_toolkit.core.errors import ConfigError
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.lexical import ReadingLookup
from anki_toolkit.dictionaries.service import PitchSnapshot
from anki_toolkit.modules.pitch_accent import (
    Analysis,
    RequestAnalysis,
    analyze_request,
)
from anki_toolkit.modules.pitch_accent.reading import ReadingRequest, parse_request
from anki_toolkit.modules.pitch_accent.tones import Tone

_SLOT = re.compile(r"{{([^{}]+)}}|<%([^%]+)%>")
_TYPE_ANSWER = re.compile(r"\[\[type:.+?\]\]")
_TYPE_INPUT = re.compile(
    r"<center>\s*<input (?:type=text id=typeans|id='typeans' type=text)[^<>]*>\s*</center>"
)
_TYPE_CODE = "<code id=typeans>"
_SEPARATOR = "<hr id=answer>"
ASSET_NAMES = ("card-pitch.css", "card-pitch.js")
_FIELD = re.compile(r'<span data-atk-pitch-field="([^"]*)">([^<]*)</span>')
_LOG = logging.getLogger(__name__)
_DEFAULT_DISPLAY = default_config().display
_CACHE_SIZE = 256
_CACHE_TEXT_LIMIT = 4096
# Независимые пределы подготовки карточки: поля-кандидаты заметки,
# подстановки в одной стороне шаблона, запросы в одном поле и размеченные поля.
_MAX_CANDIDATE_FIELDS = 16
_MAX_TEMPLATE_SLOTS = 16
_MAX_REQUESTS_PER_FIELD = 16
_MAX_MARKED_FIELDS = 16
# Предел длины запроса тонального акцента и числа вариантов в нём.
_MAX_FIELD = 512
_MAX_PAIRS = 32
_MAX_PART = 192
# Поля длиннее этого предела без явного фильтра audio: не сканируются на
# встроенные запросы _audio; фильтр audio:Field снимает ограничение.
_MAX_INLINE_AUDIO_FIELD = 32768
_AUDIO_FILTER = "audio:"
_PITCH_GROUP = re.compile(r"\{[^{}<>]+\}")
_PITCH_READING = "ぁ-ゖァ-ヺーゝゞヽヾｦ-ﾟ,*"
_PITCH_READING_CHAR = re.compile(f"[{_PITCH_READING}]")
_AV_TAG = re.compile(r"\[sound:[^\]]+\]")


def _check_size(field: str) -> None:
    if len(field) > _MAX_FIELD or field.count(",") >= _MAX_PAIRS:
        raise ValueError("Слишком большой запрос карточки.")
    if any(len(part) > _MAX_PART for part in re.split("[,{}]", field)):
        raise ValueError("Слишком длинное чтение или написание.")


def _request(field: str) -> ReadingRequest:
    _check_size(field)
    return parse_request(field)


class _ExpansionLimit(Exception):
    pass


class _CardDictionary:
    def __init__(self, snapshot: PitchSnapshot) -> None:
        self.lookup = snapshot.lookup
        self._snapshot = snapshot

    def lookup_readings(self, term: str) -> ReadingLookup:
        result = self._snapshot.lookup_readings(term)
        if (
            len(result.readings) > 256
            or any(len(row.reading) > _MAX_PART for row in result.readings)
            or len({row.reading for row in result.readings}) > _MAX_PAIRS
        ):
            raise _ExpansionLimit
        return result


@dataclass(frozen=True, slots=True)
class CardReading:
    text: str
    morae: tuple[str, ...] = ()
    tones: tuple[Tone, ...] = ()
    following: Tone | None = None


@dataclass(frozen=True, slots=True)
class CardAnalysis:
    status: str
    readings: tuple[CardReading, ...]
    errors: tuple[ErrorKind, ...] = ()
    mode: str | None = None
    pair_statuses: tuple[str, ...] = ()


def _reading(item: Analysis) -> CardReading:
    contour = item.variants[item.selected].contour if item.selected is not None else None
    text = item.parsed.display_reading if item.parsed else item.input or ""
    if contour is None:
        return CardReading(text)
    return CardReading(
        text, tuple(mora.text for mora in item.morae), contour.tones, contour.following_tone
    )


def _analyze(field: str, snapshot: PitchSnapshot) -> CardAnalysis:
    try:
        _check_size(field)
        result = analyze_request(field, _CardDictionary(snapshot))
    except (ValueError, _ExpansionLimit):
        return CardAnalysis("limit", ())
    items = result.analyses if isinstance(result, RequestAnalysis) else (result,)
    diagnostics = (result.diagnostic, *(item.diagnostic for item in items))
    errors = tuple(
        dict.fromkeys(
            diagnostic.dictionary_kind
            for diagnostic in diagnostics
            if diagnostic is not None and diagnostic.dictionary_kind is not None
        )
    )
    if result.status == "invalid_input":
        readings = ()
    elif items:
        readings = tuple(map(_reading, items))
    elif isinstance(result, RequestAnalysis) and result.term:
        readings = (CardReading(result.term),)
    else:
        readings = ()
    return CardAnalysis(
        result.status,
        readings,
        errors,
        result.mode if isinstance(result, RequestAnalysis) else "single",
        tuple(item.status for item in items),
    )


def _fallback(field: str, readable: str) -> tuple[CardReading, ...]:
    try:
        request = _request(field)
    except ValueError:
        return (CardReading(readable),) if readable.strip() else ()
    return tuple(CardReading(pair.display_reading) for pair in request.inputs) or (
        CardReading(request.term),
    )


def pending_field(field: str, original: str) -> str:
    """Размечать только полные запросы. Второе значение сохраняет исходный HTML."""
    try:
        _request(field)
    except ValueError:
        return original
    return f'<span data-atk-pitch-field="{escape(field)}">{escape(original)}</span>'


class _Slots(HTMLParser):
    """Отмечать только текстовые позиции в результате штатной обработки секций Anki."""

    def __init__(self, html: str, token: str) -> None:
        super().__init__(convert_charrefs=False)
        self.token = token
        self.lines = [0, *(match.end() for match in re.finditer("\\n", html))]
        self.blocked: list[str] = []
        self.positions: set[int] = set()
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        foreign = tag == "span" and any(name == "data-atk-pitch-field" for name, _ in attrs)
        if foreign or tag in {
            "script",
            "style",
            "textarea",
            "title",
            "xmp",
            "iframe",
            "template",
            "noembed",
            "noframes",
            "plaintext",
            "noscript",
            "select",
            "svg",
            "math",
        }:
            self.blocked.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.blocked and self.blocked[-1] == tag and tag != "plaintext":
            self.blocked.pop()

    def handle_data(self, data: str) -> None:
        if self.blocked or self.token not in data:
            return
        line, column = self.getpos()
        self.positions.update(
            self.lines[line - 1] + column + m.start() for m in re.finditer(self.token, data)
        )


def _pitch_spans(value: str, audio: list[tuple[int, int]]) -> list[tuple[int, int, str]]:
    spans = []
    for match in _PITCH_GROUP.finditer(value):
        if value.startswith("_audio", match.end()):
            continue
        if any(match.start() < end and start < match.end() for start, end in audio):
            continue
        begin = match.start()
        while begin > 0 and _PITCH_READING_CHAR.fullmatch(value[begin - 1]):
            begin -= 1
        for start in (begin, match.start()):
            candidate = value[start : match.end()]
            try:
                _request(candidate)
            except ValueError:
                continue
            spans.append((start, match.end(), candidate))
            break
    return spans


def _mark_field(value: str, origin: str, spans: list[tuple[int, int]] | None = None) -> str:
    matches = list(card_audio.REQUEST.finditer(value))
    if not matches:
        return pending_field(value, value)
    audio = [(match.start(), match.end()) for match in matches]
    over_audio = len(matches) > _MAX_REQUESTS_PER_FIELD
    valid_audio = [not over_audio and card_audio.parse(match[0]) is not None for match in matches]
    pitches = _pitch_spans(value, audio)
    if len(pitches) > _MAX_REQUESTS_PER_FIELD:
        pitches = []
    if not any(valid_audio) and not pitches:
        return value
    entries = [
        (match.start(), match.end(), "audio", match[0], valid)
        for match, valid in zip(matches, valid_audio, strict=True)
    ]
    entries.extend((start, end, "pitch", raw, True) for start, end, raw in pitches)
    entries.sort(key=lambda entry: entry[0])
    token = uuid4().hex
    parts = []
    starts = []
    end = 0
    length = 0
    for start, finish, _kind, _raw, _valid in entries:
        parts.append(value[end:start])
        starts.append(length + start - end)
        parts.append(token)
        length += start - end + len(token)
        end = finish
    parts.append(value[end:])
    positions = _Slots("".join(parts), token).positions
    parts = []
    end = 0
    for (start, finish, kind, raw, valid), position in zip(entries, starts, strict=True):
        parts.append(value[end:start])
        if valid and position in positions:
            parts.append(_marked_field(kind, raw, origin, spans, start, finish))
        else:
            parts.append(raw)
        end = finish
    parts.append(value[end:])
    return "".join(parts)


def _marked_field(
    kind: str,
    raw: str,
    origin: str,
    spans: list[tuple[int, int]] | None,
    start: int,
    finish: int,
) -> str:
    if kind != "audio":
        return pending_field(raw, raw)
    if spans is not None:
        spans.append((start, finish))
    return f'<span data-atk-pitch-field="@{origin}">{escape(raw)}</span>'


def _slot_request(match: re.Match[str]) -> tuple[str, bool] | None:
    inner = (match[1] or match[2] or "").strip()
    audio = inner.startswith(_AUDIO_FILTER)
    name = inner.removeprefix(_AUDIO_FILTER if audio else "text:").strip()
    return (name, audio) if name else None


def _template_audio_fields(*templates: str) -> set[str]:
    return {
        parsed[0]
        for template in templates
        for match in _SLOT.finditer(template)
        if (parsed := _slot_request(match)) and parsed[1]
    }


def _audio_slot(value: str, origin: str) -> str:
    if not card_audio.parse(value):
        return value
    return f'<span data-atk-pitch-field="@{origin}">{escape(value)}</span>'


def _project(
    html: str,
    expected: str,
    token: str,
    front_token: str = "",
    audio_token: str = "",
    front_audio_token: str = "",
) -> str:
    html, front_positions = _replace_front_tokens(
        html, token, audio_token, front_token, front_audio_token
    )
    tokens = [name for name in (token, audio_token) if name and name in html]
    if not tokens or "data-atk-pitch-field" in expected:
        return expected
    if _strip_tokens(html, *tokens) != expected:
        return expected
    if sum(html.count(name) for name in tokens) > 2 * _MAX_TEMPLATE_SLOTS:
        return expected
    positions = _visible_positions(html, token, audio_token)
    pattern = _projection_pattern(token, audio_token)
    return pattern.sub(
        lambda match: _expand_slot(match, audio_token, positions, front_positions), html
    )


def _replace_front_tokens(
    html: str,
    token: str,
    audio_token: str,
    front_token: str,
    front_audio_token: str,
) -> tuple[str, set[int]]:
    positions: set[int] = set()
    for source, target in ((front_token, token), (front_audio_token, audio_token)):
        if source and target:
            positions.update(m.start() for m in re.finditer(source, html))
            html = html.replace(source, target)
    return html, positions


def _visible_positions(html: str, token: str, audio_token: str) -> set[int]:
    positions = _Slots(html, token).positions
    if audio_token:
        positions |= _Slots(html, audio_token).positions
    return positions


def _expand_slot(
    match: re.Match[str],
    audio_token: str,
    positions: set[int],
    front_positions: set[int],
) -> str:
    audio = match.group("audio") if audio_token else None
    value = audio if audio is not None else match.group("regular")
    if match.start() not in positions:
        return value
    origin = "front" if match.start() in front_positions else "audio"
    if audio is not None:
        return _audio_slot(value, origin)
    return _mark_field(value, origin)


def _strip_tokens(html: str, *tokens: str) -> str:
    for token in tokens:
        html = html.replace(token, "")
    return html


def _projection_pattern(token: str, audio_token: str) -> re.Pattern[str]:
    regular = f"{re.escape(token)}(?P<regular>.*?){re.escape(token)}"
    if not audio_token:
        return re.compile(regular, re.DOTALL)
    audio = f"{re.escape(audio_token)}(?P<audio>.*?){re.escape(audio_token)}"
    return re.compile(f"{audio}|{regular}", re.DOTALL)


def _trace_prepare(outcome: str) -> None:
    if trace := active_trace.get():
        trace.event("card", "prepare", outcome, source="anki")


def _is_audio_field(name: str, raw: str, audio_names: Collection[str]) -> bool:
    return name in audio_names or ("_audio" in raw and len(raw) <= _MAX_INLINE_AUDIO_FIELD)


def _is_pitch_request(raw: str) -> bool:
    try:
        _request(raw)
    except ValueError:
        return False
    return True


def _requests(note: Any, audio_names: Collection[str] = ()) -> set[str]:
    result = set()
    candidates = 0
    for name, raw in note.items():
        audio = _is_audio_field(name, raw, audio_names)
        if not audio and (len(raw) > _MAX_FIELD or "{" not in raw):
            continue
        candidates += 1
        if candidates > _MAX_CANDIDATE_FIELDS:
            _trace_prepare("limit")
            return set()
        if audio:
            result.add(name)
            continue
        if not _is_pitch_request(raw):
            _trace_prepare("unsupported")
            continue
        result.add(name)
    return result


def _join_nodes(nodes: list[Any], front: str | None) -> str | None:
    parts = []
    for node in nodes:
        if isinstance(node, str):
            parts.append(node)
        elif node.field_name == "FrontSide" and not node.filters and front is not None:
            parts.append(front)
        else:
            return None
    return "".join(parts)


def _sides(context: Any, template: dict[str, Any], front: Callable[[str], str]):
    """Частичный рендер стороны с той же обработкой AV-тегов, что в карточке."""
    probe = copy(context)
    probe._template = template
    template["ord"] = context.card().ord
    partial = probe._partially_render()
    front_text = None
    for question, nodes in ((True, partial.qnodes), (False, partial.anodes)):
        text = _join_nodes(nodes, front_text)
        if text is None:
            yield question, None
            continue
        text = context.col()._backend.extract_av_tags(text=text, question_side=question).text
        if question:
            front_text = front(text)
        yield question, text


def _mark_slot(match: re.Match[str], requests: set[str], token: str, audio_token: str) -> str:
    parsed = _slot_request(match)
    if not parsed or parsed[0] not in requests:
        return match[0]
    if parsed[1]:
        plain = "{{" + parsed[0] + "}}" if match.group(1) is not None else "<%" + parsed[0] + "%>"
        return audio_token + plain + audio_token
    return token + match[0] + token


def _field_slots(template: Any, name: str):
    for side in ("qfmt", "afmt"):
        text = template[side]
        for match in _SLOT.finditer(text):
            value = (match[1] or match[2]).strip()
            if value.split(":")[-1].strip() == name:
                yield side, text, match, value


def replaceable(model: Any, name: str, filtered: bool, ordinal: int, col: Any) -> bool:
    expected = ("audio:" if filtered else "") + name
    marker = uuid4().hex
    for template in model["tmpls"]:
        for side, text, match, value in _field_slots(template, name):
            if value != expected or model["type"] or template["ord"] != ordinal:
                return False
            probe = text[: match.start()] + marker + text[match.end() :]
            rendered = col._backend.extract_av_tags(text=probe, question_side=side == "qfmt").text
            if not _Slots(rendered, marker).positions:
                return False
    return True


def _marked_requests(marked: str) -> list[str]:
    return [unescape(match[2]) for match in _FIELD.finditer(marked) if match[1] == "@audio"]


def _audio_spans(value: str, filtered: bool, marked: str) -> list[tuple[int, int]]:
    if filtered:
        if card_audio.parse(value) and _audio_slot(value, "audio") == marked:
            return [(0, len(value))]
        return []
    spans: list[tuple[int, int]] = []
    if _mark_field(value, "audio", spans) == marked:
        return spans
    # Anki заменяет штатные звуковые теги до проекции, поэтому исходное
    # значение поля и размеченная сторона различаются в этих местах.
    tags = [match.span() for match in _AV_TAG.finditer(value)]
    visible = [
        (start, end)
        for start, end in spans
        if not any(start < tag_end and tag_start < end for tag_start, tag_end in tags)
    ]
    if [value[start:end] for start, end in visible] != _marked_requests(marked):
        return []
    return visible


def _annotate_slot(
    match: re.Match[str],
    requests: set[str],
    slots: list[tuple[str, bool]],
    marker: str,
    token: str,
    audio: str,
) -> str:
    parsed = _slot_request(match)
    if not parsed or parsed[0] not in requests:
        return match[0]
    slots.append(parsed)
    return f"{marker}{len(slots) - 1}:" + _mark_slot(match, requests, token, audio) + marker


def _marked_sites(
    marked: str, marker: str, slots: list[tuple[str, bool]], note: Any
) -> list[tuple[str, int, int, str, bool]]:
    found = []
    for match in re.finditer(marker + r"(\d+):(.*?)" + marker, marked, re.DOTALL):
        name, filtered = slots[int(match[1])]
        value = note[name]
        for start, end in _audio_spans(value, filtered, match[2]):
            found.append((name, start, end, value[start:end], filtered))
    return found


def audio_sites(context: Any) -> list[tuple[str, int, int, str, bool]]:
    """Сохранить привязку проекции Anki к исходным полям, не запуская чужие фильтры."""
    note = context.note()
    template = dict(context._template)
    requests = _requests(note, _template_audio_fields(template["qfmt"], template["afmt"]))
    token, audio, marker = uuid4().hex, uuid4().hex, uuid4().hex
    slots: list[tuple[str, bool]] = []
    for side in ("qfmt", "afmt"):
        template[side] = _SLOT.sub(
            lambda match: _annotate_slot(match, requests, slots, marker, token, audio),
            template[side],
        )
    counts = [template[k].count(marker) for k in ("qfmt", "afmt")]
    if _slot_outcome(counts) != "detected":
        return []
    found = []
    for _question, text in _sides(
        context, template, lambda text: _strip_tokens(text, token, audio)
    ):
        if text is None:
            continue
        raw = _strip_tokens(text, token, audio)
        marked = _project(text, raw, token, audio_token=audio)
        if _safe_slots(raw, 0, raw, marked):
            found.extend(_marked_sites(marked, marker, slots, note))
    return found


def _slot_outcome(counts: list[int]) -> str:
    if not any(counts):
        return "missing"
    if max(counts) > 2 * _MAX_TEMPLATE_SLOTS:
        return "limit"
    return "detected"


def _prepare(output: Any, context: Any) -> None:
    card = context.card()
    card._atk_fields = {}
    template = dict(context._template or card.template())
    audio_names = _template_audio_fields(template.get("qfmt", ""), template.get("afmt", ""))
    requests = _requests(context.note(), audio_names)
    if not requests:
        return
    token = uuid4().hex
    audio_token = uuid4().hex

    probe = copy(context)
    probe._template = template
    probe._template["ord"] = card.ord
    for key in ("qfmt", "afmt"):
        probe._template[key] = _SLOT.sub(
            lambda match: _mark_slot(match, requests, token, audio_token),
            probe._template[key],
        )
    counts = [
        probe._template[key].count(token) + probe._template[key].count(audio_token)
        for key in ("qfmt", "afmt")
    ]
    outcome = _slot_outcome(counts)
    if trace := active_trace.get():
        trace.event("card", "slots", outcome, source="anki", counts=[n // 2 for n in counts])
    if outcome == "detected":
        _project_sides(output, probe, card, token, audio_token)


def _projection_event(side: str, outcome: str) -> None:
    if trace := active_trace.get():
        trace.event("card", "projection", outcome, source="anki", side=side)


def _project_sides(output: Any, probe: Any, card: Any, token: str, audio_token: str) -> None:
    # Повторный запуск чужих фильтров мог бы иметь побочные эффекты.
    prepared = {}
    front_token = uuid4().hex
    front_audio_token = uuid4().hex
    for question, text in _sides(
        probe,
        probe._template,
        lambda text: text.replace(token, front_token).replace(audio_token, front_audio_token),
    ):
        key = "question_text" if question else "answer_text"
        if text is None:
            _projection_event(key, "filter")
            continue
        # FrontSide собирается до card_did_render, без вставок обработчиков вопроса.
        raw = (
            text.replace(token, "")
            .replace(audio_token, "")
            .replace(front_token, "")
            .replace(front_audio_token, "")
        )
        actual = getattr(output, key)
        start = _unique(actual, raw)
        if start is None:
            _projection_event(key, "mismatch")
            continue
        marked = _project(text, raw, token, front_token, audio_token, front_audio_token)
        if marked != raw and _safe_slots(actual, start, raw, marked):
            _projection_event(key, "marked")
            prepared[key == "answer_text"] = (raw, marked)
        else:
            _projection_event(key, "unresolved")
    card._atk_fields = prepared


def _readings_html(readings: tuple[CardReading, ...], display: DisplayConfig | None) -> str:
    parts: list[str] = []
    for row in readings:
        value = escape(row.text)
        if row.tones and display:
            payload = escape(
                json.dumps(
                    {
                        "morae": row.morae,
                        "locale": host_locale(),
                        "tones": row.tones,
                        "following": row.following,
                        "style": {
                            "highColor": display.high_tone_color,
                            "lowColor": display.low_tone_color,
                            "width": display.outline_width,
                            "radius": display.corner_radius,
                            "padding": display.padding,
                            "fontScale": display.font_scale,
                            "adaptive": [
                                key
                                for key, name in (
                                    ("width", "outline_width"),
                                    ("radius", "corner_radius"),
                                    ("padding", "padding"),
                                )
                                if getattr(display, name) == getattr(_DEFAULT_DISPLAY, name)
                            ],
                        },
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
            )
            value = (
                f'<span class="anki-toolkit-pitch" lang="ja" '
                f'data-atk-pitch="{payload}">{value}</span>'
            )
        parts.append(value)
    return " ".join(parts)


def _trace_failure(error: DictionaryError, retry: bool) -> None:
    if trace := active_trace.get():
        trace.event("card", "retry" if retry else "fallback", error.kind, source="anki")


class CardPitch:
    def __init__(self) -> None:
        self._generation: tuple[object, ...] | None = None
        self._cache: OrderedDict[str, CardAnalysis] = OrderedDict()

    def clear(self) -> None:
        self._generation = None
        if trace := active_trace.get():
            trace.event("cache", "clear", source="anki", count=len(self._cache))
        self._cache.clear()

    def analyze(self, field: str, path: Path, snapshot: PitchSnapshot) -> CardAnalysis:
        generation = (path, *snapshot.generation)
        if trace := active_trace.get():
            from hashlib import sha256

            trace.event(
                "cache",
                "generation",
                "changed" if self._generation != generation else "same",
                source="anki",
                generation=sha256(repr(snapshot.generation).encode()).hexdigest(),
            )
        if self._generation != generation:
            self.clear()
            self._generation = generation
        cached = self._cache.get(field)
        if trace:
            trace.event("cache", "lookup", "hit" if cached is not None else "miss", source="anki")
        if cached is not None:
            self._cache.move_to_end(field)
            return cached
        result = _analyze(field, snapshot)
        self._remember(field, result)
        return result

    def _remember(self, field: str, result: CardAnalysis) -> None:
        trace = active_trace.get()
        if not result.errors and (
            len(field) + sum(len(row.text) + len(row.tones) for row in result.readings)
            <= _CACHE_TEXT_LIMIT
        ):
            if trace:
                trace.event("cache", "insert", source="anki")
            self._cache[field] = result
            if len(self._cache) > _CACHE_SIZE:
                if trace:
                    trace.event("cache", "evict", "capacity", source="anki")
                self._cache.popitem(last=False)
        elif trace:
            trace.event("cache", "bypass", "error" if result.errors else "size", source="anki")

    def show(self, html: str, config: Config, path: Path) -> str:
        if not _FIELD.search(html):
            return html

        if (
            not config.pitch_accent.enabled
            or html.count('data-atk-pitch-field="') > _MAX_MARKED_FIELDS
        ):
            if trace := active_trace.get():
                trace.event(
                    "card",
                    "skip",
                    "limit" if config.pitch_accent.enabled else "disabled",
                    source="anki",
                )
            return _FIELD.sub(lambda m: unescape(m[2]), html)

        return self._show_with_retry(html, config, path)

    def _show_with_retry(self, html: str, config: Config, path: Path) -> str:
        retried = False
        while True:
            try:
                with DictionaryService(path).pitch_snapshot(timeout=0) as snapshot:
                    return _FIELD.sub(
                        lambda match: self._render_field(match, config, path, snapshot), html
                    )
            except DictionaryError as error:
                self.clear()
                retry = error.kind == ErrorKind.CONFLICT and not retried
                _trace_failure(error, retry)
                if retry:
                    retried = True
                    continue
                if error.kind != ErrorKind.STORAGE_MISSING:
                    _LOG.warning(
                        "Недоступен словарь для карточки (%s): %s", error.kind, error.message
                    )
                return _FIELD.sub(
                    lambda match: _readings_html(_fallback(*map(unescape, match.groups())), None),
                    html,
                )

    def _render_field(
        self, match: re.Match[str], config: Config, path: Path, snapshot: PitchSnapshot
    ) -> str:
        field, readable = map(unescape, match.groups())
        if trace := active_trace.get():
            with operation("card", "field", source="anki"):
                result = self.analyze(field, path, snapshot)
                trace.event(
                    "card",
                    "position",
                    result.status,
                    source="anki",
                    offset=match.start(),
                    field=field if trace.detailed else None,
                    instances=sum(bool(r.tones) for r in result.readings),
                )
        else:
            result = self.analyze(field, path, snapshot)
        if result.status == "limit":
            return readable
        for kind in result.errors:
            _LOG.warning("Ошибка словарного поиска при показе карточки (%s).", kind)
        return _readings_html(result.readings or _fallback(field, readable), config.display)


def _unique(html: str, fragment: str) -> int | None:
    start = html.find(fragment)
    if not fragment or start < 0 or html.rfind(fragment) != start:
        return None
    return start


def _safe_slots(html: str, start: int, raw: str, marked: str) -> bool:
    # Проверяем позиции в полном окружении, не передавая чужую разметку рендереру.
    token = uuid4().hex
    probe, count = _FIELD.subn(token, marked)
    if not count or _FIELD.sub(lambda match: unescape(match[2]), marked) != raw:
        return False
    document = html[:start] + probe + html[start + len(raw) :]
    return len(_Slots(document, token).positions) == count


def _confirmed_side(html: str, raw: str, marked: str) -> tuple[str, str] | None:
    if raw != html:
        try:
            prepare_text = import_module("aqt").mw.prepare_card_text_for_display
            raw, marked = prepare_text(raw), prepare_text(marked)
        except Exception:
            _LOG.exception("Не удалось сопоставить HTML карточки Anki.")
            return None
    if raw in html:
        if _TYPE_ANSWER.search(raw) and (_TYPE_INPUT.search(html) or _TYPE_CODE in html):
            return None
        return (raw, marked) if _unique(html, raw) is not None else None
    return _confirmed_type_answer_side(html, raw, marked)


def _comparison(html: str) -> str | None:
    left, _, rest = html.partition(_TYPE_CODE)
    body, end, right = rest.partition("</code>")
    if not end or html.count(_TYPE_CODE) != 1:
        return None
    if re.search(r"<(?!br>|span (?:class=type(?:Good|Bad|Missed)|id=typearrow)>|/span>)", body):
        return None
    code = _TYPE_CODE + body + end
    wrapper = re.search(r'\n<div style="[^"<>]*">$', left)
    if wrapper and right.startswith("</div>"):
        return wrapper.group() + code + "</div>"
    return code


def _type_replacement(html: str, marker: str) -> str | None:
    if control := _TYPE_INPUT.search(html):
        if _TYPE_CODE in html or _TYPE_INPUT.search(html, control.end()):
            return None
        # В reviewer переносы входят в замену, в редакторе шаблонов принадлежат шаблону.
        if control.group().startswith("<center>\n"):
            return "\n" + control.group() + "\n"
        return control.group()
    if _TYPE_CODE in html:
        return _comparison(html)
    if "id=typeans" in html or "id='typeans'" in html:
        return None
    # В предпросмотре и для пустого ответа Anki убирает маркер целиком.
    tr = import_module("aqt.reviewer").tr
    field = marker.removeprefix("[[type:").removesuffix("]]").split(":")[-1]
    for warning in (
        tr.studying_type_answer_unknown_field(val=field),
        tr.studying_please_run_toolsempty_cards(),
    ):
        if warning in html:
            return warning
    return ""


def _unique_anchors(html: str, before: str, after: str, replacement: str) -> bool:
    left, _, right = html.partition(replacement)
    before, after = before.strip(), after.strip()
    return (not before or _unique(left, before) is not None) and (
        not after or _unique(right, after) is not None
    )


def _confirmed_type_answer_side(html: str, raw: str, marked: str) -> tuple[str, str] | None:
    match = _TYPE_ANSWER.search(raw)
    if not match or _TYPE_ANSWER.search(raw, match.end()):
        return None
    marker = match.group()
    before, after = raw.split(marker)
    if not (before.strip() or after.strip()) or marked.count(marker) != 1:
        return None
    replacement = _type_replacement(html, marker)
    if replacement is None:
        return None
    gap, found, tail = after.partition(_SEPARATOR)
    if found and not gap.strip() and _TYPE_CODE in replacement:
        if html.count(_SEPARATOR) != 1 or _SEPARATOR in tail:
            return None
        raw = raw.replace(marker + gap + found, found + marker + gap)
        marked = marked.replace(marker + gap + found, found + marker + gap)
        after = gap + tail
    if replacement and not _unique_anchors(html, before, after, replacement):
        return None
    raw = raw.replace(marker, replacement)
    if _unique(html, raw) is None:
        return None
    return raw, marked.replace(marker, replacement)


def _render_side(
    html: str,
    card: Any,
    context: str,
    renderer: CardPitch,
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
    audio: card_audio.CardAudio | None = None,
) -> str:
    side = getattr(card, "_atk_fields", {}).get(context.endswith("Answer"))
    if not side:
        if trace := active_trace.get():
            trace.event("card", "confirm", "missing", source="anki")
        return html
    confirmed = _confirmed_side(html, *side)
    if confirmed is None:
        if trace := active_trace.get():
            trace.event("card", "confirm", "incompatible", source="anki")
        return html
    raw, marked = confirmed
    start = html.index(raw)
    if not _safe_slots(html, start, raw, marked):
        if trace := active_trace.get():
            trace.event("card", "confirm", "unsafe", source="anki")
        return html
    try:
        config = get_config()
    except (ConfigError, ValueError):
        _LOG.exception("Не удалось прочитать настройки рендера карточки.")
        return html
    path = get_path(config)
    if audio:
        marked = audio.buttons(card, context, marked, config, path)
    return html[:start] + renderer.show(marked, config, path) + html[start + len(raw) :]


def _show_with_trace(
    html: str,
    card: Any,
    context: str,
    renderer: CardPitch,
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
    audio: card_audio.CardAudio | None,
) -> str:
    trace = active_trace.get()
    if not trace:
        return _render_side(html, card, context, renderer, get_config, get_path, audio)
    with operation("card", "show", source="anki") as show_id:
        result = _render_side(html, card, context, renderer, get_config, get_path, audio)
        trace.event(
            "card",
            "html",
            "unchanged" if result == html else "changed",
            source="anki",
            context=context,
            **({"before": html, "after": result} if trace.detailed else {}),
        )
        trace.show.set((context, show_id))
        return result


def _show_side(
    html: str,
    card: Any,
    context: str,
    *,
    profile: object,
    renderer: CardPitch,
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
    audio: card_audio.CardAudio | None,
) -> str:
    with lifetime.use() as allowed:
        if not allowed or getattr(card, "_atk_profile", None) is not profile:
            return html
        try:
            if audio and context.startswith("clayout"):
                audio.preview(card, context.endswith("Answer"))
            return _show_with_trace(html, card, context, renderer, get_config, get_path, audio)
        except Exception:
            _LOG.exception("Не удалось отобразить подстановки карточки Anki.")
            return html


def _prepare_card(output: Any, context: Any, profile: object) -> None:
    try:
        context.card()._atk_profile = profile
        _prepare(output, context)
    except Exception:
        _LOG.exception("Не удалось определить позиции полей Anki.")


def register(
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
    asset_url: str,
    assets: Path,
    *,
    audio_packages: Path | None = None,
) -> card_audio.CardAudio | None:
    hooks = import_module("anki.hooks")
    gui = import_module("aqt.gui_hooks")
    audio = card_audio.register(gui, audio_packages) if audio_packages else None
    if audio:

        def enabled() -> bool:
            try:
                return get_config().audio.enabled
            except (ConfigError, ValueError):
                return False

        audio.enabled = enabled
    renderer = CardPitch()
    profile = object()

    def close_profile() -> None:
        nonlocal profile
        profile = object()
        renderer.clear()

    def prepare(output: Any, context: Any) -> None:
        _prepare_card(output, context, profile)

    def show(html: str, card: Any, context: str) -> str:
        return _show_side(
            html,
            card,
            context,
            profile=profile,
            renderer=renderer,
            get_config=get_config,
            get_path=get_path,
            audio=audio,
        )

    _register_assets(gui, asset_url, assets, audio)
    hooks.card_did_render.append(prepare)
    gui.card_will_show.append(show)
    gui.profile_will_close.append(close_profile)
    return audio


def _register_assets(
    gui: Any, asset_url: str, assets: Path, audio: card_audio.CardAudio | None = None
) -> None:
    contexts = (
        import_module("aqt.reviewer").Reviewer,
        import_module("aqt.browser.previewer").Previewer,
        import_module("aqt.clayout").CardLayout,
    )

    def load_assets(content: Any, context: Any) -> None:
        with lifetime.use() as allowed:
            if (
                allowed
                and isinstance(context, contexts)
                and all((assets / name).is_file() for name in ASSET_NAMES)
            ):
                if audio and isinstance(context, contexts[2]):
                    audio.layout(context)
                css, js = ASSET_NAMES
                content.css.append(f"{asset_url}/{css}")
                content.js.append(f"{asset_url}/{js}")

    gui.webview_will_set_content.append(load_assets)
