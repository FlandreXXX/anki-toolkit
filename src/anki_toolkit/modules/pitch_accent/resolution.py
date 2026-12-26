"""Выбор чтений по применимым значениям и лексическим пометам."""

import re
from dataclasses import asdict, dataclass, replace
from typing import Literal, Protocol

from anki_toolkit.core.diagnostics import current as active_trace
from anki_toolkit.core.text import normalize_kana_width, reading_key, strip_japanese_field
from anki_toolkit.dictionaries.lexical import ReadingFacts, ReadingLookup
from anki_toolkit.dictionaries.model import DictionaryError, ErrorKind

from .analysis import Analysis, Diagnostic, PitchLookup, analyze
from .reading import ReadingRequest, parse_request, segment_morae

_COMMON = frozenset({"ichi1", "news1", "spec1", "spec2", "gai1"})
_SECONDARY_COMMON = frozenset({"ichi2", "news2", "gai2"})
_LIMITED = frozenset({"arch", "obs", "obsc", "hist", "dated", "rare", "poet"})
_READING_LIMITED = frozenset({"ok", "rk"})
_SPELLING_LIMITED = frozenset({"oK", "rK", "sK"})
_FREQUENCY_GROUP = re.compile(r"nf(?:0[1-9]|[1-3]\d|4[0-8])", re.ASCII)
_MISSING_FREQUENCY_GROUP = 49
_USAGE_RANK = {"common": 2, "unmarked": 1, "conflict": 0, "limited": -1}

type Usage = Literal["common", "limited", "unmarked", "conflict"]
type RequestStatus = Literal[
    "found",
    "partial",
    "no_accent",
    "no_accent_dictionary",
    "reading_not_found",
    "no_reading_dictionary",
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


def _search_only(item: ReadingFacts) -> bool:
    return "sk" in item.reading_info


def _entry_usage(item: ReadingFacts) -> Usage:
    reading_limited = bool(
        _search_only(item)
        or _READING_LIMITED.intersection(item.reading_info)
        or (item.senses and all(_LIMITED.intersection(s["misc"]) for _, s in item.senses))
    )
    limited = reading_limited or bool(_SPELLING_LIMITED.intersection(item.spelling_info))
    common = bool(_COMMON.intersection((*item.spelling_priorities, *item.reading_priorities)))
    if reading_limited and common and not _search_only(item):
        return "conflict"
    if limited:
        return "limited"
    return "common" if common else "unmarked"


def _usage(items: tuple[ReadingFacts, ...]) -> Usage:
    labels: set[Usage] = set()
    for item in items:
        label = _entry_usage(item)
        if label == "conflict":
            return label
        if item.entry_id is not None:
            labels.add(label)
    if "limited" in labels and len(labels) > 1:
        return "conflict"
    if "common" in labels:
        return "common"
    return "limited" if labels == {"limited"} else "unmarked"


def _lexical_facts(items: tuple[ReadingFacts, ...]) -> tuple[ReadingFacts, ...]:
    lexical = tuple(item for item in items if item.entry_id is not None)
    ordinary = tuple(item for item in lexical if not _search_only(item))
    return ordinary or lexical


def _frequency_group(priorities: tuple[str, ...]) -> int:
    return min(
        (int(priority[2:]) for priority in priorities if _FREQUENCY_GROUP.fullmatch(priority)),
        default=_MISSING_FREQUENCY_GROUP,
    )


def _priority_rank(priorities: tuple[str, ...], usage: Usage) -> int:
    if usage in {"limited", "conflict"}:
        return 0
    if _COMMON.intersection(priorities):
        return 2
    return int(bool(_SECONDARY_COMMON.intersection(priorities)))


def _rank(candidate: Candidate) -> tuple[int, int, int, int, int]:
    facts = _lexical_facts(candidate.facts)
    reading_priorities = tuple(priority for fact in facts for priority in fact.reading_priorities)
    spelling_priorities = tuple(priority for fact in facts for priority in fact.spelling_priorities)
    return (
        _priority_rank(reading_priorities, candidate.usage),
        -_frequency_group(reading_priorities),
        _priority_rank(spelling_priorities, candidate.usage),
        -_frequency_group(spelling_priorities),
        _USAGE_RANK[candidate.usage],
    )


def _technically_usable(reading: str) -> bool:
    try:
        segment_morae(normalize_kana_width(strip_japanese_field(reading)))
    except ValueError:
        return False
    return True


def _representative_reading(items: list[ReadingFacts], *, all_readings: bool) -> str:
    user_reading = next(
        (
            item.reading
            for item in items
            if item.origin == "user" and _technically_usable(item.reading)
        ),
        None,
    )
    if user_reading is not None:
        return user_reading
    if not all_readings:
        for item in items:
            if not _search_only(item) and _technically_usable(item.reading):
                return item.reading
    return next(
        (item.reading for item in items if _technically_usable(item.reading)), items[0].reading
    )


def _selection_reason(scores: tuple[tuple[int, int, int, int, int], ...], selected: int) -> str:
    if len(scores) == 1:
        return "only_reading"
    runner_up = max(
        (index for index in range(len(scores)) if index != selected), key=scores.__getitem__
    )
    labels = (
        "reading_commonness",
        "reading_frequency_group",
        "spelling_commonness",
        "spelling_frequency_group",
        "usage_restriction",
    )
    for level, label in enumerate(labels):
        if scores[selected][level] != scores[runner_up][level]:
            return label
    return "source_order"


def _active_candidates(
    candidates: tuple[Candidate, ...], usable: tuple[Candidate, ...]
) -> tuple[Candidate, ...]:
    ordinary_entries = {
        (fact.source_id, fact.revision, fact.entry_id)
        for item in candidates
        for fact in item.facts
        if fact.entry_id is not None and not _search_only(fact)
    }
    active = tuple(
        item
        for item in usable
        if not all(
            _search_only(fact)
            and (fact.source_id, fact.revision, fact.entry_id) in ordinary_entries
            for fact in item.facts
        )
    )
    return active or usable


def _candidates(lookup: ReadingLookup, *, all_readings: bool) -> tuple[tuple[Candidate, ...], str]:
    grouped: dict[str, list[ReadingFacts]] = {}
    for item in lookup.readings:
        grouped.setdefault(reading_key(item.reading), []).append(item)
    candidates = tuple(
        Candidate(
            _representative_reading(items, all_readings=all_readings),
            _usage(_lexical_facts(tuple(items))),
            tuple(items),
            "selected",
        )
        for items in grouped.values()
    )
    usable = tuple(item for item in candidates if _technically_usable(item.reading))
    if not usable:
        return tuple(replace(item, decision="limited") for item in candidates), "no_usable_reading"
    if all_readings:
        return tuple(
            item if item in usable else replace(item, decision="limited") for item in candidates
        ), "all"
    active = _active_candidates(candidates, usable)
    user_readings = tuple(
        item for item in active if any(fact.origin == "user" for fact in item.facts)
    )
    if user_readings:
        active = user_readings
        selected = active[0]
        reason = "only_reading" if len(candidates) == 1 else "user_priority"
    else:
        scores = tuple(map(_rank, active))
        selected_index = max(range(len(active)), key=scores.__getitem__)
        selected = active[selected_index]
        reason = _selection_reason(scores, selected_index)
    decisions: list[Candidate] = []
    for item in candidates:
        if item is selected:
            decisions.append(item)
        elif item not in active or item.usage == "limited":
            decisions.append(replace(item, decision="limited"))
        else:
            decisions.append(replace(item, decision="ambiguous"))
    return tuple(decisions), reason


def unique_reading(
    lookup: ReadingLookup, alternatives: set[str | None] | None = None
) -> str | None:
    """Учитываем отсев автоматического режима, но не выбираем победителя по рангу."""
    candidates, _ = _candidates(lookup, all_readings=False)
    if alternatives is not None:
        known = {reading_key(item.reading) for item in candidates}
        if len(alternatives) < 2 or not alternatives.issubset(known):
            return None
        candidates = tuple(item for item in candidates if reading_key(item.reading) in alternatives)
    active = [item for item in candidates if item.decision != "limited"]
    if len(active) != 1 or (len(candidates) > 1 and active[0].usage == "limited"):
        return None
    return active[0].reading


def _readings(
    request: ReadingRequest, original: str | None, dictionary: ReadingDictionary
) -> RequestAnalysis:
    base = RequestAnalysis("reading_not_found", original, request.mode, request.term)
    try:
        lookup = dictionary.lookup_readings(request.term)
        if trace := active_trace.get():
            trace.event("dictionary", "readings", lookup.status)
    except DictionaryError as error:
        if trace := active_trace.get():
            trace.event("dictionary", "readings", error.kind)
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
    if trace := active_trace.get():
        trace.event(
            "pitch",
            "candidates",
            reason,
            count=len(candidates),
            decisions=[item.decision for item in candidates],
            values=[asdict(item) for item in candidates] if trace.detailed else None,
        )
    base = replace(base, candidates=candidates, reason=reason)
    if reason == "no_usable_reading":
        return replace(
            base,
            status="reading_not_found",
            diagnostic=Diagnostic(
                "reading_not_found", "В словарях нет технически пригодного чтения."
            ),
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
    if any(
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
    elif statuses == {"found"}:
        status = "found"
    elif "found" in statuses:
        status = "partial"
    elif statuses == {"dictionary_unavailable"}:
        status = "no_accent_dictionary"
    else:
        status = "no_accent"
    return replace(base, status=status, analyses=results)


def analyze_request(value: object, dictionary: ReadingDictionary) -> Analysis | RequestAnalysis:
    """Разрешить набор чтений и независимо разобрать каждую точную пару."""
    original = value if isinstance(value, str) else None
    try:
        request = parse_request(value)
        if trace := active_trace.get():
            trace.event("pitch", "parse", request.mode, query=original if trace.detailed else None)
    except ValueError as error:
        if trace := active_trace.get():
            trace.event(
                "pitch", "parse", "invalid_input", reason=str(error) if trace.detailed else None
            )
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
