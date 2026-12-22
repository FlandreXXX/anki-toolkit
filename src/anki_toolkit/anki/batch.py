"""План одного окна. Коллекцию читает и изменяет только очередь Anki."""

import json
import logging
import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import lru_cache
from hashlib import sha256
from importlib import import_module
from typing import Any, NotRequired, TypedDict, cast
from uuid import uuid4

from anki_toolkit.core.config import FrequencyConfig, FrequencyRule
from anki_toolkit.core.text import strip_japanese_field
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.dictionaries.model import Progress

SIZE = 128
STALE = "Данные изменились. Выполните сканирование заново."
_EMPTY = re.compile(r"(?:\s|&nbsp;|<br\s*/?>|</?(?:div|p)>)*", re.I)
_CLOZE = re.compile(r"\{\{c([0-9,]+)::")
_LOG = logging.getLogger(__name__)


def _condition_names(template: str) -> list[str]:
    names = []
    for marker in ("{{#", "{{^"):
        start = 0
        while (position := template.find(marker, start)) != -1:
            end = template.find("}}", position + len(marker))
            if end == -1:
                break
            raw = template[position + len(marker) : end]
            names.append(raw.split(":", 1)[0].strip())
            start = end + 2
    return names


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
    preliminary: int
    missing: int
    empty: int
    invalid: int
    error: int
    stale: int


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
    normalized: NotRequired[str]
    unit: NotRequired[str]
    candidates: NotRequired[list[BatchIdentity]]
    identity: NotRequired[BatchIdentity | None]
    preliminary: NotRequired[int | None]
    score: NotRequired[int | None]
    request: NotRequired[str]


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


@dataclass(frozen=True, slots=True)
class Projection:
    source_digest: str
    fields: tuple[str, ...]
    tags: tuple[str, ...]


def project(
    rule: FrequencyRule, source: str, fields: tuple[str, ...], tags: list[str]
) -> Projection:
    relevant = []
    if rule.prefix:
        for tag in tags:
            prefix, sep, value = tag.rpartition("::")
            if (
                sep
                and prefix.lower() == rule.prefix.lower()
                and re.fullmatch(r"\d{1,3}", value, re.ASCII)
                and int(value) <= 100
            ):
                relevant.append(tag)
    return Projection(sha256(source.encode()).hexdigest(), fields, tuple(sorted(relevant)))


def decide(
    rule: FrequencyRule, row: Projection, score: int, overwrite: bool
) -> tuple[str, int, int]:
    expected = str(score)
    changes = replacements = 0
    for field in row.fields:
        if field != expected:
            changes += 1
            replacements += int(not _EMPTY.fullmatch(field))
    if rule.prefix:
        values = [int(t.rsplit("::", 1)[1]) for t in row.tags]
        if values != [score]:
            changes += 1
            replacements += int(bool(values))
    if replacements and not overwrite:
        return "protected", 0, 0
    return ("ready" if changes else "same"), changes, replacements


def evaluate(analyzer: Any, text: str) -> BatchAnalysisResult:
    from anki_toolkit.modules.frequency import Request

    if not text:
        return {"status": "empty"}
    try:
        request = Request(text)
    except DictionaryError as exc:
        return {"status": "invalid", "reason": str(exc)}
    try:
        result = analyzer.analyze(request)
    except DictionaryError as exc:
        if exc.kind != ErrorKind.INVALID_INPUT or exc.__cause__:
            raise
        return {"status": "error", "reason": str(exc)}
    score = result.score
    eligible = (result.status == "complete" and result.automatic) or result.status == "personal"
    return {
        "status": result.status,
        "reason": result.reason,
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
        self.rules = {r.model: r for r in config.rules if r.collection == self.collection}
        if not self.rules:
            raise ValueError("Нет правил для текущей коллекции.")
        self.models = {m["model"]: m for m in context["types"]}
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
            "data TEXT, analysis TEXT, outcome TEXT, changes INTEGER)"
        )
        self.db.execute("CREATE INDEX outcomes ON notes(outcome,id)")

    def close(self):
        self.valid = False
        self.db.close()

    def validate(self, context: dict[str, Any]):
        if context["collection"] != self.collection:
            raise ValueError(STALE)
        for rule in self.rules.values():
            model = self.models.get(rule.model)
            if (
                not model
                or model not in context["types"]
                or model["schema"] != rule.schema
                or model["name"] != rule.name
                or not (rule.targets or rule.prefix)
                or not {rule.source, *rule.targets} <= set(model["fields"])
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
    ) -> list[tuple[int, tuple[str, set[int]] | None]]:
        names = {name.casefold() for name in fields}
        requirements = {int(item[0]): item for item in model.get("req", [])}
        result = []
        for index, template in enumerate(model.get("tmpls", [])):
            ordinal = int(template.get("ord", index))
            conditions = _condition_names(template.get("qfmt", ""))
            special = any(raw.casefold() not in names for raw in conditions)
            requirement = requirements.get(ordinal)
            if (
                special
                or requirement is None
                or requirement[1] not in ("any", "all")
                or not requirement[2]
            ):
                result.append((ordinal, None))
                continue
            result.append((ordinal, (requirement[1], {int(index) for index in requirement[2]})))
        return result

    @staticmethod
    def _missing_requirements(
        requirements: list[tuple[int, tuple[str, set[int]] | None]],
        present: dict[int, set[int]],
    ) -> dict[int, list[tuple[str, set[int]] | None]]:
        return {
            nid: [req for ordinal, req in requirements if ordinal not in ords]
            for nid, ords in present.items()
        }

    @staticmethod
    def _uncertain(
        missing: dict[int, list[tuple[str, set[int]] | None]],
        present: dict[int, set[int]],
    ) -> set[int]:
        return {
            nid
            for nid, items in missing.items()
            if not present[nid] or any(req is None for req in items)
        }

    @staticmethod
    def _certain(
        missing: dict[int, list[tuple[str, set[int]] | None]],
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
        missing: dict[int, list[tuple[str, set[int]] | None]],
        targets: set[int],
        fields: list[str],
    ) -> list[int]:
        needed: set[int] = set()
        for nid in candidates:
            for item in missing[nid]:
                if item is None:
                    continue
                _, required = item
                needed.update(
                    index for index in required if index not in targets and index < len(fields)
                )
        return sorted(needed)

    @staticmethod
    def _renders(item: tuple[str, set[int]], row: dict[int, str], targets: set[int]) -> bool:
        kind, required = item
        checks = [
            not _EMPTY.fullmatch("0" if index in targets else row.get(index, ""))
            for index in required
        ]
        return all(checks) if kind == "all" else any(checks)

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
        needed = self._required_indexes(candidates, missing, targets, fields)
        values = self._field_values(candidates, needed)
        for nid in candidates:
            row = values.get(nid)
            if row is not None and any(
                item is not None and self._renders(item, row, targets) for item in missing[nid]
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

    def read(self, rule: FrequencyRule, after: int, upper: int):
        fields = self.models[rule.model]["fields"]
        columns = ",".join("field_at_index(flds,?)" for _ in range(1 + len(rule.targets)))
        indices = [fields.index(f) for f in (rule.source, *rule.targets)]
        tags = "tags" if rule.prefix else "''"
        rows = self.col.db.all(
            f"SELECT id,{tags},{columns} FROM notes "
            "WHERE mid=? AND id>? AND id<=? ORDER BY id LIMIT ?",
            *indices,
            int(rule.model),
            after,
            upper,
            SIZE,
        )
        return rows, self.risky_cards(rule, [r[0] for r in rows]) if rows else set()

    def scan(self, analyzer: Any, op: Operation, run: Callable[..., Any]):
        self.revisions = analyzer.revisions.copy()
        self.generations = analyzer.view.generations()
        analyze = lru_cache(maxsize=1024)(lambda text: evaluate(analyzer, text))
        strip = import_module("anki.utils").strip_html
        bounds = run(
            lambda: {
                m: self.col.db.first("SELECT count(*),max(id) FROM notes WHERE mid=?", int(m))
                for m in self.rules
            }
        )
        total = sum(v[0] for v in bounds.values())
        for model, rule in self.rules.items():
            after = -1
            upper = bounds[model][1]
            while upper is not None and after < upper:
                op.report(Progress("scan", self.counts["total"], total, "notes"))
                rows, risky = run(self.read, rule, after, upper)
                if not rows:
                    break
                for nid, tags, source, *fields in rows:
                    op.check()
                    after = nid
                    row = project(rule, source, tuple(fields), tags.split())
                    text = strip_japanese_field(strip(source)).strip()
                    answer = analyze(text) if len(text) <= 512 else {"status": "invalid"}
                    self.record(nid, rule, row, {**answer, "request": text[:512]}, nid in risky)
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
        status = answer["status"]
        changes = replacements = 0
        if answer.get("score") is not None:
            status, changes, replacements = decide(
                rule, row, answer["score"], self.config.overwrite
            )
            if status == "ready" and risky:
                status, changes, replacements = "protected", 0, 0
                answer = {**answer, "reason": "Назначение может создать карточку."}
        elif status not in {"empty", "invalid", "error", "preliminary", "ambiguous"}:
            status = "missing"
        self.db.execute(
            "INSERT INTO notes VALUES(?,?,?,?,?,?)",
            (
                nid,
                rule.model,
                json.dumps(asdict(row), ensure_ascii=False),
                json.dumps(answer, ensure_ascii=False),
                status,
                changes,
            ),
        )
        self.counts.update([status, "total"])
        self.counts["assignments"] += changes
        self.counts["replacements"] += replacements

    def writable_ids(self, rows: list[Any]) -> set[int]:
        existing = set(
            self.col.db.list(
                "SELECT id FROM notes WHERE id IN (" + ",".join("?" for _ in rows) + ")",
                *(r[0] for r in rows),
            )
        )
        groups: dict[str, list[int]] = {}
        for nid, model, *_ in rows:
            groups.setdefault(model, []).append(nid)
        for model, ids in groups.items():
            existing.difference_update(self.risky_cards(self.rules[model], ids))
        return existing

    def prepare(self, rows: list, op: Operation):
        notes = []
        existing = self.writable_ids(rows)
        for nid, model, data, answer, _ in rows:
            op.check()
            rule = self.rules[model]
            note = self.col.get_note(nid) if nid in existing else None
            if note is None or str(note.mid) != model or self.current(note, rule) != data:
                self.db.execute("UPDATE notes SET outcome='stale' WHERE id=?", (nid,))
                self.counts["stale"] += 1
                self.counts["ready"] -= 1
                continue
            score = str(json.loads(answer)["score"])
            for name in rule.targets:
                note[name] = score
            if rule.prefix:
                old = json.loads(data)["tags"]
                if len(old) != 1 or int(old[0].rsplit("::", 1)[1]) != int(score):
                    note.tags = [t for t in note.tags if t not in old]
                    note.tags.append(f"{rule.prefix}::{score}")
            notes.append(note)
        return notes

    @staticmethod
    def current(note: Any, rule: FrequencyRule) -> str:
        row = project(rule, note[rule.source], tuple(note[t] for t in rule.targets), note.tags)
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
                if target is None:
                    target = self.col.add_custom_undo_entry(label)
                elif self.col.undo_status().last_step != target:
                    raise ValueError(STALE)
                self.changes = self.col.update_notes(notes)
                self.counts["written"] += len(notes)
                self.counts["ready"] -= len(notes)
                amounts = {r[0]: r[-1] for r in rows}
                self.counts["writtenAssignments"] += sum(amounts[n.id] for n in notes)
                try:
                    self.db.executemany(
                        "UPDATE notes SET outcome='written' WHERE id=?", [(n.id,) for n in notes]
                    )
                finally:
                    self.changes = self.col.merge_undo_entries(target)
        except Exception as exc:
            self._interrupted(exc, target)
        return self.summary()

    def _interrupted(self, error: Exception, target: int | None) -> None:
        self.state = (
            "cancelled"
            if isinstance(error, DictionaryError) and error.kind == ErrorKind.CANCELLED
            else "failed"
        )
        if not self.counts["written"]:
            if target is not None and self.col.undo_status().last_step == target:
                try:
                    self.changes = self.col.undo()
                except Exception:
                    _LOG.exception("Не удалось откатить пустую запись отмены.")
            raise error
        if self.state == "failed":
            _LOG.exception(
                "Заполнение частотности прервано после записи %d заметок; осталось %d.",
                self.counts["written"],
                self.counts["ready"],
            )
