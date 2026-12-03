"""Выбор чтений по применимым значениям и лексическим пометам."""

import re
from dataclasses import dataclass, replace
from itertools import combinations
from typing import Literal, Protocol

from anki_toolkit.core.text import reading_key
from anki_toolkit.dictionaries.lexical import ReadingFacts, ReadingLookup
from anki_toolkit.dictionaries.model import DictionaryError, ErrorKind

from .analysis import Analysis, Diagnostic, PitchLookup, analyze
from .reading import ReadingRequest, parse_request

_COMMON = frozenset({"ichi1", "news1", "spec1", "spec2", "gai1"})
_LIMITED = frozenset({"arch", "obs", "hist", "dated", "rare", "poet"})
_READING_LIMITED = frozenset({"ok", "rk", "sk"})
_SPELLING_LIMITED = frozenset({"oK", "rK", "sK"})
_FREQUENCY_GROUP = re.compile(r"nf[0-9]{2}")

type Usage = Literal["common", "limited", "unmarked", "conflict"]
type Meaning = tuple[
    frozenset[tuple[str, str, str | None]],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
    frozenset[str],
]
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
        reading_limited = bool(
            _READING_LIMITED.intersection(item.reading_info)
            or (item.senses and all(_LIMITED.intersection(s["misc"]) for _, s in item.senses))
        )
        limited = reading_limited or bool(_SPELLING_LIMITED.intersection(item.spelling_info))
        common = bool(_COMMON.intersection(item.reading_priorities))
        if reading_limited and common and "sk" not in item.reading_info:
            return "conflict"
        if item.entry_id is not None:
            labels.add("limited" if limited else "common" if common else "unmarked")
    if "limited" in labels and len(labels) > 1:
        return "conflict"
    if "common" in labels:
        return "common"
    return "limited" if labels == {"limited"} else "unmarked"


def _lexical_facts(items: tuple[ReadingFacts, ...]) -> tuple[ReadingFacts, ...]:
    lexical = tuple(item for item in items if item.entry_id is not None)
    ordinary = tuple(item for item in lexical if "sk" not in item.reading_info)
    return ordinary or lexical


def _sense_ids(candidate: Candidate) -> frozenset[tuple[str, str, str, int]]:
    facts = _lexical_facts(candidate.facts)
    if any(
        not fact.senses or any(not sense["glosses"] for _, sense in fact.senses) for fact in facts
    ):
        return frozenset()
    return frozenset(
        (fact.source_id, fact.revision, fact.entry_id, index)
        for fact in facts
        if fact.entry_id is not None
        for index, _ in fact.senses
    )


def _meanings(candidate: Candidate, term: str, other: Candidate) -> frozenset[Meaning]:
    meanings: set[Meaning] = set()
    for fact in _lexical_facts(candidate.facts):
        for _, sense in fact.senses:
            qualifiers = sense.get("qualifiers")
            if qualifiers is None or not sense["glosses"]:
                return frozenset()
            notes = set(qualifiers["notes"])
            for other_fact in _lexical_facts(other.facts):
                reading = other_fact.reading
                if f"{term}・{reading}" in qualifiers["references"]:
                    notes.difference_update(
                        (f"less colloquial than {reading}", f"more colloquial than {reading}")
                    )
            meanings.add(
                (
                    frozenset((g["text"], g["language"], g["type"]) for g in sense["glosses"]),
                    frozenset(sense["pos"]),
                    frozenset(sense["misc"]),
                    frozenset(sense["dialect"]),
                    frozenset(qualifiers["fields"]),
                    frozenset(qualifiers["antonyms"]),
                    frozenset(notes),
                )
            )
    return frozenset(meanings)


def _same_meanings(left: Candidate, right: Candidate, term: str) -> bool:
    left_ids, right_ids = _sense_ids(left), _sense_ids(right)
    if not left_ids or not right_ids:
        return False
    if left_ids == right_ids:
        return True
    if left.usage != "common" or right.usage != "common":
        return False
    if {sense[:3] for sense in left_ids} & {sense[:3] for sense in right_ids}:
        return False
    return bool(meanings := _meanings(left, term, right)) and meanings == _meanings(
        right, term, left
    )


def _frequency_evidence(candidate: Candidate) -> bool:
    return any(
        _FREQUENCY_GROUP.fullmatch(priority)
        for fact in _lexical_facts(candidate.facts)
        for priority in fact.reading_priorities
    )


def _candidates(
    lookup: ReadingLookup, term: str, *, all_readings: bool
) -> tuple[tuple[Candidate, ...], str]:
    grouped: dict[str, list[ReadingFacts]] = {}
    for item in lookup.readings:
        grouped.setdefault(reading_key(item.reading), []).append(item)
    candidates = tuple(
        Candidate(
            (
                items[0]
                if all_readings
                else next((fact for fact in items if "sk" not in fact.reading_info), items[0])
            ).reading,
            _usage(_lexical_facts(tuple(items))),
            tuple(items),
            "selected",
        )
        for items in grouped.values()
    )
    if all_readings:
        return candidates, "all"
    if len(candidates) == 1 and candidates[0].usage != "conflict":
        return candidates, "only_reading"
    ordinary_entries = {
        (fact.source_id, fact.revision, fact.entry_id)
        for item in candidates
        for fact in item.facts
        if fact.entry_id is not None and "sk" not in fact.reading_info
    }
    active = tuple(
        item
        for item in candidates
        if not all(
            "sk" in fact.reading_info
            and (fact.source_id, fact.revision, fact.entry_id) in ordinary_entries
            for fact in item.facts
        )
    )
    ordinary = active
    current = tuple(item for item in active if item.usage != "limited")
    attested = (
        len(current) == 1 and current[0].usage == "unmarked" and _frequency_evidence(current[0])
    )
    if attested or any(item.usage == "common" for item in active):
        active = current
    if len(active) == 1 and active[0].usage != "conflict":
        if len(ordinary) == 1:
            reason = "ordinary_over_search"
        else:
            reason = (
                "common_over_limited" if active[0].usage == "common" else "attested_over_limited"
            )
    elif all(item.usage != "conflict" for item in active) and all(
        _same_meanings(left, right, term) for left, right in combinations(active, 2)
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
    candidates, reason = _candidates(lookup, request.term, all_readings=request.mode == "all")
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
