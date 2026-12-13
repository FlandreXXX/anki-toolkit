"""Предметный анализ с точным поиском и выбором словарного варианта."""

from dataclasses import asdict, dataclass
from typing import Literal, Protocol

from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.core.text import normalize_kana_width, strip_japanese_field
from anki_toolkit.dictionaries.model import DictionaryError, ErrorKind, LookupResult, Match

from .reading import Mora, PitchInput, parse_input, segment_morae
from .tones import Contour, interpret, interpret_stored

type Status = Literal[
    "found",
    "invalid_input",
    "not_found",
    "reading_mismatch",
    "dictionary_unavailable",
    "invalid_accent",
]


class PitchLookup(Protocol):
    def lookup(self, term: str, reading: str) -> LookupResult: ...


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str
    message: str
    dictionary_kind: ErrorKind | None = None


@dataclass(frozen=True, slots=True)
class Variant:
    match: Match
    contour: Contour | None = None
    diagnostic: Diagnostic | None = None


@dataclass(frozen=True, slots=True)
class Analysis:
    status: Status
    input: str | None
    parsed: PitchInput | None = None
    morae: tuple[Mora, ...] = ()
    variants: tuple[Variant, ...] = ()
    selected: int | None = None
    selection_reason: Literal["first_valid", "first_valid_after_rejections"] | None = None
    diagnostic: Diagnostic | None = None


def _interpret_match(match: Match, mora_count: int) -> Variant:
    try:
        if match.user_contours is not None:
            reading = normalize_kana_width(strip_japanese_field(match.reading))
            contour = interpret_stored(
                match.pitch["position"], segment_morae(reading), match.user_contours
            )
            return Variant(match, contour)
        return Variant(match, interpret(match.pitch["position"], mora_count))
    except ValueError as error:
        return Variant(match, diagnostic=Diagnostic("invalid_position", str(error)))


def select_variant(variants: tuple[Variant, ...]) -> int | None:
    """Выбрать первый пригодный вариант в порядке словарного сервиса."""
    return next(
        (index for index, variant in enumerate(variants) if variant.contour is not None), None
    )


_NO_MATCH: dict[str, tuple[Status, str]] = {
    "not_found": ("not_found", "Написание не найдено в установленных словарях."),
    "reading_mismatch": ("reading_mismatch", "Такое чтение написания не найдено."),
    "no_dictionary": ("dictionary_unavailable", "Нет установленных словарей акцентов."),
}


def analyze(value: object, dictionary: PitchLookup) -> Analysis:
    """Разобрать поле, найти все точные совпадения и подготовить контур для отображения."""
    original = value if isinstance(value, str) else None
    try:
        parsed = parse_input(value)
    except ValueError as error:
        return Analysis(
            "invalid_input", original, diagnostic=Diagnostic("invalid_input", str(error))
        )
    try:
        morae = segment_morae(parsed.display_reading)
    except ValueError as error:
        return Analysis(
            "invalid_input", original, parsed, diagnostic=Diagnostic("invalid_reading", str(error))
        )
    try:
        lookup = dictionary.lookup(parsed.term, parsed.reading)
    except DictionaryError as error:
        if trace := active_trace.get():
            trace.event("dictionary", "exact", error.kind)
        status = (
            "invalid_input" if error.kind == ErrorKind.INVALID_INPUT else "dictionary_unavailable"
        )
        return Analysis(
            status,
            original,
            parsed,
            morae,
            diagnostic=Diagnostic(error.kind, error.message, error.kind),
        )
    if trace := active_trace.get():
        trace.event(
            "dictionary",
            "exact",
            lookup.status,
            count=len(lookup.matches),
            morae=len(morae),
            pair=(parsed.term, parsed.reading) if trace.detailed else None,
        )
    if lookup.status != "match":
        status, message = _NO_MATCH[lookup.status]
        return Analysis(
            status, original, parsed, morae, diagnostic=Diagnostic(lookup.status, message)
        )

    return _choose(original, parsed, morae, lookup)


def _choose(
    original: str | None, parsed: PitchInput, morae: tuple[Mora, ...], lookup: LookupResult
) -> Analysis:
    variants = tuple(_interpret_match(match, len(morae)) for match in lookup.matches)
    selected = select_variant(variants)
    if trace := active_trace.get():
        contour = variants[selected].contour if selected is not None else None
        trace.event(
            "pitch",
            "variant",
            "invalid" if selected is None else "first_valid",
            index=selected,
            priorities=[item.match.priority for item in variants],
            sources=[item.match.source_id for item in variants] if trace.detailed else None,
            contour=asdict(contour) if contour is not None and trace.detailed else None,
        )
    if selected is None:
        return Analysis(
            "invalid_accent",
            original,
            parsed,
            morae,
            variants,
            diagnostic=Diagnostic(
                "invalid_accent", "Ни один словарный вариант нельзя интерпретировать."
            ),
        )
    reason = "first_valid" if selected == 0 else "first_valid_after_rejections"
    return Analysis("found", original, parsed, morae, variants, selected, reason)
