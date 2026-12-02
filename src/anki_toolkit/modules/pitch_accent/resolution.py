"""Выбор чтений по применимым значениям и лексическим пометам."""

from dataclasses import dataclass, replace
from typing import Literal, Protocol

from anki_toolkit.core.text import reading_key
from anki_toolkit.dictionaries.lexical import ReadingFacts, ReadingLookup
from anki_toolkit.dictionaries.model import DictionaryError, ErrorKind

from .analysis import Analysis, Diagnostic, PitchLookup, analyze
from .reading import ReadingRequest, parse_request

_COMMON = frozenset({"ichi1", "news1", "spec1", "spec2", "gai1"})
_LIMITED = frozenset({"arch", "obs", "rare", "poet"})
_READING_LIMITED = frozenset({"ok", "rk", "sk"})
_SPELLING_LIMITED = frozenset({"oK", "rK", "sK"})

type Usage = Literal["common", "limited", "unmarked", "conflict"]
type RequestStatus = Literal[
    "found",
    "partial",
    "no_accent",
    "no_accent_dictionary",
    "reading_not_found",
    "no_reading_dictionary",
    "ambiguous",
    "invalid_input",
    "dictionary_error",
]


class ReadingDictionary(PitchLookup, Protocol):
    def lookup_readings(self, term: str) -> ReadingLookup: ...


@dataclass(frozen=True, slots=True)
class Candidate:
    reading: str
    usage: Usage
    facts: tuple[ReadingFacts, ...]
    decision: Literal["selected", "limited", "ambiguous"]


@dataclass(frozen=True, slots=True)
class RequestAnalysis:
    status: RequestStatus
    input: str | None
    mode: str | None = None
    term: str | None = None
    reason: str | None = None
    candidates: tuple[Candidate, ...] = ()
    analyses: tuple[Analysis, ...] = ()
    diagnostic: Diagnostic | None = None


def _usage(items: tuple[ReadingFacts, ...]) -> Usage:
    labels: set[Usage] = set()
    for item in items:
        limited = bool(
            _READING_LIMITED.intersection(item.reading_info)
            or _SPELLING_LIMITED.intersection(item.spelling_info)
            or (item.senses and all(_LIMITED.intersection(s["misc"]) for _, s in item.senses))
        )
        common = bool(_COMMON.intersection(item.reading_priorities))
        if limited and common:
            return "conflict"
        if item.entry_id is not None:
            labels.add("limited" if limited else "common" if common else "unmarked")
    if "limited" in labels and len(labels) > 1:
        return "conflict"
    if "common" in labels:
        return "common"
    return "limited" if labels == {"limited"} else "unmarked"


def _meanings(candidate: Candidate) -> frozenset[tuple[str, str, int]]:
    if any(not sense["glosses"] for fact in candidate.facts for _, sense in fact.senses):
        return frozenset()
    return frozenset(
        (fact.source_id, fact.entry_id, index)
        for fact in candidate.facts
        if fact.entry_id is not None
        for index, _ in fact.senses
    )


def _candidates(lookup: ReadingLookup, *, all_readings: bool) -> tuple[tuple[Candidate, ...], str]:
    grouped: dict[str, list[ReadingFacts]] = {}
    for item in lookup.readings:
        grouped.setdefault(reading_key(item.reading), []).append(item)
    candidates = tuple(
        Candidate(items[0].reading, _usage(tuple(items)), tuple(items), "selected")
        for items in grouped.values()
    )
    if all_readings:
        return candidates, "all"
    if len(candidates) == 1:
        return candidates, "only_reading"
    active = candidates
    if any(item.usage == "common" for item in candidates):
        active = tuple(item for item in candidates if item.usage != "limited")
    if len(active) == 1:
        reason = "common_over_limited"
    elif (
        all(item.usage != "conflict" for item in active)
        and (meanings := _meanings(active[0]))
        and all(_meanings(item) == meanings for item in active[1:])
    ):
        reason = "same_senses"
    else:
        reason = "ambiguous"
    return (
        tuple(
            replace(
                item,
                decision=(
                    "limited"
                    if item not in active
                    else "ambiguous"
                    if reason == "ambiguous"
                    else "selected"
                ),
            )
            for item in candidates
        ),
        reason,
    )


def _readings(
    request: ReadingRequest, original: str | None, dictionary: ReadingDictionary
) -> RequestAnalysis:
    base = RequestAnalysis("reading_not_found", original, request.mode, request.term)
    try:
        lookup = dictionary.lookup_readings(request.term)
    except DictionaryError as error:
        status = (
            "no_reading_dictionary"
            if error.kind in {ErrorKind.NOT_CONFIGURED, ErrorKind.STORAGE_MISSING}
            else "dictionary_error"
        )
        return replace(
            base, status=status, diagnostic=Diagnostic(error.kind, error.message, error.kind)
        )
    if lookup.status == "no_dictionary":
        return replace(
            base,
            status="no_reading_dictionary",
            diagnostic=Diagnostic("no_reading_dictionary", "Нет установленных источников чтений."),
        )
    if lookup.status == "not_found":
        return replace(
            base, diagnostic=Diagnostic("reading_not_found", "Чтение написания не найдено.")
        )
    candidates, reason = _candidates(lookup, all_readings=request.mode == "all")
    base = replace(base, candidates=candidates, reason=reason)
    if reason == "ambiguous":
        return replace(
            base,
            status="ambiguous",
            diagnostic=Diagnostic("ambiguous", "Укажите чтение явно."),
        )
    inputs = tuple(
        f"{item.reading}{{{request.term}}}" for item in candidates if item.decision == "selected"
    )
    return _analyze_pairs(base, inputs, dictionary)


def _analyze_pairs(
    base: RequestAnalysis, inputs: tuple[str, ...], dictionary: PitchLookup
) -> RequestAnalysis:
    results = tuple(analyze(item, dictionary) for item in inputs)
    statuses = {result.status for result in results}
    if statuses == {"found"}:
        status = "found"
    elif "found" in statuses:
        status = "partial"
    elif any(
        result.diagnostic is not None
        and result.diagnostic.dictionary_kind is not None
        and result.diagnostic.dictionary_kind
        not in {
            ErrorKind.NOT_CONFIGURED,
            ErrorKind.STORAGE_MISSING,
        }
        for result in results
    ):
        status = "dictionary_error"
    elif statuses == {"dictionary_unavailable"}:
        status = "no_accent_dictionary"
    elif "invalid_input" in statuses and base.mode == "multiple":
        status = "invalid_input"
    else:
        status = "no_accent"
    return replace(base, status=status, analyses=results)


def analyze_request(value: object, dictionary: ReadingDictionary) -> Analysis | RequestAnalysis:
    """Разрешить набор чтений и независимо разобрать каждую точную пару."""
    original = value if isinstance(value, str) else None
    try:
        request = parse_request(value)
    except ValueError as error:
        if (
            original is not None
            and any(char in original for char in "{}")
            and not any(char in original for char in ",*")
        ):
            return analyze(value, dictionary)
        return RequestAnalysis(
            "invalid_input", original, diagnostic=Diagnostic("invalid_input", str(error))
        )
    if request.mode == "single":
        return analyze(value, dictionary)
    if request.mode == "multiple":
        return _analyze_pairs(
            RequestAnalysis("no_accent", original, request.mode, request.term, "explicit"),
            tuple(f"{item.reading}{{{item.term}}}" for item in request.inputs),
            dictionary,
        )
    return _readings(request, original, dictionary)
