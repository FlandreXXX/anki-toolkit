"""Оценка частотности в пределах одного снимка словарей."""

from collections.abc import Mapping
from copy import replace
from dataclasses import dataclass
from importlib.metadata import version
from typing import Literal

from sudachipy import Dictionary, Morpheme, SplitMode
from sudachipy.errors import SudachiError

from anki_toolkit.core.text import reading_key, strip_japanese_field, term_key
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.dictionaries.frequency import FrequencyEntry, FrequencyResult
from anki_toolkit.dictionaries.lexical import LexicalEntry, facts
from anki_toolkit.dictionaries.model import usable_text
from anki_toolkit.dictionaries.service import FrequencySnapshot

from .expressions import Occurrences, Positions, Token, token
from .model import PROFILE, Calculation, Profile, Sample, calculate, removal_floor


@dataclass(frozen=True, slots=True)
class Request:
    text: str
    unit: Literal["auto", "word", "expression"] = "auto"
    reading: str | None = None
    pos: str | None = None

    def __post_init__(self):
        if (
            self.unit not in ("auto", "word", "expression")
            or not self.text
            or any(
                not isinstance(v, str) or not usable_text(v) or len(v) > 512
                for v in (self.text, self.reading, self.pos)
                if v is not None
            )
        ):
            raise DictionaryError(ErrorKind.INVALID_INPUT, "Проверьте текст, чтение и тип запроса.")


@dataclass(frozen=True, slots=True)
class Identity:
    lemma: str
    reading: str | None
    pos: str | None
    sublemma: str | None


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
    profile: Profile = PROFILE
    reference: str = "bccwj-cejc"
    removal_floor: int | None = None


def _pairs(lemma: str, entry: LexicalEntry) -> set[tuple[str, int]]:
    return {
        (reading_key(f.reading), index)
        for f in facts(lemma, entry, "", "")
        for index, _ in f.senses
    }


def _variants(view: FrequencySnapshot, head: Morpheme) -> dict[str, set[str] | None]:
    lemma = term_key(head.dictionary_form())
    linked: dict[str, set[str]] = {}
    confirmed: set[str] = set()
    for entry in view.lexical(lemma):
        pairs = _pairs(lemma, entry)
        confirmed.update(r for r, _ in pairs)
        for spelling in entry["spellings"]:
            key = term_key(spelling["text"])
            if key != lemma and (common := pairs & _pairs(key, entry)):
                linked.setdefault(key, set()).update(r for r, _ in common)
    head_reading = reading_key(head.dictionary_form_morpheme().reading_form())
    forms: dict[str, set[str] | None] = dict(linked)
    forms[lemma] = ({head_reading} | confirmed) if confirmed else None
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


def _confirmed(
    identity: Identity,
    allowed: set[str] | None,
    entries: tuple[tuple[str, str], ...],
) -> bool:
    matching = [pos for reading, pos in entries if reading == identity.reading]
    if allowed is not None:
        if (
            matching
            and identity.pos
            and not any(_pos_compatible(pos, identity.pos) for pos in matching)
        ):
            return False
        return identity.reading in allowed or bool(matching)
    return bool(matching) and (
        not identity.pos or any(_pos_compatible(pos, identity.pos) for pos in matching)
    )


def _matches(candidate: Identity, request: Request) -> bool:
    if request.reading and reading_key(request.reading) != candidate.reading:
        return False
    return not request.pos or request.pos in (candidate.pos, (candidate.pos or "").split("-")[0])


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


def _choose(
    result: Result, head: Morpheme, options: dict[Identity, dict[str, FrequencyEntry]]
) -> Result:
    choices = [i for i in options if _matches(i, result.request)]
    if not result.request.pos:
        pos = head.part_of_speech()[0]
        choices = [i for i in choices if (i.pos or "").split("-")[0] == pos]
    if len(choices) != 1:
        return replace(
            result,
            status="ambiguous" if choices else "unresolved",
            reason="Уточните написание, чтение или часть речи.",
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


def _collect(
    response: FrequencyResult,
    allowed: set[str] | None,
    entries: tuple[tuple[str, str], ...],
    options: dict[Identity, dict[str, FrequencyEntry]],
) -> Identity | None:
    source = response.corpus.source.id
    for row in response.entries:
        identity = Identity(row.term, reading_key(row.reading or "") or None, row.pos, row.sublemma)
        if not _confirmed(identity, allowed, entries):
            continue
        by_source = options.setdefault(identity, {})
        if source in by_source and by_source[source] != row:
            return identity
        by_source[source] = row
    return None


def _observations(
    view: FrequencySnapshot,
    analyzer: "Analyzer",
    variants: dict[str, set[str] | None],
) -> tuple[dict[Identity, dict[str, FrequencyEntry]], dict[str, str], Identity | None]:
    options: dict[Identity, dict[str, FrequencyEntry]] = {}
    statuses: dict[str, str] = {}
    for key, allowed in sorted(variants.items()):
        entries = analyzer.lexicon(key)
        for response in view.words(key):
            source = response.corpus.source.id
            if statuses.get(source) != "match":
                statuses[source] = response.status
            duplicate = _collect(response, allowed, entries, options)
            if duplicate:
                return options, statuses, duplicate
    return options, statuses, None


def _missing(result: Result) -> Result:
    statuses_set = {e.status for e in result.evidence}
    if statuses_set == {"unavailable"}:
        return replace(result, status="unavailable", reason="Нет источников.")
    if "unavailable" in statuses_set or not statuses_set <= {"not_listed", "match"}:
        return replace(
            result, status="incomplete", reason="Часть обязательных источников недоступна."
        )
    return replace(result, status="not_listed", reason="Лемма не найдена в таблицах.")


def _covered(options: Mapping[Identity, object], reading: str | None, pos_text: str) -> bool:
    return any(
        identity.reading == reading and _pos_compatible(identity.pos, pos_text)
        for identity in options
    )


def _add_lexical(
    options: dict[Identity, dict[str, FrequencyEntry]],
    analyzer: "Analyzer",
    variants: dict[str, set[str] | None],
) -> None:
    for key, allowed in sorted(variants.items()):
        for reading, pos_text in analyzer.lexicon(key):
            if allowed is not None and reading not in allowed:
                continue
            if _covered(options, reading, pos_text):
                continue
            observed = next(
                (identity.pos for identity in options if _pos_compatible(identity.pos, pos_text)),
                None,
            )
            options.setdefault(Identity(key, reading, observed or pos_text, None), {})


def _word(view: FrequencySnapshot, analyzer: "Analyzer", result: Result, head: Morpheme) -> Result:
    variants = _variants(view, head)
    options, statuses, duplicate = _observations(view, analyzer, variants)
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
    result = replace(result, candidates=tuple(options), evidence=evidence)
    if not options:
        return _missing(result)
    _add_lexical(options, analyzer, variants)
    result = replace(
        result,
        candidates=tuple(sorted(options, key=_identity_order)),
    )
    return _choose(result, head, options)


class Analyzer:
    def __init__(self, view: FrequencySnapshot, operation: Operation | None = None):
        self.view = view
        self.operation = operation or Operation()
        self._dictionary = Dictionary(dict="core")
        self.tokenizer = self._dictionary.tokenizer(mode=SplitMode.A)
        self._lexicon: dict[str, tuple[tuple[str, str], ...]] = {}
        self.positions: Positions | None = None
        self.revisions = {
            name: (i.archive.index.revision, i.archive.sha256)
            for name, i in sorted(view.sources.items())
        }
        self.revisions["sudachi"] = (version("sudachipy"), version("sudachidict-core"))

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

    def _resolve(self, request: Request) -> Result:
        key = term_key(strip_japanese_field(request.text))
        parts = list(self.tokenizer.tokenize(key))
        word = len(parts) == 1 or (
            bool(parts)
            and parts[0].part_of_speech()[0] in {"動詞", "形容詞"}
            and all(m.part_of_speech()[0] == "助動詞" for m in parts[1:])
        )
        unit = request.unit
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
        if not parts or any(m.part_of_speech()[0] in {"補助記号", "空白", "記号"} for m in parts):
            return result
        if unit == "word":
            return _word(self.view, self, result, parts[0]) if word else result
        if request.reading or request.pos:
            raise DictionaryError(
                ErrorKind.INVALID_INPUT, "Чтение и часть речи применимы к словам."
            )
        if len(parts) < 2 or any(m.is_oov() for m in parts):
            return result
        return self._expression(replace(result, reference="tatoeba-sudachi-a"))

    def _expression(self, result: Result) -> Result:
        item = self.view.sources.get("tatoeba-jpn")
        if item is None or not item.origin_confirmed:
            return replace(
                result,
                status="unavailable" if item is None else "unconfirmed",
                reason="Нет подтверждённого снимка Tatoeba.",
            )
        if self.positions is None:
            self.positions = Positions(self.view.sentences(), self.tokenizer, self.operation)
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
