"""Подготовка поля для общего рендера в карточке Anki Desktop."""

import json
import logging
import re
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from html import escape, unescape
from html.parser import HTMLParser
from importlib import import_module
from pathlib import Path
from typing import Any

from anki_toolkit.core.config import Config, DisplayConfig
from anki_toolkit.core.errors import ConfigError
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.service import PitchSnapshot
from anki_toolkit.modules.pitch_accent import (
    Analysis,
    RequestAnalysis,
    analyze_request,
)
from anki_toolkit.modules.pitch_accent.reading import parse_request
from anki_toolkit.modules.pitch_accent.tones import Tone

FILTER = "toolkit-pitch"
ASSET_NAMES = ("card-pitch.css", "card-pitch.js")
_FIELD = re.compile(r'<span data-atk-pitch-field="([^"]*)">([^<]*)</span>')
_LOG = logging.getLogger(__name__)
_CACHE_SIZE = 256
_CACHE_TEXT_LIMIT = 4096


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


def _reading(item: Analysis) -> CardReading:
    contour = item.variants[item.selected].contour if item.selected is not None else None
    text = item.parsed.display_reading if item.parsed else item.input or ""
    if contour is None:
        return CardReading(text)
    return CardReading(
        text, tuple(mora.text for mora in item.morae), contour.tones, contour.following_tone
    )


def _analyze(field: str, snapshot: PitchSnapshot) -> CardAnalysis:
    result = analyze_request(field, snapshot)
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
    return CardAnalysis(result.status, readings, errors)


def _fallback(field: str, readable: str) -> tuple[CardReading, ...]:
    try:
        request = parse_request(field)
    except ValueError:
        return (CardReading(readable),) if readable.strip() else ()
    return tuple(CardReading(pair.display_reading) for pair in request.inputs) or (
        CardReading(request.term),
    )


def pending_field(field: str, readable: str) -> str:
    """Оставить данные поля в HTML, который Anki может сохранить для обеих сторон."""
    if not field.strip() or not readable.strip():
        return ""
    return f'<span data-atk-pitch-field="{escape(field)}">{escape(readable)}</span>'


class _PendingFields(HTMLParser):
    """Найти собственные элементы, сохраняя исходные байты остальной разметки."""

    def __init__(self, html: str) -> None:
        super().__init__(convert_charrefs=False)
        self._html = html
        self._lines = [0, *(match.end() for match in re.finditer("\n", html))]
        self._text_tag: str | None = None
        self.matches: list[re.Match[str]] = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._text_tag is not None:
            return
        if tag in {"textarea", "title", "xmp", "iframe", "noembed", "noframes", "plaintext"}:
            self._text_tag = tag
            return
        if tag == "span" and any(name == "data-atk-pitch-field" for name, _ in attrs):
            line, column = self.getpos()
            match = _FIELD.match(self._html, self._lines[line - 1] + column)
            if match is not None:
                self.matches.append(match)

    def handle_endtag(self, tag: str) -> None:
        if self._text_tag == tag and tag != "plaintext":
            self._text_tag = None

    def replace(self, render: Callable[[re.Match[str]], str]) -> str:
        parts: list[str] = []
        start = 0
        for match in self.matches:
            parts.extend((self._html[start : match.start()], render(match)))
            start = match.end()
        return "".join((*parts, self._html[start:]))


def _readings_html(readings: tuple[CardReading, ...], display: DisplayConfig | None) -> str:
    parts: list[str] = []
    for row in readings:
        value = escape(row.text)
        if row.tones and display:
            payload = escape(
                json.dumps(
                    {
                        "morae": row.morae,
                        "tones": row.tones,
                        "following": row.following,
                        "style": {
                            "highColor": display.high_tone_color,
                            "lowColor": display.low_tone_color,
                            "width": display.outline_width,
                            "radius": display.corner_radius,
                            "padding": display.padding,
                            "fontScale": display.font_scale,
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


class CardPitch:
    def __init__(self) -> None:
        self._generation: tuple[object, ...] | None = None
        self._cache: OrderedDict[str, CardAnalysis] = OrderedDict()

    def clear(self) -> None:
        self._generation = None
        self._cache.clear()

    def analyze(self, field: str, path: Path, snapshot: PitchSnapshot) -> CardAnalysis:
        generation = (path, *snapshot.generation)
        if self._generation != generation:
            self.clear()
            self._generation = generation
        cached = self._cache.get(field)
        if cached is not None:
            self._cache.move_to_end(field)
            return cached
        result = _analyze(field, snapshot)
        if not result.errors and (
            len(field) + sum(len(row.text) + len(row.tones) for row in result.readings)
            <= _CACHE_TEXT_LIMIT
        ):
            self._cache[field] = result
            if len(self._cache) > _CACHE_SIZE:
                self._cache.popitem(last=False)
        return result

    def show(self, html: str, config: Config, path: Path) -> str:
        if not _FIELD.search(html):
            return html
        return self._show(_PendingFields(html), config, path)

    def _show(self, fields: _PendingFields, config: Config, path: Path) -> str:
        if not fields.matches:
            return fields.replace(lambda match: match[0])

        def display_plain(match: re.Match[str]) -> str:
            return _readings_html(_fallback(*map(unescape, match.groups())), None)

        if not config.pitch_accent.enabled:
            return fields.replace(display_plain)

        try:
            with DictionaryService(path).pitch_snapshot() as snapshot:

                def render(match: re.Match[str]) -> str:
                    field, readable = map(unescape, match.groups())
                    result = self.analyze(field, path, snapshot)
                    for kind in result.errors:
                        _LOG.warning("Ошибка словарного поиска при показе карточки (%s).", kind)
                    return _readings_html(
                        result.readings or _fallback(field, readable), config.display
                    )

                return fields.replace(render)
        except DictionaryError as error:
            self.clear()
            if error.kind != ErrorKind.STORAGE_MISSING:
                _LOG.warning("Недоступен словарь для карточки (%s): %s", error.kind, error.message)
            return fields.replace(display_plain)


def register(
    get_config: Callable[[], Config],
    get_path: Callable[[Config], Path],
    asset_url: str,
    assets: Path,
) -> None:
    hooks = import_module("anki.hooks")
    strip_html = import_module("anki.utils").strip_html
    gui = import_module("aqt.gui_hooks")
    contexts = (
        import_module("aqt.reviewer").Reviewer,
        import_module("aqt.browser.previewer").Previewer,
        import_module("aqt.clayout").CardLayout,
    )
    renderer = CardPitch()

    def filter_field(field: str, _name: str, filter_name: str, _context: Any) -> str:
        return pending_field(field, strip_html(field)) if filter_name == FILTER else field

    def show(html: str, _card: Any, _context: str) -> str:
        if not _FIELD.search(html):
            return html
        fields = _PendingFields(html)
        if not fields.matches:
            return html
        try:
            config = get_config()
        except (ConfigError, ValueError):
            _LOG.exception("Не удалось прочитать настройки рендера карточки.")
            return fields.replace(lambda match: match[2])
        return renderer._show(fields, config, get_path(config))

    def load_assets(content: Any, context: Any) -> None:
        if isinstance(context, contexts) and all((assets / name).is_file() for name in ASSET_NAMES):
            css, js = ASSET_NAMES
            content.css.append(f"{asset_url}/{css}")
            content.js.append(f"{asset_url}/{js}")

    hooks.field_filter.append(filter_field)
    gui.card_will_show.append(show)
    gui.webview_will_set_content.append(load_assets)
    gui.profile_will_close.append(renderer.clear)
