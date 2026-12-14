"""Подготовка поля для общего рендера в карточке Anki Desktop."""

import json
import logging
import re
from collections import OrderedDict
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass
from html import escape, unescape
from html.parser import HTMLParser
from importlib import import_module
from pathlib import Path
from typing import Any
from uuid import uuid4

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
ASSET_NAMES = ("card-pitch.css", "card-pitch.js")
_FIELD = re.compile(r'<span data-atk-pitch-field="([^"]*)">([^<]*)</span>')
_LOG = logging.getLogger(__name__)
_DEFAULT_DISPLAY = default_config().display
_CACHE_SIZE = 256
_CACHE_TEXT_LIMIT = 4096
_MAX_FIELDS = 16
_MAX_FIELD = 512
_MAX_PAIRS = 32
_MAX_PART = 192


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
        if tag in {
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


def _project(html: str, expected: str, token: str) -> str:
    if token not in html or "data-atk-pitch-field" in expected:
        return expected
    if html.replace(token, "") != expected:
        return expected
    if html.count(token) > 2 * _MAX_FIELDS:
        return expected
    slots = _Slots(html, token)

    def expand(match: re.Match[str]) -> str:
        value = match[1]
        if match.start() in slots.positions:
            return pending_field(value, value)
        return value

    return re.sub(token + "(.*?)" + token, expand, html, flags=re.DOTALL)


def _requests(note: Any) -> set[str]:
    result = set()
    candidates = 0
    for name, raw in note.items():
        if len(raw) > _MAX_FIELD or "{" not in raw:
            continue
        candidates += 1
        if candidates > _MAX_FIELDS:
            if trace := active_trace.get():
                trace.event("card", "prepare", "limit", source="anki")
            return set()
        try:
            _request(raw)
        except ValueError:
            if trace := active_trace.get():
                trace.event("card", "prepare", "unsupported", source="anki")
            continue
        result.add(name)
    return result


def _join_nodes(nodes: list[Any], front: str) -> str | None:
    parts = []
    for node in nodes:
        if isinstance(node, str):
            parts.append(node)
        elif node.field_name == "FrontSide" and not node.filters:
            parts.append(front)
        else:
            return None
    return "".join(parts)


def _prepare(output: Any, context: Any) -> None:
    card = context.card()
    card._atk_fields = {}
    requests = _requests(context.note())
    if not requests:
        return
    token = uuid4().hex

    def slot(match: re.Match[str]) -> str:
        name = (match[1] or match[2] or "").strip().removeprefix("text:")
        if name not in requests:
            return match[0]
        return token + match[0] + token

    probe = copy(context)
    probe._template = dict(context._template or context.card().template())
    probe._template["ord"] = card.ord
    for key in ("qfmt", "afmt"):
        probe._template[key] = _SLOT.sub(slot, probe._template[key])
    counts = [probe._template[key].count(token) for key in ("qfmt", "afmt")]
    if not any(counts):
        outcome = "missing"
    elif max(counts) > 2 * _MAX_FIELDS:
        outcome = "limit"
    else:
        outcome = "detected"
    if trace := active_trace.get():
        trace.event("card", "slots", outcome, source="anki", counts=[n // 2 for n in counts])
    if outcome == "detected":
        _project_sides(output, context, probe, card, token)


def _projection_event(side: str, outcome: str) -> None:
    if trace := active_trace.get():
        trace.event("card", "projection", outcome, source="anki", side=side)


def _project_sides(output: Any, context: Any, probe: Any, card: Any, token: str) -> None:
    # Повторный запуск чужих фильтров мог бы иметь побочные эффекты.
    partial = probe._partially_render()
    prepared = {}
    front = ""
    for key, nodes in (("question_text", partial.qnodes), ("answer_text", partial.anodes)):
        text = _join_nodes(nodes, front)
        if text is None:
            _projection_event(key, "filter")
            return
        text = (
            context.col()
            ._backend.extract_av_tags(text=text, question_side=key == "question_text")
            .text
        )
        raw = getattr(output, key)
        if text.replace(token, "") != raw:
            _projection_event(key, "mismatch")
            return
        marked = _project(text, raw, token)
        _projection_event(key, "marked" if marked != raw else "unresolved")
        if marked != raw:
            prepared[key == "answer_text"] = (raw, marked)
        front = text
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

        if not config.pitch_accent.enabled or html.count('data-atk-pitch-field="') > _MAX_FIELDS:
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


def _confirmed_side(html: str, raw: str, marked: str) -> tuple[str, str] | None:
    if html.endswith(raw):
        return raw, marked
    try:
        prepare_text = import_module("aqt").mw.prepare_card_text_for_display
        raw, marked = prepare_text(raw), prepare_text(marked)
    except Exception:
        _LOG.exception("Не удалось сопоставить HTML карточки Anki.")
        return None
    if html.endswith(raw):
        return raw, marked
    return _confirmed_type_answer_side(html, raw, marked)


def _confirmed_type_answer_side(html: str, raw: str, marked: str) -> tuple[str, str] | None:
    match = _TYPE_ANSWER.search(raw)
    marked_match = _TYPE_ANSWER.search(marked)
    if match is None or marked_match is None or marked_match.group() != match.group():
        return None
    before, after = raw[: match.start()], raw[match.end() :]
    if not html.endswith(after):
        return _confirmed_side_with_moved_answer_separator(
            html, before, after, marked, marked_match
        )
    end = len(html) - len(after) if after else len(html)
    if before:
        start = html.find(before, 0, end)
        if start < 0 or html.find(before, start + len(before), end) >= 0:
            return None
        replacement = html[start + len(before) : end]
    else:
        replacement = html[:end]
    raw = before + replacement + after
    marked = marked[: marked_match.start()] + replacement + marked[marked_match.end() :]
    return (raw, marked) if html.endswith(raw) else None


def _confirmed_side_with_moved_answer_separator(
    html: str,
    before: str,
    after: str,
    marked: str,
    marked_match: re.Match[str],
) -> tuple[str, str] | None:
    separator = "<hr id=answer>"
    marked_after = marked[marked_match.end() :]
    gap, found, rest = after.partition(separator)
    if (
        not found
        or gap.strip()
        or separator in rest
        or not marked_after.startswith(gap + separator)
    ):
        return None
    tail = gap + rest
    if tail and not html.endswith(tail):
        return None
    end = len(html) - len(tail) if tail else len(html)
    if before:
        start = html.find(before, 0, end)
        if start < 0 or html.find(before, start + len(before), end) >= 0:
            return None
    else:
        start = 0
    separator_start = html.find(separator, start + len(before), end)
    if separator_start < 0 or (before and separator_start != start + len(before)):
        return None
    if html.find(separator, separator_start + len(separator), end) >= 0:
        return None
    replacement = html[start + len(before) : end]
    raw = html[start:]
    marked = marked[: marked_match.start()] + replacement + marked_after.replace(separator, "", 1)
    return (raw, marked) if html.endswith(raw) else None


def _render_side(
    html: str,
    card: Any,
    context: str,
    renderer: CardPitch,
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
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
    try:
        config = get_config()
    except (ConfigError, ValueError):
        _LOG.exception("Не удалось прочитать настройки рендера карточки.")
        return html
    return html.removesuffix(raw) + renderer.show(marked, config, get_path(config))


def register(
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
    asset_url: str,
    assets: Path,
) -> None:
    hooks = import_module("anki.hooks")
    gui = import_module("aqt.gui_hooks")
    contexts = (
        import_module("aqt.reviewer").Reviewer,
        import_module("aqt.browser.previewer").Previewer,
        import_module("aqt.clayout").CardLayout,
    )
    renderer = CardPitch()

    def prepare(output: Any, context: Any) -> None:
        try:
            _prepare(output, context)
        except Exception:
            _LOG.exception("Не удалось определить позиции полей Anki.")

    def show(html: str, card: Any, context: str) -> str:
        with lifetime.use() as allowed:
            return render(html, card, context) if allowed else html

    def render(html: str, card: Any, context: str) -> str:
        if trace := active_trace.get():
            with operation("card", "show", source="anki") as show_id:
                result = _render_side(html, card, context, renderer, get_config, get_path)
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
        return _render_side(html, card, context, renderer, get_config, get_path)

    def load_assets(content: Any, context: Any) -> None:
        with lifetime.use() as allowed:
            if (
                allowed
                and isinstance(context, contexts)
                and all((assets / name).is_file() for name in ASSET_NAMES)
            ):
                css, js = ASSET_NAMES
                content.css.append(f"{asset_url}/{css}")
                content.js.append(f"{asset_url}/{js}")

    hooks.card_did_render.append(prepare)
    gui.card_will_show.append(show)
    gui.webview_will_set_content.append(load_assets)
    gui.profile_will_close.append(renderer.clear)
