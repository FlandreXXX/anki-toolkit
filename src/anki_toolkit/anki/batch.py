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
from typing import Any
from uuid import uuid4

from anki_toolkit.core.config import FrequencyConfig, FrequencyRule
from anki_toolkit.core.text import strip_japanese_field
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.dictionaries.model import Progress

SIZE = 128
STALE = "Данные изменились. Выполните сканирование заново."
_EMPTY = re.compile(r"(?:\s|&nbsp;|<br\s*/?>|</?(?:div|p)>)*", re.I)
_LOG = logging.getLogger(__name__)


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


def evaluate(analyzer: Any, text: str) -> dict[str, Any]:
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
        "candidates": [asdict(i) for i in result.candidates],
        "identity": asdict(result.identity) if result.identity else None,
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

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "state": self.state,
            "valid": self.valid,
            "counts": dict(self.counts),
        }

    def page(self, after: int = 0, limit: int = 50) -> dict[str, Any]:
        if type(after) is not int or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError(STALE)
        rows = self.db.execute(
            "SELECT id,model,data,analysis,outcome FROM notes WHERE id>? ORDER BY id LIMIT ?",
            (after, limit),
        )
        return dict(
            **self.summary(),
            revisions=self.revisions,
            generations=self.generations,
            overwrite=self.config.overwrite,
            rows=[
                {
                    "id": nid,
                    "rule": asdict(self.rules[model]),
                    "current": json.loads(data),
                    "result": json.loads(answer),
                    "outcome": status,
                }
                for nid, model, data, answer, status in rows
            ],
        )

    def risky_cards(self, rule: FrequencyRule, ids: list[int]) -> set[int]:
        # update_notes создаёт недостающие карточки, если после записи шаблон рендерится непустым.
        model = self.col.models.get(int(rule.model))
        if model["type"] != 0 or not ids:
            return set()
        placeholders = ",".join("?" for _ in ids)
        present = {nid: set() for nid in ids}
        for nid, ordinal in self.col.db.all(
            f"SELECT nid,ord FROM cards WHERE nid IN ({placeholders})",
            *ids,
        ):
            present[nid].add(ordinal)
        templates = [
            (int(template.get("ord", index)), template)
            for index, template in enumerate(model.get("tmpls", []))
        ]
        if not templates:
            templates = [(int(entry[0]), {}) for entry in model.get("req", [])]
        missing = {
            nid: [item for item in templates if item[0] not in ords]
            for nid, ords in present.items()
        }
        if not any(missing.values()):
            return set()
        fields = self.models[rule.model]["fields"]
        targets = {fields.index(name) for name in rule.targets}
        rows = self.col.db.all(
            f"SELECT id,flds,tags FROM notes WHERE id IN ({placeholders})",
            *ids,
        )
        render = self._card_renderer(model)
        risky = set()
        for nid, raw, tags in rows:
            values = raw.split("\x1f")
            for index in targets:
                if index < len(values):
                    values[index] = "0"
            tagged = bool(tags.strip()) or rule.prefix is not None
            if not present[nid] or any(
                self._missing_card_appears(model, nid, ordinal, template, values, tagged, render)
                for ordinal, template in missing[nid]
            ):
                risky.add(nid)
        return risky

    def _card_renderer(self, model: dict[str, Any]):
        try:
            notes_pb2 = import_module("anki.notes_pb2")
            anki_collection = import_module("anki.collection")
            anki_utils = import_module("anki.utils")
        except ImportError:
            return None
        if not isinstance(self.col, anki_collection.Collection):
            return None
        backend = self.col._backend

        def renders(
            nid: int, ordinal: int, template: dict[str, Any], fields: list[str], tagged: bool
        ):
            note = notes_pb2.Note(
                id=nid,
                notetype_id=int(model["id"]),
                tags=["0"] if tagged else [],
                fields=fields,
            )
            result = backend.render_uncommitted_card_legacy(
                note=note,
                card_ord=ordinal,
                template=anki_utils.to_json_bytes(template),
                fill_empty=False,
                partial_render=True,
            )
            return not result.is_empty

        return renders

    def _missing_card_appears(
        self,
        model: dict[str, Any],
        nid: int,
        ordinal: int,
        template: dict[str, Any],
        fields: list[str],
        tagged: bool,
        render: Any,
    ) -> bool:
        if render is not None:
            return render(nid, ordinal, template, fields, tagged)
        requirement = next(
            (item for item in model.get("req", []) if int(item[0]) == ordinal),
            None,
        )
        if requirement is None:
            return True
        _, kind, required = requirement
        if kind == "all":
            return all(not _EMPTY.fullmatch(fields[index]) for index in required)
        if kind == "any":
            return any(not _EMPTY.fullmatch(fields[index]) for index in required)
        return True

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
