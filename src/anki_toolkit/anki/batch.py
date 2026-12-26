"""План одного окна. Коллекцию читает и изменяет только очередь Anki."""

import json
import logging
import re
import sqlite3
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
from typing import Any, NotRequired, TypedDict, cast
from uuid import uuid4

from anki_toolkit.core.config import FrequencyConfig, FrequencyRule
from anki_toolkit.core.text import known_pos, reading_key, strip_japanese_field, term_key
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.dictionaries.model import Progress

SIZE = 128
STALE = "Данные изменились. Выполните сканирование заново."
_EMPTY = re.compile(r"(?:\s|&nbsp;|<br\s*/?>|</?(?:div|p)>)*", re.I)
_CARD_EMPTY = re.compile(r"(?:[ \t\n\r\f\v]|</?(?:br|div) ?/?>)*", re.I)
_CLOZE = re.compile(r"\{\{c([0-9,]+)::")
# ponytail: regex не разбирает незакрытые rt/rp; заменить на HTMLParser при необходимости.
# Тело аннотации не пересекает границы ruby/rb/rt/rtc: незакрытый rt не вырежет базу.
_RUBY_ANNOTATION = re.compile(
    r"<(rt|rp)\b[^>]*>(?:(?!</?(?:ruby|rb|rt|rtc)\b).)*?</\1\s*>", re.I | re.S
)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_COMMENT_START = "<!--"
_COMMENT_END = "-->"
_ALT_HANDLEBAR = "{{=<% %>=}}"
_LOG = logging.getLogger(__name__)


def has_value(value: str) -> bool:
    return _EMPTY.fullmatch(value) is None


def _strip_ruby_annotations(text: str) -> str:
    """Убрать комментарии, чтения и скобки ruby до HTML-очистки поля."""
    return _RUBY_ANNOTATION.sub("", _HTML_COMMENT.sub("", text))


@dataclass(frozen=True, slots=True)
class _Conditional:
    index: int
    negated: bool
    children: tuple["_Node", ...]


_Node = int | _Conditional


@dataclass(frozen=True, slots=True)
class _Template:
    nodes: tuple[_Node, ...]
    indexes: frozenset[int]


def _template_delimiters(template: str) -> tuple[str, str, str]:
    stripped = template.lstrip()
    if not stripped.startswith(_ALT_HANDLEBAR):
        return template, "{{", "}}"
    while stripped.startswith(_ALT_HANDLEBAR):
        stripped = stripped[len(_ALT_HANDLEBAR) :]
    return stripped, "<%", "%>"


def _tag_token(raw: str) -> tuple[str, str]:
    value = raw.lstrip("{").strip()
    if len(value) < 2:
        return "replacement", value
    kind = {"#": "open", "/": "close", "^": "negated"}.get(value[0])
    if kind is not None:
        return kind, value[1:].lstrip()
    return "replacement", value


def _template_tokens(template: str) -> list[tuple[str, str]]:
    template, start, end = _template_delimiters(template)
    marker = re.compile(
        f"{re.escape(start)}.*?{re.escape(end)}"
        f"|{re.escape(_COMMENT_START)}.*?{re.escape(_COMMENT_END)}",
        re.S,
    )
    tokens: list[tuple[str, str]] = []
    for match in marker.finditer(template):
        text = match.group()
        if not text.startswith(_COMMENT_START):
            tokens.append(_tag_token(text[len(start) : -len(end)]))
    return tokens


def _replacement_index(value: str, fields: dict[str, int]) -> int | None:
    return fields.get(value.rsplit(":", 1)[-1])


def _append_replacement(
    nodes: list[_Node], value: str, fields: dict[str, int], indexes: set[int]
) -> bool:
    index = _replacement_index(value, fields)
    if index is None:
        return False
    indexes.add(index)
    nodes.append(index)
    return True


def _parse_conditional(
    tokens: list[tuple[str, str]],
    fields: dict[str, int],
    indexes: set[int],
    position: int,
    kind: str,
    value: str,
) -> tuple[_Conditional, int] | None:
    index = fields.get(value)
    if index is None:
        return None
    children = _parse_nodes(tokens, fields, indexes, position, value)
    if children is None:
        return None
    nested, position = children
    indexes.add(index)
    return _Conditional(index, kind == "negated", nested), position


def _parse_nodes(
    tokens: list[tuple[str, str]],
    fields: dict[str, int],
    indexes: set[int],
    position: int,
    open_key: str | None,
) -> tuple[tuple[_Node, ...], int] | None:
    nodes: list[_Node] = []
    while position < len(tokens):
        kind, value = tokens[position]
        position += 1
        if kind == "close":
            return (tuple(nodes), position) if open_key == value else None
        if kind == "replacement":
            if not _append_replacement(nodes, value, fields, indexes):
                return None
            continue
        conditional = _parse_conditional(tokens, fields, indexes, position, kind, value)
        if conditional is None:
            return None
        node, position = conditional
        nodes.append(node)
    return (tuple(nodes), position) if open_key is None else None


def _parse_template(template: str, fields: dict[str, int]) -> _Template | None:
    tokens = _template_tokens(template)
    indexes: set[int] = set()
    parsed = _parse_nodes(tokens, fields, indexes, 0, None)
    if parsed is None or parsed[1] != len(tokens):
        return None
    return _Template(parsed[0], frozenset(indexes))


def _template_empty(nodes: tuple[_Node, ...], nonempty: set[int]) -> bool:
    for node in nodes:
        if isinstance(node, int):
            if node in nonempty:
                return False
            continue
        if node.negated:
            if node.index in nonempty:
                continue
        elif node.index not in nonempty:
            continue
        if not _template_empty(node.children, nonempty):
            return False
    return True


def _cloze_reference(content: str) -> str | None:
    parts = [part.strip() for part in content.split("|", 1)[0].split(":")]
    if len(parts) < 2 or not any(part.casefold() in ("cloze", "cloze-only") for part in parts[:-1]):
        return None
    return parts[-1]


def _cloze_fields_in_text(text: str, names: dict[str, int]) -> set[int]:
    found: set[int] = set()
    start = 0
    while (position := text.find("{{", start)) != -1:
        end = text.find("}}", position + 2)
        if end == -1:
            break
        raw = _cloze_reference(text[position + 2 : end].strip())
        if raw is not None and (index := names.get(raw.casefold())) is not None:
            found.add(index)
        start = end + 2
    return found


def _cloze_fields(model: dict[str, Any], fields: list[str]) -> set[int]:
    names = {name.casefold(): index for index, name in enumerate(fields)}
    found: set[int] = set()
    for template in model.get("tmpls", []):
        for key in ("qfmt", "afmt"):
            found |= _cloze_fields_in_text(template.get(key, ""), names)
    return found


class BatchCounts(TypedDict, total=False):
    total: int
    ready: int
    written: int
    writtenAssignments: int
    assignments: int
    replacements: int
    same: int
    protected: int
    ambiguous: int
    complete: int
    personal: int
    unavailable: int
    unconfirmed: int
    insufficient: int
    incomplete: int
    unresolved: int
    not_listed: int
    overlap: int
    preliminary: int
    missing: int
    empty: int
    invalid: int
    error: int
    stale: int
    review: int
    kept: int
    skipped: int
    unsafe: int


class BatchSummary(TypedDict):
    id: str
    state: str
    valid: bool
    counts: BatchCounts


class BatchIdentity(TypedDict):
    lemma: str
    reading: str | None
    pos: str | None
    sublemma: str | None
    unit: str
    origin: str


class BatchAnalysisResult(TypedDict):
    status: str
    reason: NotRequired[str | None]
    conflict: NotRequired[bool]
    inferred: NotRequired[bool]
    unknown_pos: NotRequired[bool]
    normalized: NotRequired[str]
    unit: NotRequired[str]
    candidates: NotRequired[list[BatchIdentity]]
    identity: NotRequired[BatchIdentity | None]
    preliminary: NotRequired[int | None]
    score: NotRequired[int | None]
    reference: NotRequired[str]
    request: NotRequired[str]
    reading: NotRequired[str | None]
    pos: NotRequired[str | None]


class ProjectionData(TypedDict):
    source_digest: str
    fields: list[str]
    tags: list[str]


class BatchRule(TypedDict):
    collection: str
    model: str
    name: str
    schema: str
    source: str
    targets: list[str]
    prefix: str | None
    deck: str | None
    reading: str | None
    pos: str | None


class BatchNoteResult(TypedDict):
    id: int
    rule: BatchRule
    current: ProjectionData
    result: BatchAnalysisResult
    outcome: str


class BatchPage(BatchSummary):
    revisions: dict[str, tuple[str, str]]
    generations: dict[str, str]
    overwrite: bool
    rows: list[BatchNoteResult]


class WriteConfirmationError(Exception):
    """Anki записал заметки, но подтверждение исхода в плане не завершилось."""

    def __init__(self, written: tuple[int, ...], cause: Exception):
        super().__init__(str(cause))
        self.written = written


@dataclass(frozen=True, slots=True)
class Projection:
    source_digest: str
    fields: tuple[str, ...]
    tags: tuple[str, ...]


def _prefix_key(value: str) -> str:
    return unicodedata.normalize("NFC", value).lower()


def deck_scopes(decks: list[dict[str, Any]]) -> dict[str, frozenset[str]]:
    """Вернуть для каждой колоды её саму и всех потомков в иерархии имён Anki."""
    names = {str(deck["id"]): deck.get("name") for deck in decks}
    scopes: dict[str, frozenset[str]] = {}
    for deck_id, name in names.items():
        if not isinstance(name, str):
            scopes[deck_id] = frozenset({deck_id})
            continue
        prefix = f"{name}::"
        scopes[deck_id] = frozenset(
            other_id
            for other_id, other_name in names.items()
            if other_id == deck_id
            or (isinstance(other_name, str) and other_name.startswith(prefix))
        )
    return scopes


def project(
    rule: FrequencyRule, source: str, fields: tuple[str, ...], tags: list[str], *hints: str
) -> Projection:
    relevant = []
    if rule.prefix:
        rule_prefix = _prefix_key(rule.prefix)
        for tag in tags:
            prefix, sep, value = tag.rpartition("::")
            if (
                sep
                and _prefix_key(prefix) == rule_prefix
                and re.fullmatch(r"\d{1,3}", value, re.ASCII)
                and int(value) <= 100
            ):
                relevant.append(tag)
    digest = sha256(source.encode())
    for hint in hints:
        digest.update(sha256(hint.encode()).digest())
    return Projection(digest.hexdigest(), fields, tuple(sorted(relevant)))


def decide(
    rule: FrequencyRule, row: Projection, score: int, overwrite: bool
) -> tuple[str, int, int]:
    expected = str(score)
    changes = replacements = 0
    for field in row.fields:
        if field != expected:
            changes += 1
            replacements += int(has_value(field))
    if rule.prefix:
        values = [int(t.rsplit("::", 1)[1]) for t in row.tags]
        if values != [score]:
            changes += 1
            replacements += int(bool(values))
    if replacements and not overwrite:
        return "protected", 0, 0
    return ("ready" if changes else "same"), changes, replacements


def _reading(
    text: str,
    value: str,
    matches: Callable[[str, str], bool] | None = None,
) -> str | None:
    from anki_toolkit.modules.pitch_accent.reading import parse_request

    if not value or len(value) > 512:
        return None
    try:
        pair = parse_request(value if "{" in value else f"{value}{{{text}}}")
    except ValueError:
        return None
    if pair.mode != "single":
        return None
    term = pair.inputs[0].normalized_term
    if term == term_key(text) or (matches is not None and matches(text, term)):
        return pair.inputs[0].display_reading
    return None


@dataclass(frozen=True, slots=True)
class _Source:
    text: str
    readings: tuple[str, ...] = ()
    invalid: bool = False
    auto: bool = False


def _source(text: str) -> _Source:
    """Разобрать исходное поле: обычный текст или целостный запрос тонального акцента."""
    from anki_toolkit.modules.pitch_accent.reading import parse_request

    if "{" not in text and "}" not in text:
        return _Source(text)
    try:
        request = parse_request(text)
    except ValueError:
        return _Source("", invalid=True)
    if request.mode in ("auto", "all"):
        return _Source(term_key(request.term), auto=request.mode == "auto")
    return _Source(
        request.inputs[0].normalized_term,
        tuple(item.display_reading for item in request.inputs),
    )


def _resolve_reading(parsed: _Source, extra: str | None) -> tuple[str | None, bool]:
    if extra is not None and parsed.readings:
        if reading_key(extra) in {reading_key(item) for item in parsed.readings}:
            return extra, False
        return None, True
    if len(parsed.readings) == 1:
        return parsed.readings[0], False
    return (extra if not parsed.readings else None), False


def _auto_hint(rule: FrequencyRule, clean: list[str], hints: list[str], text: str) -> bool:
    if not rule.reading or "data-atk-pitch" in hints[0] or len(clean[0]) > 512:
        return False
    hint = _source(clean[0])
    return hint.auto and hint.text == term_key(text)


def _scan_answer(
    rule: FrequencyRule,
    text: str,
    clean: list[str],
    hints: list[str],
    pos: str | None,
    analyze: Callable[..., BatchAnalysisResult],
    reading_matches: Callable[[str, str], bool] | None,
    infer: Callable[[str, str | None], str | None] | None,
) -> tuple[BatchAnalysisResult, str, str | None]:
    parsed = _source(text)
    if parsed.invalid:
        answer: BatchAnalysisResult = {
            "status": "invalid",
            "reason": "Некорректный синтаксис тонального акцента в исходном поле.",
        }
        return answer, text[:512], None
    if len(parsed.text) > 512:
        return {"status": "invalid"}, parsed.text[:512], None
    extra = (
        _reading(parsed.text, clean[0], reading_matches)
        if rule.reading and "data-atk-pitch" not in hints[0]
        else None
    )
    reading, conflict = _resolve_reading(parsed, extra)
    if conflict:
        answer = {
            "status": "ambiguous",
            "reason": "freqReadingConflict",
            "candidates": [],
            "conflict": True,
        }
        return answer, parsed.text, None
    if (
        infer
        and not reading
        and not parsed.readings
        and (parsed.auto or _auto_hint(rule, clean, hints, parsed.text))
        and (inferred := infer(parsed.text, pos))
    ):
        return {**analyze(parsed.text, inferred, pos), "inferred": True}, parsed.text, inferred
    return analyze(parsed.text, reading, pos), parsed.text, reading


def evaluate(
    analyzer: Any, text: str, reading: str | None = None, pos: str | None = None
) -> BatchAnalysisResult:
    from anki_toolkit.modules.frequency import Request

    if not text:
        return {"status": "empty"}
    try:
        request = Request(text, reading=reading, pos=pos)
    except DictionaryError as exc:
        return {"status": "invalid", "reason": str(exc)}
    try:
        result = analyzer.analyze(request)
    except DictionaryError as exc:
        if exc.kind != ErrorKind.INVALID_INPUT or exc.__cause__:
            raise
        return {"status": "error", "reason": str(exc)}
    score = result.preliminary if result.status == "preliminary" else result.score
    eligible = (result.status == "complete" and result.automatic) or result.status in {
        "personal",
        "preliminary",
    }
    return {
        "status": result.status,
        "reason": result.reason,
        "reference": result.reference,
        "normalized": result.normalized,
        "unit": result.unit,
        "candidates": cast(list[BatchIdentity], [asdict(i) for i in result.candidates]),
        "identity": cast(BatchIdentity | None, asdict(result.identity))
        if result.identity
        else None,
        "preliminary": result.preliminary,
        "score": score if eligible and type(score) is int and 0 <= score <= 100 else None,
    }


class Plan:
    def __init__(self, col: Any, config: FrequencyConfig, context: dict[str, Any]):
        self.col = col
        self.config = config
        self.id = uuid4().hex
        self.collection = context["collection"]
        self.rules = {r.key: r for r in config.rules if r.collection == self.collection and r.deck}
        if not self.rules:
            raise ValueError("Нет правил для текущей коллекции.")
        self.models = {m["model"]: m for m in context["types"]}
        self.decks = {str(deck["id"]): deck.get("name") for deck in context["decks"]}
        self.scopes = deck_scopes(context["decks"])
        self.validate(context)
        self.counts: Counter[str] = Counter()
        self.revisions: dict[str, Any] = {}
        self.generations: dict[str, str] = {}
        self.valid = False
        self.changes = None
        self.state = "scanning"
        self.db = sqlite3.connect("", check_same_thread=False)
        self.db.execute(
            "CREATE TABLE notes(id INTEGER PRIMARY KEY, model TEXT, "
            "data TEXT, analysis TEXT, outcome TEXT, changes INTEGER, review TEXT)"
        )
        self.db.execute("CREATE TABLE choices(id INTEGER PRIMARY KEY, items TEXT NOT NULL)")
        self.db.execute("CREATE INDEX outcomes ON notes(outcome,id)")

        self.db.execute("CREATE INDEX queue ON notes(id) WHERE review IS NOT NULL")
        self.db.execute("CREATE INDEX category ON notes(review,id) WHERE review IS NOT NULL")

    def close(self):
        self.valid = False
        self.db.close()

    def validate(self, context: dict[str, Any]):
        if context["collection"] != self.collection:
            raise ValueError(STALE)
        decks = {str(deck["id"]): deck.get("name") for deck in context["decks"]}
        if decks != self.decks:
            raise ValueError("Состав или иерархия колод изменились. Повторите сканирование.")
        for rule in self.rules.values():
            model = self.models.get(rule.model)
            if (
                not model
                or model not in context["types"]
                or model["schema"] != rule.schema
                or model["name"] != rule.name
                or not (rule.targets or rule.prefix)
                or not any(d["id"] == rule.deck for d in context["decks"])
                or not {rule.source, *rule.hints, *rule.targets} <= set(model["fields"])
            ):
                raise ValueError("Тип заметки или его поля изменились. Откройте настройки заново.")

    def summary(self) -> BatchSummary:
        return {
            "id": self.id,
            "state": self.state,
            "valid": self.valid,
            "counts": cast(BatchCounts, dict(self.counts)),
        }

    def page(self, after: int = 0, limit: int = 50) -> BatchPage:
        if type(after) is not int or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError(STALE)
        rows = self.db.execute(
            "SELECT id,model,data,analysis,outcome FROM notes WHERE id>? ORDER BY id LIMIT ?",
            (after, limit),
        )
        return BatchPage(
            **self.summary(),
            revisions=self.revisions,
            generations=self.generations,
            overwrite=self.config.overwrite,
            rows=cast(
                list[BatchNoteResult],
                [
                    {
                        "id": nid,
                        "rule": asdict(self.rules[model]),
                        "current": json.loads(data),
                        "result": json.loads(answer),
                        "outcome": status,
                    }
                    for nid, model, data, answer, status in rows
                ],
            ),
        )

    def risky_cards(self, rule: FrequencyRule, ids: list[int]) -> set[int]:
        # update_notes создаёт недостающие карточки; проверяем это по публичным данным модели.
        model = self.col.models.get(int(rule.model))
        if not ids:
            return set()
        if model["type"] not in (0, 1):
            return set(ids)
        fields = self.models[rule.model]["fields"]
        targets = {fields.index(name) for name in rule.targets}
        present = self._present_cards(ids)
        if model["type"] == 1:
            return self._cloze_risky(model, ids, fields, targets, present)
        return self._standard_risky(model, fields, targets, present)

    def _present_cards(self, ids: list[int]) -> dict[int, set[int]]:
        placeholders = ",".join("?" for _ in ids)
        present = {nid: set() for nid in ids}
        for nid, ordinal in self.col.db.all(
            f"SELECT nid,ord FROM cards WHERE nid IN ({placeholders})",
            *ids,
        ):
            present[nid].add(ordinal)
        return present

    @staticmethod
    def _template_requirements(
        model: dict[str, Any], fields: list[str]
    ) -> list[tuple[int, _Template | None]]:
        names = {name: index for index, name in enumerate(fields)}
        result = []
        for index, template in enumerate(model.get("tmpls", [])):
            ordinal = int(template.get("ord", index))
            qfmt = template.get("qfmt")
            parsed = _parse_template(qfmt, names) if isinstance(qfmt, str) else None
            result.append((ordinal, parsed))
        return result

    @staticmethod
    def _missing_requirements(
        requirements: list[tuple[int, _Template | None]],
        present: dict[int, set[int]],
    ) -> dict[int, list[_Template | None]]:
        return {
            nid: [req for ordinal, req in requirements if ordinal not in ords]
            for nid, ords in present.items()
        }

    @staticmethod
    def _uncertain(
        missing: dict[int, list[_Template | None]],
        present: dict[int, set[int]],
    ) -> set[int]:
        return {
            nid
            for nid, items in missing.items()
            if not present[nid] or any(req is None for req in items)
        }

    @staticmethod
    def _certain(
        missing: dict[int, list[_Template | None]],
        risky: set[int],
    ) -> set[int]:
        return {
            nid
            for nid, items in missing.items()
            if nid not in risky and items and all(req is not None for req in items)
        }

    @staticmethod
    def _required_indexes(
        candidates: set[int],
        missing: dict[int, list[_Template | None]],
        targets: set[int],
    ) -> list[int]:
        return sorted(
            {
                index
                for nid in candidates
                for template in missing[nid]
                if template is not None
                for index in template.indexes
                if index not in targets
            }
        )

    @staticmethod
    def _renders(template: _Template, row: dict[int, str], targets: set[int]) -> bool:
        nonempty = {
            index
            for index in template.indexes
            if index in targets or _CARD_EMPTY.fullmatch(row.get(index, "")) is None
        }
        return not _template_empty(template.nodes, nonempty)

    def _standard_risky(
        self,
        model: dict[str, Any],
        fields: list[str],
        targets: set[int],
        present: dict[int, set[int]],
    ) -> set[int]:
        requirements = self._template_requirements(model, fields)
        missing = self._missing_requirements(requirements, present)
        risky = self._uncertain(missing, present)
        candidates = self._certain(missing, risky)
        if not candidates:
            return risky
        needed = self._required_indexes(candidates, missing, targets)
        values = self._field_values(candidates, needed)
        for nid in candidates:
            row = values.get(nid)
            if row is not None and any(
                template is not None and self._renders(template, row, targets)
                for template in missing[nid]
            ):
                risky.add(nid)
        return risky

    def _cloze_risky(
        self,
        model: dict[str, Any],
        ids: list[int],
        fields: list[str],
        targets: set[int],
        present: dict[int, set[int]],
    ) -> set[int]:
        if targets & _cloze_fields(model, fields):
            return set(ids)
        indexes = [index for index in range(len(fields)) if index not in targets]
        values = self._field_values(ids, indexes)
        risky = set()
        for nid, row in values.items():
            ords = present[nid]
            if not ords:
                risky.add(nid)
                continue
            expected = {
                int(number) - 1
                for index in indexes
                for raw in _CLOZE.findall(row.get(index, ""))
                for number in raw.split(",")
                if number.isdigit() and int(number) > 0
            }
            if expected - ords:
                risky.add(nid)
        return risky

    def _field_values(
        self, ids: set[int] | list[int], indexes: list[int]
    ) -> dict[int, dict[int, str]]:
        placeholders = ",".join("?" for _ in ids)
        columns = "".join(",field_at_index(flds,?)" for _ in indexes)
        rows = self.col.db.all(
            f"SELECT id{columns} FROM notes WHERE id IN ({placeholders})",
            *indexes,
            *ids,
        )
        return {row[0]: dict(zip(indexes, row[1:], strict=True)) for row in rows}

    def _scope_sql(self, model: str) -> tuple[str, list[int], str]:
        """SQL числа применимых правил и правила-владельца для заметки модели."""
        rules = sorted(
            (r for r in self.rules.values() if r.model == model and r.deck),
            key=lambda r: int(r.deck or 0),
        )
        conditions: list[tuple[int, str, list[int]]] = []
        for rule in rules:
            scope = self.scopes.get(rule.deck or "", frozenset({rule.deck or ""}))
            marks = ",".join("?" for _ in scope)
            condition = (
                "EXISTS (SELECT 1 FROM cards c WHERE c.nid=notes.id "
                f"AND coalesce(nullif(c.odid,0),c.did) IN ({marks}))"
            )
            conditions.append(
                (int(rule.deck or 0), condition, [int(deck) for deck in sorted(scope)])
            )
        params = [param for _, _, values in conditions for param in values]
        count = (
            "("
            + " + ".join(
                f"(CASE WHEN {condition} THEN 1 ELSE 0 END)" for _, condition, _ in conditions
            )
            + ")"
        )
        owner = (
            "CASE "
            + " ".join(f"WHEN {condition} THEN {deck}" for deck, condition, _ in conditions)
            + " ELSE NULL END"
        )
        return count, params, owner

    def read(self, rule: FrequencyRule, after: int, upper: int):
        fields = self.models[rule.model]["fields"]
        indices = [fields.index(f) for f in (rule.source, *rule.targets, *rule.hints)]
        columns = ",".join("field_at_index(flds,?)" for _ in indices)
        tags = "tags" if rule.prefix else "''"
        count, params, owner = self._scope_sql(rule.model)
        rows = self.col.db.all(
            f"SELECT id,{tags},{columns},{count} FROM notes "
            f"WHERE mid=? AND id>? AND id<=? AND {owner}=? "
            "ORDER BY id LIMIT ?",
            *indices,
            *params,
            int(rule.model),
            after,
            upper,
            *params,
            int(rule.deck or 0),
            SIZE,
        )
        return rows, self.risky_cards(rule, [r[0] for r in rows]) if rows else set()

    def _scan_bounds(self, run: Callable[..., Any]):
        def bounds():
            result = {}
            for key, rule in self.rules.items():
                _, params, owner = self._scope_sql(rule.model)
                result[key] = self.col.db.first(
                    f"SELECT count(*),max(id) FROM notes WHERE mid=? AND {owner}=?",
                    int(rule.model),
                    *params,
                    int(rule.deck or 0),
                )
            return result

        return run(bounds)

    def _scan_rows(
        self,
        rule: FrequencyRule,
        rows: list[Any],
        risky: set[int],
        analyze: Callable[..., BatchAnalysisResult],
        strip: Callable[[str], str],
        op: Operation,
        reading_matches: Callable[[str, str], bool] | None = None,
        infer: Callable[[str, str | None], str | None] | None = None,
    ) -> None:
        for nid, tags, source, *fields, matches in rows:
            op.check()
            hints = fields[len(rule.targets) :]
            row = project(rule, source, tuple(fields[: len(rule.targets)]), tags.split(), *hints)
            if matches != 1:
                self.record(nid, rule, row, {"status": "overlap"})
                continue
            text = strip_japanese_field(strip(_strip_ruby_annotations(source))).strip()
            clean = [strip_japanese_field(strip(_strip_ruby_annotations(v))).strip() for v in hints]
            pos = known_pos(clean[-1]) if rule.pos and len(clean[-1]) <= 512 else None
            answer, request_text, reading = _scan_answer(
                rule, text, clean, hints, pos, analyze, reading_matches, infer
            )
            if rule.pos and clean[-1] and not pos:
                answer = {**answer, "unknown_pos": True}
            self.record(
                nid,
                rule,
                row,
                {**answer, "request": request_text, "reading": reading, "pos": pos},
                nid in risky,
            )

    def scan(self, analyzer: Any, op: Operation, run: Callable[..., Any]):
        from anki_toolkit.modules.pitch_accent.resolution import unique_reading

        self.revisions = analyzer.revisions.copy()
        self.generations = analyzer.view.generations()
        analyze = lru_cache(maxsize=4096)(
            lambda text, reading, pos: evaluate(analyzer, text, reading, pos)
        )

        @lru_cache(maxsize=4096)
        def infer(term: str, pos: str | None) -> str | None:
            lookup = analyzer.view.lookup_readings(term)
            if reading := unique_reading(lookup):
                return reading
            answer = analyze(term, None, pos)
            if answer["status"] != "ambiguous":
                return None
            # Часть речи может исключить чтения, допустимые в других значениях слова.
            return unique_reading(
                lookup, {item["reading"] for item in answer.get("candidates", [])}
            )

        reading_matches = getattr(analyzer, "reading_matches", None)
        strip = import_module("anki.utils").strip_html
        bounds = self._scan_bounds(run)
        total = sum(v[0] for v in bounds.values())
        for model, rule in self.rules.items():
            after = -1
            upper = bounds[model][1]
            while upper is not None and after < upper:
                op.report(Progress("scan", self.counts["total"], total, "notes"))
                rows, risky = run(self.read, rule, after, upper)
                if not rows:
                    break
                self._scan_rows(rule, rows, risky, analyze, strip, op, reading_matches, infer)
                after = rows[-1][0]
        op.check()
        self.db.commit()
        self.valid = bool(self.counts["ready"])
        self.state = "scanned"
        return self.summary()

    def record(
        self,
        nid: int,
        rule: FrequencyRule,
        row: Projection,
        answer: dict[str, Any],
        risky: bool = False,
    ):
        if self.db.execute("SELECT 1 FROM notes WHERE id=?", (nid,)).fetchone():
            raise ValueError(STALE)
        status = answer["status"]
        changes = replacements = 0
        if answer.get("score") is not None:
            self.counts[status] += 1
            status, changes, replacements = decide(
                rule, row, answer["score"], self.config.overwrite
            )
            if status == "ready" and risky:
                status, changes, replacements = "protected", 0, 0
                answer = {**answer, "reason": "Назначение может создать карточку."}
        elif status not in {"empty", "invalid", "error", "overlap", "ambiguous"}:
            self.counts[status] += 1
            status = "missing"
        review = status if status in {"ambiguous", "missing", "protected"} else None
        if review and risky:
            status = "protected"
            self.counts["unsafe"] += 1
            review = None
            answer = {**answer, "reason": "Назначение может создать карточку."}
        if review:
            self.counts["review"] += 1
        self.db.execute(
            "INSERT INTO notes VALUES(?,?,?,?,?,?,?)",
            (
                nid,
                rule.key,
                json.dumps(asdict(row), ensure_ascii=False),
                json.dumps(answer, ensure_ascii=False),
                status,
                changes,
                review,
            ),
        )
        self.counts.update([status, "total"])
        self.counts["assignments"] += changes
        self.counts["replacements"] += replacements

    def writable_ids(self, rows: list[Any]) -> set[int]:
        existing: set[int] = set()
        groups: dict[str, list[int]] = {}
        for nid, model, *_ in rows:
            groups.setdefault(model, []).append(nid)
        for model, ids in groups.items():
            rule = self.rules[model]
            count, params, owner = self._scope_sql(rule.model)
            marks = ",".join("?" for _ in ids)
            existing.update(
                self.col.db.list(
                    f"SELECT id FROM notes WHERE id IN ({marks}) AND mid=? "
                    f"AND {count}=1 AND {owner}=?",
                    *ids,
                    int(rule.model),
                    *params,
                    *params,
                    int(rule.deck or 0),
                )
            )
            existing.difference_update(self.risky_cards(rule, ids))
        return existing

    def prepare(self, rows: list, op: Operation):
        notes = []
        existing = self.writable_ids(rows)
        for nid, model, data, answer, _ in rows:
            op.check()
            rule = self.rules[model]
            note = self.col.get_note(nid) if nid in existing else None
            if note is None or str(note.mid) != rule.model or self.current(note, rule) != data:
                self.db.execute("UPDATE notes SET outcome='stale' WHERE id=?", (nid,))
                self.counts["stale"] += 1
                self.counts["ready"] -= 1
                continue
            self.assign(note, rule, data, json.loads(answer)["score"])
            notes.append(note)
        return notes

    @staticmethod
    def assign(note: Any, rule: FrequencyRule, data: str, value: int):
        score = str(value)
        for name in rule.targets:
            note[name] = score
        if rule.prefix:
            old = json.loads(data)["tags"]
            if len(old) != 1 or int(old[0].rsplit("::", 1)[1]) != int(score):
                note.tags = [t for t in note.tags if t not in old]
                note.tags.append(f"{rule.prefix}::{score}")

    @staticmethod
    def current(note: Any, rule: FrequencyRule) -> str:
        row = project(
            rule,
            note[rule.source],
            tuple(note[t] for t in rule.targets),
            note.tags,
            *(note[field] for field in rule.hints),
        )
        return json.dumps(asdict(row), ensure_ascii=False)

    def fill(self, op: Operation, check: Callable[[], None], label: str):
        if self.state != "scanned" or not self.counts["ready"]:
            raise ValueError(STALE)
        self.valid = False
        target = None
        total = self.counts["ready"]
        self.state = "filled"
        try:
            while rows := self.db.execute(
                "SELECT id,model,data,analysis,changes FROM notes "
                "WHERE outcome='ready' ORDER BY id LIMIT ?",
                (SIZE,),
            ).fetchall():
                op.report(Progress("fill", total - self.counts["ready"], total, "notes"))
                check()
                notes = self.prepare(rows, op)
                if not notes:
                    continue
                op.check()
                target = self.write(notes, label, target, {r[0]: r[-1] for r in rows})
        except Exception as exc:
            self._interrupted(exc)
        return self.summary()

    def transition(self, nid: int, outcome: str, old: str):
        self.db.execute("UPDATE notes SET outcome=?,review=NULL WHERE id=?", (outcome, nid))
        self._count_transition(outcome, old)

    def _count_transition(self, outcome: str, old: str):
        self.counts[old] -= 1
        self.counts[outcome] += 1
        if old != "ready":
            self.counts["review"] -= 1

    def _apply_notes(self, notes: list[Any], target: int, first: bool) -> None:
        try:
            self.changes = self.col.update_notes(notes)
        except Exception:
            if first and self.col.undo_status().last_step == target:
                self.changes = self.col.undo()
            raise

    def _transition_written(
        self,
        notes: list[Any],
        amounts: dict[int, int],
        previous: dict[int, str] | None,
    ) -> tuple[set[int], Exception | None]:
        confirmed: set[int] = set()
        failure: Exception | None = None
        for note in notes:
            old = previous[note.id] if previous else "ready"
            try:
                self.transition(note.id, "written", old)
            except Exception as exc:
                failure = failure or exc
                continue
            confirmed.add(note.id)
            self.counts["writtenAssignments"] += amounts[note.id]
        return confirmed, failure

    def _count_unconfirmed(
        self,
        notes: list[Any],
        confirmed: set[int],
        amounts: dict[int, int],
        previous: dict[int, str] | None,
    ) -> None:
        pending = [note.id for note in notes if note.id not in confirmed]
        if not pending:
            return
        placeholders = ",".join("?" for _ in pending)
        try:
            self.db.execute(
                f"UPDATE notes SET outcome='written',review=NULL WHERE id IN ({placeholders})",
                pending,
            )
        except Exception:
            _LOG.exception(
                "Не удалось сохранить в плане подтверждение записи %d заметок.", len(pending)
            )
        for note in notes:
            if note.id not in confirmed:
                self._count_transition("written", previous[note.id] if previous else "ready")
                self.counts["writtenAssignments"] += amounts[note.id]

    def _confirm_write(
        self,
        notes: list[Any],
        target: int,
        amounts: dict[int, int],
        previous: dict[int, str] | None,
    ) -> None:
        confirmed, failure = self._transition_written(notes, amounts, previous)
        try:
            self.changes = self.col.merge_undo_entries(target)
        except Exception as exc:
            failure = failure or exc
        if failure is not None:
            self._count_unconfirmed(notes, confirmed, amounts, previous)
            raise failure

    def write(
        self,
        notes: list[Any],
        label: str,
        target: int | None,
        amounts: dict[int, int],
        previous: dict[int, str] | None = None,
    ) -> int:
        first = target is None
        if target is None:
            target = self.col.add_custom_undo_entry(label)
        elif self.col.undo_status().last_step != target:
            raise ValueError(STALE)
        target = cast(int, target)
        self._apply_notes(notes, target, first)
        written = tuple(note.id for note in notes)
        try:
            self._confirm_write(notes, target, amounts, previous)
        except Exception as exc:
            raise WriteConfirmationError(written, exc) from exc
        return target

    def _interrupted(self, error: Exception) -> None:
        self.state = (
            "cancelled"
            if isinstance(error, DictionaryError) and error.kind == ErrorKind.CANCELLED
            else "failed"
        )
        if not self.counts["written"]:
            raise error
        if self.state == "failed":
            _LOG.exception(
                "Заполнение частотности прервано после записи %d заметок; осталось %d.",
                self.counts["written"],
                self.counts["ready"],
            )
