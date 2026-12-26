"""Оценка частотности в пределах одного снимка словарей."""

import re
import unicodedata
from collections.abc import Mapping
from copy import replace
from dataclasses import dataclass, field
from importlib.metadata import version
from typing import Literal

from sudachipy import Dictionary, Morpheme, SplitMode
from sudachipy.errors import SudachiError

from anki_toolkit.core.text import normalize_pos, reading_key, strip_japanese_field, term_key
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.dictionaries.frequency import FrequencyEntry, Observation
from anki_toolkit.dictionaries.lexical import LexicalEntry, facts
from anki_toolkit.dictionaries.model import usable_text
from anki_toolkit.dictionaries.service import FrequencySnapshot

from .expressions import Occurrences, Positions, Token, token
from .model import PROFILE, Calculation, Profile, Sample, calculate, removal_floor

_INVALID_REQUEST = "Проверьте текст, чтение, часть речи, подтип и тип запроса."
_KANJI = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def _normalize_sublemma(value: str | None, pos: str | None) -> str | None:
    if value is None:
        return None
    normalized = unicodedata.normalize("NFKC", value).strip()
    if not normalized or (pos is not None and normalize_pos(normalized) == pos):
        return None
    return normalized


@dataclass(frozen=True, slots=True)
class Request:
    text: str
    unit: Literal["auto", "word", "expression"] = "auto"
    reading: str | None = None
    pos: str | None = None
    sublemma: str | None = None
    exact_sublemma: bool = False
    lemma: str | None = None

    def __post_init__(self):
        if type(self.exact_sublemma) is not bool:
            raise DictionaryError(ErrorKind.INVALID_INPUT, _INVALID_REQUEST)
        if isinstance(self.pos, str) and len(self.pos) > 512:
            raise DictionaryError(ErrorKind.INVALID_INPUT, _INVALID_REQUEST)
        if self.pos is not None:
            object.__setattr__(self, "pos", normalize_pos(self.pos))
        if isinstance(self.sublemma, str):
            object.__setattr__(self, "sublemma", _normalize_sublemma(self.sublemma, self.pos))
        if (
            self.unit not in ("auto", "word", "expression")
            or not self.text
            or any(
                not isinstance(v, str) or not usable_text(v) or len(v) > 512
                for v in (self.text, self.reading, self.pos, self.sublemma, self.lemma)
                if v is not None
            )
        ):
            raise DictionaryError(ErrorKind.INVALID_INPUT, _INVALID_REQUEST)


@dataclass(frozen=True, slots=True)
class Identity:
    lemma: str
    reading: str | None
    pos: str | None
    sublemma: str | None
    unit: str = "word"
    origin: str = "lexical"

    def __post_init__(self) -> None:
        if self.pos is not None:
            object.__setattr__(self, "pos", normalize_pos(self.pos))
        if isinstance(self.sublemma, str):
            object.__setattr__(self, "sublemma", _normalize_sublemma(self.sublemma, self.pos))


@dataclass(frozen=True, slots=True)
class Evidence:
    source: str
    status: str
    unit: str
    weight: float
    count: int | None = None
    tokens: int | None = None
    contribution: float | None = None


@dataclass(frozen=True, slots=True)
class Result:
    request: Request
    normalized: str
    unit: str
    sequence: tuple[Token, ...]
    revisions: dict[str, tuple[str, str]]
    status: str
    reason: str
    candidates: tuple[Identity, ...] = ()
    identity: Identity | None = None
    evidence: tuple[Evidence, ...] = ()
    occurrences: Occurrences | None = None
    calculation: Calculation | None = None
    score: int | None = None
    preliminary: int | None = None
    automatic: bool = False
    aggregated: bool = False
    profile: Profile = PROFILE
    reference: str = "bccwj-cejc"
    removal_floor: int | None = None


@dataclass(slots=True)
class _Candidate:
    identity: Identity
    keys: set[str]
    reading: str | None
    pos: tuple[str, ...]
    anchors: set[tuple[str, int]]
    rows: dict[str, dict[Identity, FrequencyEntry]]
    seen: dict[str, dict[Identity, list[FrequencyEntry]]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Variant:
    mapping: dict[str, set[tuple[str, int]]] | None
    reading_only: str | None = None


def _facts(term: str, entry: LexicalEntry) -> dict[str, set[tuple[str, int]]]:
    result: dict[str, set[tuple[str, int]]] = {}
    for fact in facts(term, entry, "", ""):
        reading = reading_key(fact.reading)
        for index, _ in fact.senses:
            result.setdefault(reading, set()).add((entry["id"], index))
    return result


def _full_facts(
    view: FrequencySnapshot, key: str, cache: dict[str, dict[str, set[tuple[str, int]]]]
) -> dict[str, set[tuple[str, int]]]:
    if key not in cache:
        result: dict[str, set[tuple[str, int]]] = {}
        for entry in view.lexical(key):
            for reading, anchors in _facts(key, entry).items():
                result.setdefault(reading, set()).update(anchors)
        cache[key] = result
    return cache[key]


def _link(
    linked: dict[str, dict[str, set[tuple[str, int]]]],
    key: str,
    pairs: dict[str, set[tuple[str, int]]],
    other: dict[str, set[tuple[str, int]]],
) -> bool:
    found = False
    for reading in pairs.keys() & other.keys():
        if not (pairs[reading] & other[reading]):
            continue
        linked.setdefault(key, {}).setdefault(reading, set()).update(other[reading])
        found = True
    return found


def _entry_links(
    view: FrequencySnapshot,
    cache: dict[str, dict[str, set[tuple[str, int]]]],
    linked: dict[str, dict[str, set[tuple[str, int]]]],
    reading_keys: set[str],
    spelling_keys: set[str],
    lemma: str,
    pairs: dict[str, set[tuple[str, int]]],
    confirmed: dict[str, set[tuple[str, int]]],
    entry: LexicalEntry,
) -> None:
    for form in entry["spellings"]:
        key = term_key(form["text"])
        if key != lemma:
            spelling_keys.add(key)
            _link(linked, key, pairs, _full_facts(view, key, cache))
    for form in entry["readings"]:
        key = term_key(form["text"])
        if key == lemma:
            continue
        other = _full_facts(view, key, cache)
        reading = reading_key(key)
        if confirmed.get(reading) != other.get(reading):
            continue
        if _link(linked, key, pairs, other):
            reading_keys.add(key)


def _head_identity(head: Morpheme) -> Identity:
    lemma, *levels, reading = token(head)
    return Identity(term_key(lemma), reading_key(reading), _sudachi_pos(tuple(levels)), None)


def _variants(view: FrequencySnapshot, head: Identity) -> dict[str, _Variant]:
    lemma = head.lemma
    linked: dict[str, dict[str, set[tuple[str, int]]]] = {}
    cache: dict[str, dict[str, set[tuple[str, int]]]] = {}
    reading_keys: set[str] = set()
    spelling_keys: set[str] = set()
    confirmed: dict[str, set[tuple[str, int]]] = {}
    entries = list(view.lexical(lemma))
    for entry in entries:
        pairs = _facts(lemma, entry)
        for reading, anchors in pairs.items():
            confirmed.setdefault(reading, set()).update(anchors)
    for entry in entries:
        pairs = _facts(lemma, entry)
        _entry_links(
            view, cache, linked, reading_keys, spelling_keys, lemma, pairs, confirmed, entry
        )
    reading_keys.difference_update(spelling_keys)
    if confirmed and head.reading:
        confirmed.setdefault(head.reading, set())
    forms: dict[str, _Variant] = {lemma: _Variant(confirmed if confirmed else None)}
    for key in sorted(linked):
        forms[key] = _Variant(linked[key], reading_key(key) if key in reading_keys else None)
    return forms


def _pos_parts(pos: str | None) -> tuple[str, ...]:
    return tuple(part for part in (pos or "").split("-") if part and part != "*")


def _pos_compatible(one: str | None, other: str | None) -> bool:
    left, right = _pos_parts(one), _pos_parts(other)
    return bool(left and right and (left == right[: len(left)] or right == left[: len(right)]))


def _identity_order(identity: Identity) -> tuple[str, str, str, str]:
    return identity.lemma, identity.reading or "", identity.pos or "", identity.sublemma or ""


def _sudachi_pos(levels: tuple[str, ...]) -> str:
    return "-".join(part for part in levels if part != "*")


_COMMON_NOUN = "名詞-普通名詞"


def _pos_matches(candidate: str | None, requested: str) -> bool:
    if requested in {"他動詞", "自動詞"}:
        requested = "動詞"
    elif requested == "の形容詞":
        requested = _COMMON_NOUN
    elif requested == "サ変":
        return candidate in {"名詞-普通名詞-サ変可能", "名詞-普通名詞-サ変形状詞可能"}
    elif (
        requested == "形状詞"
        and candidate
        in {
            "名詞-普通名詞-形状詞可能",
            "名詞-普通名詞-サ変形状詞可能",
        }
    ) or (requested == "副詞" and candidate == "名詞-普通名詞-副詞可能"):
        return True
    actual, asked = _pos_parts(candidate), _pos_parts(requested)
    return bool(actual and asked and actual[: len(asked)] == asked)


def _matches(candidate: Identity, request: Request) -> bool:
    if request.lemma is not None and term_key(request.lemma) != term_key(candidate.lemma):
        return False
    if request.reading and reading_key(request.reading) != candidate.reading:
        return False
    if request.pos and not _pos_matches(candidate.pos, request.pos):
        return False
    if request.exact_sublemma or request.sublemma is not None:
        return candidate.sublemma == request.sublemma
    return True


def _request_matches_identity(identity: Identity, request: Request) -> bool:
    if request.lemma is not None and term_key(request.lemma) != term_key(identity.lemma):
        return False
    if request.reading and reading_key(request.reading) != identity.reading:
        return False
    if request.pos and not (
        _pos_matches(identity.pos, request.pos) or _pos_compatible(identity.pos, request.pos)
    ):
        return False
    if request.exact_sublemma or request.sublemma is not None:
        return identity.sublemma == request.sublemma
    return True


def _candidate_applicable(candidate: Identity, identity: Identity, request: Request) -> bool:
    if request.lemma is not None and term_key(candidate.lemma) != term_key(request.lemma):
        return False
    if identity.reading and candidate.reading != identity.reading:
        return False
    if identity.pos and not _pos_matches(candidate.pos, identity.pos):
        return False
    if request.exact_sublemma:
        return candidate.sublemma == identity.sublemma
    return not identity.sublemma or candidate.sublemma == identity.sublemma


def _evidence(source: str, status: str, entry: FrequencyEntry | None, weight: float) -> Evidence:
    item = Evidence(source, status, "UniDic-SUW", weight)
    if entry is None:
        return item
    totals = [o for o in entry.observations if o.group == "total"]
    if len(totals) != 1:
        raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Нарушена структура итогов.")
    row = totals[0]
    if row.count is None or not row.tokens:
        return replace(item, status="unknown", count=row.count, tokens=row.tokens)
    if row.count > row.tokens:
        raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Частота превышает объём корпуса.")
    sample = Sample(row.count, row.tokens, weight)
    return replace(
        item, status="match", count=row.count, tokens=row.tokens, contribution=sample.contribution
    )


def _estimate(result: Result) -> Result:
    data = tuple(
        Sample(e.count, e.tokens, e.weight)
        for e in result.evidence
        if e.count is not None and e.tokens
    )
    if len(data) == 1:
        sample = data[0]
        single = (Sample(sample.count, sample.tokens, 1),)
        calc = calculate(single)
        source = next(e.source for e in result.evidence if e.count is not None and e.tokens)
        return replace(
            result,
            status="preliminary",
            reason="Измерен один корпус.",
            reference=source,
            calculation=calc,
            preliminary=calc.points,
            removal_floor=removal_floor(single) if sample.count else None,
            evidence=tuple(
                replace(
                    e,
                    weight=float(e.source == source),
                    contribution=calc.pmw if e.source == source else None,
                )
                for e in result.evidence
            ),
        )
    if not data:
        statuses = {e.status for e in result.evidence}
        if statuses == {"unavailable"}:
            return replace(result, status="unavailable", reason="Нет источников.")
        if statuses == {"not_listed"}:
            return replace(result, status="not_listed", reason="Лемма не найдена в таблицах.")
        return replace(result, status="incomplete", reason="Нет обоих измеренных итогов.")
    calc = calculate(data)
    if calc.pmw:
        result = replace(result, removal_floor=removal_floor(data))
    if calc.effective_count < PROFILE.k or min(x.count for x in data) < 2:
        return replace(
            result,
            status="preliminary",
            reason="Мало наблюдений в профиле.",
            calculation=calc,
            preliminary=calc.points,
        )
    return replace(
        result,
        status="complete",
        reason="Оба итога, достаточное число наблюдений.",
        calculation=calc,
        score=calc.points,
        automatic=True,
    )


def _lexical_tags(view: FrequencySnapshot, identity: Identity) -> set[str]:
    key = term_key(identity.lemma)
    return {
        tag
        for entry in view.lexical(key)
        for fact in facts(key, entry, "", "")
        if reading_key(fact.reading) == identity.reading
        for _, sense in fact.senses
        for tag in sense["pos"]
    }


_TRANSITIVITY = {"他動詞": "vt", "自動詞": "vi"}
_LEXICAL_HINTS = {
    "サ変": ("vs", (_COMMON_NOUN, "副詞")),
    "形状詞": ("adj-na", ("名詞-普通名詞-一般",)),
    "の形容詞": ("adj-no", ("形状詞",)),
    "副詞": ("adv", (_COMMON_NOUN,)),
    "名詞": ("n", ("代名詞", "形状詞")),
}


def _lexical_match(view: FrequencySnapshot, identity: Identity, request: Request) -> bool:
    pos = request.pos
    if _matches(identity, request):
        return _documented_match(view, identity, pos)
    if not pos or not identity.pos or not _matches(identity, replace(request, pos=None)):
        return False
    return _functional_match(view, identity, request, pos)


def _documented_match(view: FrequencySnapshot, identity: Identity, pos: str | None) -> bool:
    if not pos or pos not in _TRANSITIVITY:
        return True
    if identity.sublemma in _TRANSITIVITY:
        return identity.sublemma == pos
    tags = _lexical_tags(view, identity)
    return not tags.intersection(_TRANSITIVITY.values()) or _TRANSITIVITY[pos] in tags


def _functional_match(
    view: FrequencySnapshot, identity: Identity, request: Request, pos: str
) -> bool:
    common = _pos_matches(identity.pos, _COMMON_NOUN)
    if pos == "副詞":
        if common or _pos_matches(identity.pos, "形状詞"):
            return True
        return not _pos_matches(identity.pos, "名詞") and bool(
            _lexical_tags(view, identity) & {"adv", "adv-to"}
        )
    if pos == "代名詞":
        return common and "pn" in _lexical_tags(view, identity)
    if pos == "名詞-数詞" and common:
        return True
    if pos == "サ変" and request.reading and common:
        return True
    hint = _LEXICAL_HINTS.get(pos)
    if hint is None:
        return False
    tag, groups = hint
    return any(_pos_matches(identity.pos, group) for group in groups) and tag in _lexical_tags(
        view, identity
    )


def _matching_options(
    view: FrequencySnapshot, options: tuple[Identity, ...], request: Request
) -> list[Identity]:
    matches = [item for item in options if _lexical_match(view, item, request)]
    # Переход между таксономиями нужен лишь там, где нет прямого соответствия.
    direct = {item.reading for item in matches if _matches(item, request)}
    return [item for item in matches if item.reading not in direct or _matches(item, request)]


def _choose(
    view: FrequencySnapshot, result: Result, options: dict[Identity, dict[str, FrequencyEntry]]
) -> Result:
    choices = _matching_options(view, tuple(options), result.request)
    if len(choices) != 1:
        return replace(
            result,
            status="ambiguous" if choices else "unresolved",
            reason="Уточните написание, чтение, часть речи или подтип.",
            candidates=tuple(sorted(choices, key=_identity_order)),
        )
    chosen = choices[0]
    rows = options[chosen]
    evidence = tuple(
        _evidence(
            e.source,
            "not_listed" if e.status == "match" else e.status,
            rows.get(e.source),
            e.weight,
        )
        for e in result.evidence
    )
    return _estimate(replace(result, identity=chosen, evidence=evidence))


def _add_observed(
    candidates: list[_Candidate],
    identity: Identity,
    key: str,
    lexical_pos: tuple[str, ...],
    anchors: frozenset[tuple[str, int]],
    source: str,
    row: FrequencyEntry,
) -> Identity | None:
    for candidate in candidates:
        if candidate.identity != identity:
            continue
        seen = candidate.seen.setdefault(source, {}).setdefault(identity, [])
        if row in seen:
            candidate.keys.add(key)
            candidate.anchors.update(anchors)
            return None
        combined = _combined_identity_rows([*seen, row])
        if combined is None:
            return identity
        seen.append(row)
        candidate.rows.setdefault(source, {})[identity] = combined
        candidate.keys.add(key)
        candidate.anchors.update(anchors)
        return None
    candidates.append(
        _Candidate(
            identity,
            {key},
            identity.reading,
            lexical_pos,
            set(anchors),
            {source: {identity: row}},
            {source: {identity: [row]}},
        )
    )
    return None


def _combined_identity_rows(rows: list[FrequencyEntry]) -> FrequencyEntry | None:
    if len(rows) == 1:
        return rows[0]
    first = _total(rows[0])
    if first.tokens is None or first.count is None:
        return None
    count = 0
    for row in rows:
        total = _total(row)
        if total.tokens != first.tokens or total.count is None:
            return None
        count += total.count
    if count > first.tokens:
        return None
    return FrequencyEntry(
        rows[0].term,
        rows[0].reading,
        rows[0].pos,
        rows[0].sublemma,
        None,
        (Observation("total", count, first.tokens, None, None),),
    )


def _fallback_status(status: str, allow_identity: bool) -> bool:
    allowed = {"not_listed", "incomplete", "unavailable"}
    if allow_identity:
        allowed.add("unresolved")
    return status in allowed


def _equivalent(one: _Candidate, other: _Candidate) -> bool:
    if (
        one.reading != other.reading
        or one.pos != other.pos
        or one.identity.sublemma != other.identity.sublemma
    ):
        return False
    if one.anchors and other.anchors:
        return one.anchors == other.anchors
    if one.anchors or other.anchors:
        return False
    return bool(one.keys & other.keys)


def _can_aggregate(one: _Candidate, other: _Candidate) -> bool:
    for source in one.rows.keys() & other.rows.keys():
        totals = [_total(row) for row in (*one.rows[source].values(), *other.rows[source].values())]
        tokens = {total.tokens for total in totals}
        if len(tokens) != 1 or None in tokens or 0 in tokens:
            return False
        if any(total.count is None for total in totals):
            return False
    return True


def _merge_observed(candidates: list[_Candidate], base_key: str) -> list[_Candidate]:
    merged: list[_Candidate] = []
    for candidate in candidates:
        target = next(
            (
                item
                for item in merged
                if _equivalent(item, candidate) and _can_aggregate(item, candidate)
            ),
            None,
        )
        if target is None:
            merged.append(candidate)
            continue
        target.keys.update(candidate.keys)
        _merge_seen(target, candidate)
        if (
            term_key(candidate.identity.lemma) == base_key
            and term_key(target.identity.lemma) != base_key
        ):
            target.identity = candidate.identity
    return merged


def _merge_seen(target: _Candidate, candidate: _Candidate) -> None:
    for source, entries in candidate.seen.items():
        target_seen = target.seen.setdefault(source, {})
        target_rows = target.rows.setdefault(source, {})
        for identity, rows in entries.items():
            bucket = target_seen.setdefault(identity, [])
            bucket.extend(row for row in rows if row not in bucket)
            combined = _combined_identity_rows(bucket)
            if combined is not None:
                target_rows[identity] = combined


def _row_candidates(
    row: FrequencyEntry,
    reading: str,
    positions: list[str],
    mapping: dict[str, set[tuple[str, int]]] | None,
) -> list[tuple[Identity, tuple[str, ...], frozenset[tuple[str, int]]]]:
    if mapping is not None and reading not in mapping:
        return []
    anchors = frozenset(mapping.get(reading, ())) if mapping is not None else frozenset()
    if positions:
        return [
            (Identity(row.term, reading, pos, row.sublemma), _pos_parts(pos), anchors)
            for pos in positions
        ]
    if mapping is not None and reading in mapping:
        return [(Identity(row.term, reading, row.pos, row.sublemma), _pos_parts(row.pos), anchors)]
    return []


def _ordered_keys(variants: dict[str, _Variant], base_key: str) -> list[str]:
    keys = sorted(variants)
    if base_key in variants:
        keys.remove(base_key)
        keys.insert(0, base_key)
    return keys


def _positions(forms: tuple[tuple[str, str], ...], reading: str, row_pos: str | None) -> list[str]:
    return [
        pos
        for form_reading, pos in forms
        if form_reading == reading and (row_pos is None or _pos_compatible(row_pos, pos))
    ]


def _observe_row(
    candidates: list[_Candidate],
    key: str,
    mapping: dict[str, set[tuple[str, int]]] | None,
    forms: tuple[tuple[str, str], ...],
    row: FrequencyEntry,
    source: str,
) -> Identity | None:
    reading = reading_key(row.reading or "") or None
    if reading is None:
        return None
    positions = _positions(forms, reading, row.pos)
    built = _row_candidates(row, reading, positions, mapping)
    if not built:
        return None
    observed = _unknown_row(row) if len(positions) > 1 else row
    duplicate = None
    for identity, lexical_pos, anchors in built:
        duplicate = (
            _add_observed(candidates, identity, key, lexical_pos, anchors, source, observed)
            or duplicate
        )
    return duplicate


def _observations(
    view: FrequencySnapshot,
    analyzer: "Analyzer",
    variants: dict[str, _Variant],
    base_key: str,
) -> tuple[list[_Candidate], dict[str, str], Identity | None]:
    candidates: list[_Candidate] = []
    statuses: dict[str, str] = {}
    base_forms = analyzer.lexicon(base_key)
    for key in _ordered_keys(variants, base_key):
        variant = variants[key]
        mapping = variant.mapping
        forms = (
            tuple(form for form in base_forms if form[0] == variant.reading_only)
            if variant.reading_only is not None
            else analyzer.lexicon(key)
        )
        for response in view.words(key):
            source = response.corpus.source.id
            if statuses.get(source) != "match":
                statuses[source] = response.status
            for row in response.entries:
                duplicate = _observe_row(candidates, key, mapping, forms, row, source)
                if duplicate:
                    return candidates, statuses, duplicate
    return candidates, statuses, None


def _missing(result: Result) -> Result:
    statuses_set = {e.status for e in result.evidence}
    if statuses_set == {"unavailable"}:
        return replace(result, status="unavailable", reason="Нет источников.")
    if "unavailable" in statuses_set or not statuses_set <= {"not_listed", "match"}:
        return replace(
            result, status="incomplete", reason="Часть обязательных источников недоступна."
        )
    return replace(result, status="not_listed", reason="Лемма не найдена в таблицах.")


def _covered(
    candidates: list[_Candidate],
    key: str,
    reading: str | None,
    pos_text: str,
    anchors: frozenset[tuple[str, int]],
) -> bool:
    parts = _pos_parts(pos_text)
    for candidate in candidates:
        if candidate.reading != reading or candidate.pos != parts:
            continue
        if anchors and anchors == candidate.anchors:
            return True
        if not anchors and not candidate.anchors and key in candidate.keys:
            return True
    return False


def _extra_spelling(item: _Candidate, exact: list[_Candidate]) -> bool:
    # У альтернативы без строки учитываем только значения, общие с исходным написанием.
    return not item.rows and any(
        item.reading == base.reading
        and item.pos == base.pos
        and item.identity.sublemma == base.identity.sublemma
        and item.anchors & base.anchors
        and len({entry for entry, _ in base.anchors}) == 1
        for base in exact
    )


def _noun_choices(
    view: FrequencySnapshot, choices: list[_Candidate], base_key: str
) -> list[_Candidate]:
    """Для уточнения «существительное» проверяем тип в статье исходного написания."""
    names = [item for item in choices if _pos_matches(item.identity.pos, "名詞-固有名詞")]
    if not names:
        return choices
    ordinary = set()
    for item in choices:
        if not item.anchors or not _pos_matches(item.identity.pos, _COMMON_NOUN):
            continue
        tags = _lexical_tags(view, replace(item.identity, lemma=base_key))
        if "n" in tags and "n-pr" not in tags:
            ordinary.add(item.reading)
    return [item for item in choices if item not in names or item.reading not in ordinary]


def _base_anchors(view: FrequencySnapshot, base_key: str) -> dict[str, set[tuple[str, int]]]:
    result: dict[str, set[tuple[str, int]]] = {}
    for entry in view.lexical(base_key):
        for reading, anchors in _facts(base_key, entry).items():
            result.setdefault(reading, set()).update(anchors)
    return result


def _exact_or_equivalent(item: _Candidate, exact: list[_Candidate]) -> bool:
    return item in exact or any(_equivalent(item, base) for base in exact)


def _base_confirmed(
    view: FrequencySnapshot,
    item: _Candidate,
    exact: list[_Candidate],
    request: Request,
    reading: str | None,
    base_anchors: dict[str, set[tuple[str, int]]],
) -> bool:
    if _exact_or_equivalent(item, exact):
        return True
    return bool(
        item.anchors
        and reading is not None
        and item.anchors <= base_anchors.get(reading, set())
        and _lexical_match(view, item.identity, request)
    )


def _refine_variants(
    analyzer: "Analyzer", candidates: list[_Candidate], request: Request, base_key: str
) -> list[_Candidate]:
    if len(candidates) < 2 or request.lemma or request.exact_sublemma or request.sublemma:
        return candidates
    if any(("word", key) in analyzer.personal for key in (base_key, term_key(request.text))):
        return candidates
    exact = [item for item in candidates if base_key in item.keys]
    choices = [
        item for item in candidates if base_key in item.keys or not _extra_spelling(item, exact)
    ]
    if request.pos == "名詞":
        choices = _noun_choices(analyzer.view, choices, base_key)
    if not _KANJI.search(base_key):
        return choices
    base_anchors: dict[str, set[tuple[str, int]]] | None = None
    result: list[_Candidate] = []
    for reading in dict.fromkeys(item.reading for item in choices):
        group = [item for item in choices if item.reading == reading]
        exact_group = [item for item in group if base_key in item.keys]
        if not exact_group:
            result.extend(group)
            continue
        if any(_lexical_match(analyzer.view, item.identity, request) for item in exact_group):
            result.extend(item for item in group if _exact_or_equivalent(item, exact_group))
            continue
        if base_anchors is None:
            base_anchors = _base_anchors(analyzer.view, base_key)
        result.extend(
            item
            for item in group
            if _base_confirmed(analyzer.view, item, exact_group, request, reading, base_anchors)
        )
    return result


def _add_lexical(
    candidates: list[_Candidate],
    analyzer: "Analyzer",
    variants: dict[str, _Variant],
    base_key: str,
) -> None:
    base_forms = analyzer.lexicon(base_key)
    for key in _ordered_keys(variants, base_key):
        variant = variants[key]
        mapping = variant.mapping
        forms = (
            tuple(form for form in base_forms if form[0] == variant.reading_only)
            if variant.reading_only is not None
            else analyzer.lexicon(key)
        )
        for reading, pos_text in forms:
            if mapping is not None and reading not in mapping:
                continue
            anchors = frozenset(mapping.get(reading, ())) if mapping is not None else frozenset()
            if _covered(candidates, key, reading, pos_text, anchors):
                continue
            candidates.append(
                _Candidate(
                    Identity(key, reading, pos_text, None),
                    {key},
                    reading,
                    _pos_parts(pos_text),
                    set(anchors),
                    {},
                )
            )


def _total(entry: FrequencyEntry) -> Observation:
    totals = [item for item in entry.observations if item.group == "total"]
    if len(totals) != 1:
        raise DictionaryError(ErrorKind.INDEX_MISMATCH, "Нарушена структура итогов.")
    return totals[0]


def _unknown_row(row: FrequencyEntry) -> FrequencyEntry:
    total = _total(row)
    return FrequencyEntry(
        row.term,
        row.reading,
        row.pos,
        row.sublemma,
        row.word_type,
        (Observation("total", None, total.tokens, None, None),),
    )


def _combined_entry(
    entries: Mapping[Identity, FrequencyEntry], identity: Identity
) -> FrequencyEntry:
    if len(entries) == 1:
        return next(iter(entries.values()))
    totals = [_total(row) for row in entries.values()]
    tokens = {total.tokens for total in totals}
    if len(tokens) != 1 or None in tokens or 0 in tokens or any(t.count is None for t in totals):
        return FrequencyEntry(
            identity.lemma,
            identity.reading,
            identity.pos,
            identity.sublemma,
            None,
            (Observation("total", None, None, None, None),),
        )
    count = 0
    for total in totals:
        if total.count is None:
            return FrequencyEntry(
                identity.lemma,
                identity.reading,
                identity.pos,
                identity.sublemma,
                None,
                (Observation("total", None, None, None, None),),
            )
        count += total.count
    return FrequencyEntry(
        identity.lemma,
        identity.reading,
        identity.pos,
        identity.sublemma,
        None,
        (Observation("total", count, next(iter(tokens)), None, None),),
    )


type _WordCache = dict[
    tuple[str, Request],
    tuple[Result, dict[Identity, dict[str, FrequencyEntry]], set[Identity]],
]


def _cached_word(
    view: FrequencySnapshot, cache: _WordCache, key: tuple[str, Request], exact: Identity | None
) -> Result | None:
    cached = cache.get(key)
    if cached is None:
        return None
    result, options, aggregated_ids = cached
    if exact is not None:
        if exact not in options:
            return replace(result, status="unresolved")
        options = {exact: options[exact]}
    return _finish_word(view, result, options, aggregated_ids)


def _finish_word(
    view: FrequencySnapshot,
    result: Result,
    options: dict[Identity, dict[str, FrequencyEntry]],
    aggregated_ids: set[Identity],
) -> Result:
    chosen = _choose(view, result, options)
    return replace(chosen, aggregated=True) if chosen.identity in aggregated_ids else chosen


def _remember_word(
    cache: _WordCache,
    key: tuple[str, Request],
    result: Result,
    options: dict[Identity, dict[str, FrequencyEntry]],
    aggregated_ids: set[Identity],
) -> None:
    if len(cache) >= 512:
        cache.clear()
    cache[key] = (result, options, aggregated_ids)


def _word(
    view: FrequencySnapshot,
    analyzer: "Analyzer",
    result: Result,
    head: Identity,
    exact: Identity | None = None,
) -> Result:
    cache_key = (result.normalized, result.request)
    cached = _cached_word(view, analyzer._word_cache, cache_key, exact)
    if cached is not None:
        return cached
    variants = _variants(view, head)
    base_key = head.lemma
    candidates, statuses, duplicate = _observations(view, analyzer, variants, base_key)
    if duplicate:
        return replace(
            result,
            status="ambiguous",
            reason="Различные итоги одной леммы.",
            candidates=(duplicate,),
        )
    evidence = tuple(
        Evidence(name, statuses[name], "UniDic-SUW", weight)
        for name, weight in (("bccwj-suw", PROFILE.written), ("cejc-suw", 1 - PROFILE.written))
    )
    result = replace(result, evidence=evidence)
    if not candidates and {e.status for e in evidence} != {"not_listed"}:
        return _missing(replace(result, candidates=()))
    candidates = _merge_observed(candidates, base_key)
    _add_lexical(candidates, analyzer, variants, base_key)
    candidates = _refine_variants(analyzer, candidates, result.request, base_key)
    if not candidates:
        return _missing(replace(result, candidates=()))
    options: dict[Identity, dict[str, FrequencyEntry]] = {}
    for candidate in candidates:
        options[candidate.identity] = {
            source: _combined_entry(entries, candidate.identity)
            for source, entries in candidate.rows.items()
        }
    result = replace(result, candidates=tuple(sorted(options, key=_identity_order)))
    aggregated_ids = {
        candidate.identity
        for candidate in candidates
        if any(len(rows) > 1 for rows in candidate.rows.values())
    }
    _remember_word(analyzer._word_cache, cache_key, result, options, aggregated_ids)
    if exact is not None:
        if exact not in options:
            return replace(result, status="unresolved")
        options = {exact: options[exact]}
    return _finish_word(view, result, options, aggregated_ids)


def _personal(result: Result, matches: list[tuple[Identity, int]]) -> Result:
    if len(matches) != 1:
        return replace(
            result,
            status="ambiguous",
            reason="Уточните вариант личной записи.",
            candidates=tuple(dict.fromkeys(i for i, _ in matches)),
            identity=None,
            score=None,
            automatic=False,
            preliminary=None,
            calculation=None,
            removal_floor=None,
        )
    identity, score = matches[0]
    return replace(
        result,
        identity=identity,
        unit=identity.unit,
        score=score,
        reference="user",
        status="personal",
        reason="Оценка из пользовательского словаря.",
        automatic=False,
        evidence=(),
        preliminary=None,
        calculation=None,
        removal_floor=None,
    )


class Analyzer:
    def __init__(
        self,
        view: FrequencySnapshot,
        operation: Operation | None = None,
        *,
        versions: tuple[str, str] | None = None,
    ):
        self.view = view
        self.operation = operation or Operation()
        try:
            self._dictionary = Dictionary(dict="core")
            self.tokenizer = self._dictionary.tokenizer(mode=SplitMode.A)
            self.compounds = self._dictionary.tokenizer(mode=SplitMode.C)
        except SudachiError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE,
                "Не удалось загрузить словарь морфологического анализа.",
                "sudachi",
            ) from error
        self._lexicon: dict[str, tuple[tuple[str, str], ...]] = {}
        self._word_cache: _WordCache = {}
        self._reading_variants: dict[str, frozenset[str]] = {}
        self.personal: dict[tuple[str, str], list[tuple[Identity, int]]] = {}
        seen_personal: set[tuple[Identity, int]] = set()
        for e in view.personal:
            if e.frequency is not None:
                lemma, reading = e.pair
                item = (
                    Identity(lemma, reading or None, e.pos, e.sublemma, e.unit, "user"),
                    e.frequency,
                )
                if item not in seen_personal:
                    seen_personal.add(item)
                    self.personal.setdefault((e.unit, lemma), []).append(item)
        self.positions: Positions | None = None
        self._positions_error: tuple[ErrorKind, str, str | None] | None = None
        self.revisions = view.revisions()
        self.revisions["sudachi"] = versions or (version("sudachipy"), version("sudachidict-core"))

    def lexicon(self, term: str) -> tuple[tuple[str, str], ...]:
        key = term_key(term)
        if key not in self._lexicon:
            items = set()
            for morpheme in self._dictionary.lookup(key):
                if term_key(morpheme.dictionary_form()) != key:
                    continue
                reading = reading_key(morpheme.dictionary_form_morpheme().reading_form())
                pos = _sudachi_pos(morpheme.part_of_speech()[:4])
                if reading and pos:
                    items.add((reading, pos))
            if len(self._lexicon) >= 8192:
                self._lexicon.clear()
            self._lexicon[key] = tuple(sorted(items))
        return self._lexicon[key]

    def reading_matches(self, text: str, term: str) -> bool:
        """Подтверждает исходное написание или подтверждённый словарный вариант."""
        key = term_key(text)
        requested = term_key(term)
        if requested == key:
            return True
        variants = self._reading_variants.get(key)
        if variants is None:
            parts = self._parts(key)
            if not parts:
                return False
            head = self._compound_noun(key, parts) or _head_identity(parts[0])
            variants = frozenset(_variants(self.view, head))
            if len(self._reading_variants) >= 1024:
                self._reading_variants.clear()
            self._reading_variants[key] = variants
        return requested in variants

    def analyze(self, request: Request) -> Result:
        self.view.check_active()
        self.operation.check()
        try:
            return self._resolve(request)
        except SudachiError as error:
            raise DictionaryError(
                ErrorKind.INVALID_INPUT, "Ошибка морфологического разбора."
            ) from error

    def candidate(self, result: Result, identity: Identity) -> Result:
        """Адресная оценка только для предложенного варианта исходного запроса."""
        self.view.check_active()
        self.operation.check()
        if result.status != "ambiguous" or identity not in result.candidates:
            raise ValueError("Вариант недоступен.")
        if identity.origin == "user":
            matches = [
                item
                for item in self.personal.get((identity.unit, identity.lemma), ())
                if item[0] == identity
            ]
            return _personal(result, matches)
        records = self._candidate_records(result, identity)
        if records:
            return _personal(result, records)
        parts = self._parts(result.normalized)
        head = self._compound_noun(result.normalized, parts) or _head_identity(parts[0])
        head = self._exact_head(result, head)
        chosen = _word(self.view, self, result, head, identity)
        return chosen if parts[0].is_oov() or not head.pos else self._word_fallback(chosen, head)

    def _candidate_records(self, result: Result, identity: Identity) -> list[tuple[Identity, int]]:
        matches: list[tuple[Identity, int]] = []
        selected = [identity]
        for key in dict.fromkeys((term_key(result.normalized), identity.lemma)):
            for record, value in self.personal.get((identity.unit, key), ()):
                if self._record_applies(record, result.request, result.candidates, selected):
                    matches.append((record, value))
        return matches

    def _parts(self, key: str) -> list[Morpheme]:
        parts = list(self.tokenizer.tokenize(key))
        if len(parts) > 1:
            whole = list(self.compounds.tokenize(key))
            if (
                len(whole) == 1
                and not whole[0].is_oov()
                and whole[0].part_of_speech()[0] == "名詞"
                and term_key(whole[0].dictionary_form()) == key
            ):
                return whole
            if (
                bool(whole)
                and len(whole) < len(parts)
                and not whole[0].is_oov()
                and whole[0].part_of_speech()[0] in {"動詞", "形容詞", "形状詞"}
                and all(m.part_of_speech()[0] == "助動詞" for m in whole[1:])
            ):
                return whole
        return parts

    def _exact_head(self, result: Result, head: Identity) -> Identity:
        """Сохранить самостоятельную лемму, если разбор словоформы противоречит уточнениям."""
        key = result.normalized
        request = result.request
        if key == head.lemma or _matches(head, request):
            return head
        if any(_matches(Identity(key, r, p, None), request) for r, p in self.lexicon(key)):
            return Identity(key, None, None, None)
        if request.reading and any(
            reading_key(fact.reading) == reading_key(request.reading)
            for entry in self.view.lexical(key)
            for fact in facts(key, entry, "", "")
        ):
            return Identity(key, reading_key(request.reading), None, None)
        return head

    def _compound_noun(self, key: str, parts: list[Morpheme]) -> Identity | None:
        if len(parts) < 2 or any(m.is_oov() or m.part_of_speech()[0] != "名詞" for m in parts):
            return None
        # Для цельной леммы вне Sudachi нужны точное написание и согласованное чтение.
        reading = reading_key("".join(m.reading_form() for m in parts))
        pairs = {
            (reading_key(fact.reading), tag)
            for entry in self.view.lexical(key)
            for fact in facts(key, entry, "", "")
            for _, sense in fact.senses
            for tag in sense["pos"]
        }
        if pairs != {(reading, "n")}:
            return None
        return Identity(key, reading, "名詞", None)

    @staticmethod
    def _counter_part(part: Morpheme) -> bool:
        pos = part.part_of_speech()
        return not part.is_oov() and (
            (pos[0] == "接尾辞" and "助数詞" in pos)
            or (pos[0] == "名詞" and any("助数詞" in level for level in pos))
        )

    def _counter_identity(
        self, key: str, parts: list[Morpheme], request: Request
    ) -> Identity | None:
        if (
            request.unit == "expression"
            or len(parts) < 2
            or parts[0].part_of_speech()[:2] != ("名詞", "数詞")
            or not all(self._counter_part(part) for part in parts[1:])
        ):
            return None
        pos = request.pos or _sudachi_pos(parts[0].part_of_speech()[:4])
        reading = reading_key(request.reading) if request.reading else None
        return Identity(key, reading, pos, None)

    def _counter_fallback_allowed(self, request: Request, identity: Identity) -> bool:
        if request.pos is not None and not _pos_matches("名詞-数詞", request.pos):
            return False
        if request.reading is None:
            return True
        allowed = {
            reading
            for entry in self.view.lexical(identity.lemma)
            for reading in _facts(identity.lemma, entry)
        }
        if not allowed:
            allowed = {reading_key(reading) for reading, _ in self.lexicon(identity.lemma)}
        if not allowed:
            parsed = self.tokenizer.tokenize(f"{identity.lemma}。")
            allowed = {
                reading_key(
                    "".join(
                        part.reading_form()
                        for part in parsed
                        if part.part_of_speech()[0] not in {"補助記号", "記号"}
                    )
                )
            }
        return reading_key(request.reading) in allowed

    def _resolve(self, request: Request) -> Result:
        key = term_key(strip_japanese_field(request.text))
        parts = (
            list(self.tokenizer.tokenize(key)) if request.unit == "expression" else self._parts(key)
        )
        word = len(parts) == 1 or (
            bool(parts)
            and parts[0].part_of_speech()[0] in {"動詞", "形容詞", "形状詞"}
            and all(m.part_of_speech()[0] == "助動詞" for m in parts[1:])
        )
        noun = (
            self._compound_noun(key, parts) if not word and request.unit != "expression" else None
        )
        counter = False
        if not word and noun is None:
            noun = self._counter_identity(key, parts, request)
            counter = noun is not None
        unit = request.unit
        automatic = unit == "auto"
        if unit == "auto":
            unit = "word" if word or noun else "expression"
        result = Result(
            request,
            key,
            unit,
            tuple(map(token, parts)),
            self.revisions.copy(),
            "unresolved",
            "Недостаточно данных для разбора.",
        )
        if unit == "word":
            return self._word_result(
                result,
                parts,
                _head_identity(parts[0]) if word else noun,
                counter=counter,
            )
        return self._expression_result(result, key, parts, automatic)

    def _word_result(
        self, result: Result, parts: list, head: Identity | None, *, counter: bool = False
    ) -> Result:
        if not head:
            return self._override(result, result.normalized)
        if self._punctuated(parts):
            return result
        head = self._exact_head(result, head)
        resolved = _word(self.view, self, result, head)
        resolved = self._override(resolved, head.lemma)
        if parts[0].is_oov() and not counter:
            return resolved
        if not head.pos and not counter:
            if resolved.identity is None:
                return resolved
            return self._word_fallback(resolved, resolved.identity)
        if counter:
            return self._word_fallback(resolved, head, allow_identity=True)
        return self._word_fallback(resolved, head)

    def _fallback_options(
        self, result: Result, identity: Identity, allow_identity: bool
    ) -> tuple[Identity, ...]:
        if allow_identity:
            return (identity,)
        options = result.candidates or tuple(
            Identity(identity.lemma, r, p, None) for r, p in self.lexicon(identity.lemma)
        )
        return options or (identity,)

    def _fallback_identity(
        self, result: Result, options: tuple[Identity, ...], identity: Identity
    ) -> Identity | None:
        matching = [
            item
            for item in options
            if item.lemma == identity.lemma
            and (identity.reading is None or reading_key(item.reading or "") == identity.reading)
            and (identity.pos is None or _pos_compatible(item.pos, identity.pos))
        ]
        if len(matching) != 1:
            return None
        chosen = matching[0]
        if not _lexical_match(self.view, chosen, result.request) or chosen.sublemma:
            return None
        if result.identity != chosen and (result.identity or len(options) > 1):
            return None
        return chosen

    def _fallback_sequence(self, lemma: str, allow_identity: bool) -> tuple[Token, ...]:
        parsed = list(self.tokenizer.tokenize(f"{lemma}。" if allow_identity else lemma))
        if allow_identity and parsed and parsed[-1].part_of_speech()[0] in {"補助記号", "記号"}:
            parsed.pop()
        return tuple(map(token, parsed))

    def _word_fallback(
        self, result: Result, identity: Identity, *, allow_identity: bool = False
    ) -> Result:
        item = self.view.sources.get("tatoeba-jpn")
        if (
            not _fallback_status(result.status, allow_identity)
            or item is None
            or not item.origin_confirmed
        ):
            return result
        if allow_identity and not self._counter_fallback_allowed(result.request, identity):
            return result
        options = self._fallback_options(result, identity, allow_identity)
        chosen = self._fallback_identity(result, options, identity)
        if chosen is None:
            return result
        sequence = self._fallback_sequence(identity.lemma, allow_identity)
        try:
            estimate = self._expression(
                replace(
                    result,
                    sequence=sequence,
                    identity=chosen,
                    reference="tatoeba-sudachi-a",
                )
            )
        except DictionaryError as error:
            if error.kind == ErrorKind.CANCELLED:
                raise
            return result
        if estimate.preliminary is None:
            return replace(result, identity=chosen)
        return replace(estimate, evidence=(*result.evidence, *estimate.evidence))

    def _expression_result(self, result: Result, key: str, parts: list, automatic: bool) -> Result:
        request = result.request
        if (
            ((request.reading or request.pos) and not automatic)
            or request.sublemma
            or request.exact_sublemma
            or request.lemma
        ):
            raise DictionaryError(
                ErrorKind.INVALID_INPUT, "Чтение, часть речи и подтип применимы к словам."
            )
        if personal := self._personal_records(
            result.unit, key, automatic=automatic, request=request
        ):
            return _personal(result, personal)
        if not parts or self._punctuated(parts):
            return result
        if len(parts) < 2 or any(m.is_oov() for m in parts):
            return result
        return self._expression(replace(result, reference="tatoeba-sudachi-a"))

    @staticmethod
    def _punctuated(parts: list) -> bool:
        return any(m.part_of_speech()[0] in {"補助記号", "空白", "記号"} for m in parts)

    def _personal_records(
        self, unit: str, key: str, *, automatic: bool, request: Request
    ) -> list[tuple[Identity, int]]:
        records = list(self.personal.get((unit, key), ()))
        if automatic and unit == "expression":
            records.extend(
                item
                for item in self.personal.get(("word", key), ())
                if _request_matches_identity(item[0], request)
            )
        return records

    def _override(self, result: Result, lemma: str) -> Result:
        request = result.request
        target = term_key(request.lemma) if request.lemma is not None else lemma
        records = list(self.personal.get(("word", result.normalized), ()))
        if target != result.normalized:
            records.extend(self.personal.get(("word", target), ()))
        if not records or result.status == "ambiguous":
            return result
        # Личная запись с явным подтипом должна сопоставляться с fallback-вариантами.
        options = result.candidates or tuple(
            Identity(target, r, p, request.sublemma) for r, p in self.lexicon(target)
        )
        selected = _matching_options(self.view, options, request)
        if len(selected) > 1:
            return replace(
                result,
                status="ambiguous",
                candidates=tuple(selected),
                identity=None,
                score=None,
                preliminary=None,
                automatic=False,
                calculation=None,
                removal_floor=None,
                reason="Уточните вариант слова.",
            )
        matches = []
        for identity, value in records:
            if self._record_applies(identity, request, options, selected):
                matches.append((identity, value))
        return _personal(result, matches) if matches else result

    def _record_applies(
        self,
        identity: Identity,
        request: Request,
        options: tuple[Identity, ...],
        selected: list[Identity],
    ) -> bool:
        if not _request_matches_identity(identity, request):
            return False
        if not options:
            return True
        applicable = [
            option for option in options if _candidate_applicable(option, identity, request)
        ]
        return applicable == selected and len(applicable) == 1

    def _expression(self, result: Result) -> Result:
        if self._positions_error is not None:
            raise DictionaryError(*self._positions_error)
        item = self.view.sources.get("tatoeba-jpn")
        if item is None or not item.origin_confirmed:
            return replace(
                result,
                status="unavailable" if item is None else "unconfirmed",
                reason="Нет подтверждённого снимка Tatoeba.",
            )
        if self.positions is None:
            try:
                self.positions = Positions(self.view.sentences(), self.tokenizer, self.operation)
            except DictionaryError as error:
                if error.kind == ErrorKind.CANCELLED:
                    raise
                self._positions_error = (error.kind, error.message, error.location)
                raise
        hits = self.positions.lookup(result.sequence, self.operation)
        item_data = Evidence(
            "tatoeba-jpn",
            "match",
            "Sudachi-A",
            1,
            hits.count,
            hits.tokens,
            hits.count / hits.tokens * 1e6 if hits.tokens else None,
        )
        result = replace(result, occurrences=hits, evidence=(item_data,))
        if not hits.count:
            return replace(result, status="insufficient", reason="Нет совпадений конструкции.")
        calc = calculate((Sample(hits.count, hits.tokens, 1),))
        reason = (
            "Единичный контекст."
            if hits.distinct_contexts < 2
            else "Учебные предложения, переносимость на профиль SUW неизвестна."
        )
        return replace(
            result,
            status="preliminary",
            reason=reason,
            calculation=calc,
            preliminary=calc.points,
            removal_floor=removal_floor((Sample(hits.count, hits.tokens, 1),)),
        )
