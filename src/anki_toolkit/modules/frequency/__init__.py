"""Оценка частотности в пределах одного снимка словарей."""

from collections.abc import Mapping
from copy import replace
from dataclasses import dataclass
from importlib.metadata import version
from typing import Literal
from unicodedata import normalize

from sudachipy import Dictionary, Morpheme, SplitMode
from sudachipy.errors import SudachiError

from anki_toolkit.core.text import reading_key, strip_japanese_field, term_key
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.dictionaries.frequency import FrequencyEntry, Observation
from anki_toolkit.dictionaries.lexical import LexicalEntry, facts
from anki_toolkit.dictionaries.model import usable_text
from anki_toolkit.dictionaries.service import FrequencySnapshot

from .expressions import Occurrences, Positions, Token, token
from .model import PROFILE, Calculation, Profile, Sample, calculate, removal_floor

_POS_ALIASES: dict[str, str] = {}


def _pos_key(value: str) -> str:
    return "".join(char for char in normalize("NFKC", value).casefold() if char.isalnum())


def _pos_alias(canonical: str, *aliases: str) -> None:
    for alias in (canonical, *aliases):
        _POS_ALIASES[_pos_key(alias)] = canonical


_pos_alias(
    "名詞",
    "noun",
    "существительное",
    "имя существительное",
    "名词",
)
_pos_alias(
    "名詞-数詞",
    "数詞",
    "numeral",
    "числительное",
    "имя числительное",
    "数词",
)
_pos_alias("代名詞", "pronoun", "местоимение", "代词", "代名词")
_pos_alias(
    "形状詞",
    "形容動詞",
    "形容动词",
    "形状词",
    "adjectival",
    "adjectival noun",
    "adjectival verb",
    "na-adjective",
    "na adjective",
    "(na) adjective",
    "adjective (na)",
    "(な) adjective",
    "な形容詞",
    "ナ形容詞",
    "な形容词",
    "ナ形容词",
    "(な)形容詞",
    "(な)形容词",
    "な-形容詞",
    "な-形容词",
    "(な) прилагательное",
    "な-прилагательное",
    "на-прилагательное",
    "прилагательное (な)",
    "прилагательное (на)",
    "полуприлагательное",
    "адъективное существительное",
    "предикативное прилагательное",
)
_pos_alias(
    "形容詞",
    "adjective",
    "прилагательное",
    "имя прилагательное",
    "i-adjective",
    "i adjective",
    "(i) adjective",
    "adjective (i)",
    "い形容詞",
    "イ形容詞",
    "い形容词",
    "(い) adjective",
    "(い)形容詞",
    "(い)形容词",
    "(い) прилагательное",
    "い-прилагательное",
    "и-прилагательное",
    "прилагательное (い)",
    "прилагательное (и)",
    "形容词",
)
_pos_alias(
    "連体詞",
    "連體詞",
    "连体词",
    "adnominal",
    "adnominal adjective",
    "prenominal adjective",
    "pre-noun adjectival",
    "адноминальное прилагательное",
    "атрибутивное прилагательное",
)
_pos_alias("副詞", "adverb", "наречие", "副词")
_pos_alias("接続詞", "conjunction", "союз", "连词", "接续词")
_pos_alias(
    "感動詞",
    "間投詞",
    "间投词",
    "interjection",
    "междометие",
    "感叹词",
    "感动词",
)
_pos_alias("動詞", "verb", "глагол", "动词")
_pos_alias(
    "助動詞",
    "auxiliary verb",
    "auxiliary",
    "вспомогательный глагол",
    "助动词",
)
_pos_alias("助詞", "particle", "частица", "助词")
_pos_alias(
    "接頭辞",
    "接頭詞",
    "接頭語",
    "prefix",
    "приставка",
    "префикс",
    "接头词",
    "前缀",
)
_pos_alias(
    "接尾辞",
    "接尾詞",
    "接尾語",
    "suffix",
    "суффикс",
    "接尾词",
    "后缀",
)
_pos_alias(
    "補助記号",
    "辅助符号",
    "supplementary symbol",
    "auxiliary symbol",
    "дополнительный знак",
    "вспомогательный знак",
    "знак препинания",
)
_pos_alias("記号", "記號", "符号", "记号", "symbol", "sign", "символ", "знак")
_pos_alias("空白", "whitespace", "space", "blank", "пробел", "空格")
_pos_alias("連語", "phrase", "collocation", "словосочетание", "词组")


def _normalize_pos(value: str | None) -> str | None:
    if not isinstance(value, str):
        return value
    text = normalize("NFKC", value).strip()
    if not text:
        return text
    if canonical := _POS_ALIASES.get(_pos_key(text)):
        return canonical
    for index, char in enumerate(text):
        if char != "-":
            continue
        tail = text[index + 1 :].strip()
        if tail and (canonical := _POS_ALIASES.get(_pos_key(text[:index]))):
            return f"{canonical}-{tail}"
    return text


@dataclass(frozen=True, slots=True)
class Request:
    text: str
    unit: Literal["auto", "word", "expression"] = "auto"
    reading: str | None = None
    pos: str | None = None
    sublemma: str | None = None

    def __post_init__(self):
        if isinstance(self.pos, str) and len(self.pos) > 512:
            raise DictionaryError(
                ErrorKind.INVALID_INPUT,
                "Проверьте текст, чтение, часть речи, подтип и тип запроса.",
            )
        if self.pos is not None:
            object.__setattr__(self, "pos", _normalize_pos(self.pos))
        if (
            self.unit not in ("auto", "word", "expression")
            or not self.text
            or any(
                not isinstance(v, str) or not usable_text(v) or len(v) > 512
                for v in (self.text, self.reading, self.pos, self.sublemma)
                if v is not None
            )
        ):
            raise DictionaryError(
                ErrorKind.INVALID_INPUT,
                "Проверьте текст, чтение, часть речи, подтип и тип запроса.",
            )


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
            object.__setattr__(self, "pos", _normalize_pos(self.pos))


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


def _variants(view: FrequencySnapshot, head: Morpheme) -> dict[str, _Variant]:
    lemma = term_key(head.dictionary_form())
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
    head_reading = reading_key(head.dictionary_form_morpheme().reading_form())
    if confirmed:
        confirmed.setdefault(head_reading, set())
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


def _pos_matches(candidate: str | None, requested: str) -> bool:
    actual, asked = _pos_parts(candidate), _pos_parts(requested)
    return bool(actual and asked and actual[: len(asked)] == asked)


def _matches(candidate: Identity, request: Request) -> bool:
    if request.reading and reading_key(request.reading) != candidate.reading:
        return False
    if request.pos and not _pos_matches(candidate.pos, request.pos):
        return False
    return request.sublemma is None or candidate.sublemma == request.sublemma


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
    if len(data) != 2:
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


def _choose(result: Result, options: dict[Identity, dict[str, FrequencyEntry]]) -> Result:
    choices = [i for i in options if _matches(i, result.request)]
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
        previous = candidate.rows.setdefault(source, {}).get(identity)
        if previous is not None:
            return identity if previous != row else None
        candidate.rows[source][identity] = row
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
        )
    )
    return None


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
        for source, entries in candidate.rows.items():
            target.rows.setdefault(source, {}).update(entries)
        if (
            term_key(candidate.identity.lemma) == base_key
            and term_key(target.identity.lemma) != base_key
        ):
            target.identity = candidate.identity
    return merged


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
        if anchors and candidate.anchors and anchors == candidate.anchors:
            return True
        if not anchors and not candidate.anchors and key in candidate.keys:
            return True
    return False


def _add_lexical(
    candidates: list[_Candidate],
    analyzer: "Analyzer",
    variants: dict[str, _Variant],
    base_key: str,
) -> None:
    base_forms = analyzer.lexicon(base_key)
    for key in sorted(variants):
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


def _word(
    view: FrequencySnapshot,
    analyzer: "Analyzer",
    result: Result,
    head: Morpheme,
    exact: Identity | None = None,
) -> Result:
    variants = _variants(view, head)
    base_key = term_key(head.dictionary_form())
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
    if not candidates:
        return _missing(replace(result, candidates=()))
    options: dict[Identity, dict[str, FrequencyEntry]] = {}
    for candidate in candidates:
        options[candidate.identity] = {
            source: _combined_entry(entries, candidate.identity)
            for source, entries in candidate.rows.items()
        }
    result = replace(
        result,
        candidates=tuple(sorted(options, key=_identity_order)),
    )
    if exact is not None:
        if exact not in options:
            return replace(result, status="unresolved")
        options = {exact: options[exact]}
    chosen = _choose(result, options)
    aggregated = any(
        c.identity == chosen.identity and any(len(rows) > 1 for rows in c.rows.values())
        for c in candidates
    )
    return replace(chosen, aggregated=True) if aggregated else chosen


def _personal(result: Result, matches: list[tuple[Identity, int]]) -> Result:
    if len(matches) != 1:
        return replace(
            result,
            status="ambiguous",
            reason="Уточните вариант личной записи.",
            candidates=tuple(i for i, _ in matches),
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
        except SudachiError as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE,
                "Не удалось загрузить словарь морфологического анализа.",
                "sudachi",
            ) from error
        self._lexicon: dict[str, tuple[tuple[str, str], ...]] = {}
        self.personal: dict[tuple[str, str], list[tuple[Identity, int]]] = {}
        for e in view.personal:
            if e.frequency is not None:
                lemma, reading = e.pair
                self.personal.setdefault((e.unit, lemma), []).append(
                    (
                        Identity(lemma, reading or None, e.pos, e.sublemma, e.unit, "user"),
                        e.frequency,
                    )
                )
        self.positions: Positions | None = None
        self._positions_error: tuple[ErrorKind, str, str | None] | None = None
        self.revisions = {
            name: (i.archive.index.revision, i.archive.sha256)
            for name, i in sorted(view.sources.items())
        }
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
        head = next(iter(self.tokenizer.tokenize(result.normalized)))
        return _word(self.view, self, result, head, identity)

    def _candidate_records(self, result: Result, identity: Identity) -> list[tuple[Identity, int]]:
        matches: list[tuple[Identity, int]] = []
        selected = [identity]
        for key in dict.fromkeys((term_key(result.normalized), identity.lemma)):
            for record, value in self.personal.get((identity.unit, key), ()):
                if self._record_applies(record, result.request, result.candidates, selected):
                    matches.append((record, value))
        return matches

    def _resolve(self, request: Request) -> Result:
        key = term_key(strip_japanese_field(request.text))
        parts = list(self.tokenizer.tokenize(key))
        word = len(parts) == 1 or (
            bool(parts)
            and parts[0].part_of_speech()[0] in {"動詞", "形容詞"}
            and all(m.part_of_speech()[0] == "助動詞" for m in parts[1:])
        )
        unit = request.unit
        automatic = unit == "auto"
        if unit == "auto":
            unit = "word" if word else "expression"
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
            return self._word_result(result, parts, word)
        return self._expression_result(result, key, parts, automatic)

    def _word_result(self, result: Result, parts: list, word: bool) -> Result:
        if not word:
            return self._override(result, result.normalized)
        if self._punctuated(parts):
            return result
        resolved = _word(self.view, self, result, parts[0])
        return self._override(resolved, term_key(parts[0].dictionary_form()))

    def _expression_result(self, result: Result, key: str, parts: list, automatic: bool) -> Result:
        request = result.request
        if request.reading or request.pos or request.sublemma:
            raise DictionaryError(
                ErrorKind.INVALID_INPUT, "Чтение, часть речи и подтип применимы к словам."
            )
        if personal := self._personal_records(result.unit, key, automatic=automatic):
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
        self, unit: str, key: str, *, automatic: bool
    ) -> list[tuple[Identity, int]]:
        records = list(self.personal.get((unit, key), ()))
        if automatic and unit == "expression":
            records.extend(self.personal.get(("word", key), ()))
        return records

    def _override(self, result: Result, lemma: str) -> Result:
        records = list(self.personal.get(("word", result.normalized), ()))
        if lemma != result.normalized:
            records.extend(self.personal.get(("word", lemma), ()))
        if not records or result.status == "ambiguous":
            return result
        options = result.candidates or tuple(
            Identity(lemma, r, p, None) for r, p in self.lexicon(lemma)
        )
        request = result.request
        selected = [i for i in options if _matches(i, request)]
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
        if not _matches(identity, request):
            return False
        if not options:
            return True
        applicable = [
            i
            for i in options
            if (not identity.reading or i.reading == identity.reading)
            and (not identity.pos or _pos_matches(i.pos, identity.pos))
            and (not identity.sublemma or i.sublemma == identity.sublemma)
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
                if error.kind == ErrorKind.INVALID_INPUT:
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
