"""Очередь решений одного плана частотности."""

import json
from collections.abc import Callable
from dataclasses import asdict
from hashlib import sha256
from importlib import import_module
from itertools import batched
from typing import Any

from anki_toolkit.core.text import reading_key
from anki_toolkit.dictionaries import DictionaryError, ErrorKind, Operation
from anki_toolkit.dictionaries.lexical import facts
from anki_toolkit.dictionaries.model import Progress

from .batch import SIZE, STALE, Plan, Projection, decide

CATEGORIES = ("ambiguous", "preliminary", "missing", "protected")
_POS = {
    "名詞": ("noun", "n"),
    "動詞": ("verb", "v"),
    "形容詞": ("adjective", "adj"),
    "副詞": ("adverb", "adv"),
    "助詞": ("particle", "prt"),
    "接続詞": ("conjunction", "conj"),
    "代名詞": ("pronoun", "pn"),
    "感動詞": ("interjection", "int"),
    "形状詞": ("adjectival", "adj-na"),
}


def compatible(pos: str | None, tags: list[str]) -> bool:
    if not pos or not tags:
        return True
    if pos.startswith("名詞-固有名詞"):
        return any(t == "n-pr" or "proper noun" in t.lower() for t in tags)
    word, code = _POS.get(pos.split("-")[0], ("", ""))
    return bool(word) and any(
        t == code or t.startswith(code + "-") or word in t.lower().split() for t in tags
    )


def meanings(view: Any, identity: dict[str, Any]) -> list[str]:
    if not identity.get("reading"):
        return []
    key = identity["lemma"]
    values: dict[str, None] = {}
    for entry in view.lexical(key):
        for fact in facts(key, entry, "", ""):
            if reading_key(fact.reading) != reading_key(identity["reading"]):
                continue
            for _, sense in fact.senses:
                if compatible(identity.get("pos"), sense["pos"]):
                    for gloss in sense["glosses"]:
                        values[gloss["text"][:256]] = None
                        if len(values) >= 16:
                            return list(values)
    return list(values)


def options(analyzer: Any, answer: dict, nid: int, session: str) -> list[dict]:
    from anki_toolkit.modules.frequency import Request

    items = []
    if answer["status"] == "ambiguous":
        result = analyzer.analyze(Request(answer["request"]))
        if (
            result.status != "ambiguous"
            or [asdict(i) for i in result.candidates] != answer["candidates"]
        ):
            raise ValueError(STALE)
        for candidate in dict.fromkeys(result.candidates):
            chosen = analyzer.candidate(result, candidate)
            score = chosen.score if chosen.identity == candidate else None
            preliminary = chosen.preliminary if chosen.identity == candidate else None
            items.append((asdict(candidate), score, preliminary, chosen.status))
    else:
        items.append(
            (
                answer.get("identity"),
                answer.get("score"),
                answer.get("preliminary"),
                answer["status"],
            )
        )
    result_items = []
    for identity, score, preliminary, status in items:
        token = json.dumps([session, nid, identity, score, preliminary, status], sort_keys=True)
        result_items.append(
            dict(
                id=sha256(token.encode()).hexdigest(),
                identity=identity,
                score=score,
                preliminary=preliminary,
            )
        )
    return result_items


def text(value: str) -> str:
    plain = import_module("anki.utils").strip_html(value).strip()
    return plain[:4096] + ("…" if len(plain) > 4096 else "")


def row_for(plan: Plan, nid: object):
    if type(nid) is not int or not 0 < nid < 2**53:
        raise ValueError(STALE)
    row = plan.db.execute(
        "SELECT id,model,data,analysis,review FROM notes WHERE id=? AND review IS NOT NULL", (nid,)
    ).fetchone()
    if not row:
        raise ValueError(STALE)
    return row


def current(plan: Plan, row: tuple, existing: set[int]):
    nid, model, data, _, _ = row
    rule = plan.rules[model]
    note = plan.col.get_note(nid) if nid in existing else None
    if note is None or str(note.mid) != model or plan.current(note, rule) != data:
        return None
    return note


def page(plan: Plan, analyzer: Any, after: int, category: str, op: Operation) -> dict:
    if type(after) is not int or not 0 <= after < 2**53 or category not in ("", *CATEGORIES):
        raise ValueError(STALE)
    condition = "review=?" if category else "review IS NOT NULL"
    rows = plan.db.execute(
        "SELECT id,model,data,analysis,review FROM notes WHERE id>? AND "
        + condition
        + " ORDER BY id LIMIT 9",
        (after, category) if category else (after,),
    ).fetchall()
    cases = []
    stale = []
    existing = plan.writable_ids(rows) if rows else set()
    for index, row in enumerate(rows[:8]):
        op.report(Progress("scan", index, min(len(rows), 8), "notes"))
        op.check()
        nid, model, data, raw, kind = row
        note = current(plan, row, existing)
        if note is None:
            plan.transition(nid, "stale", kind)
            stale.append(nid)
            continue
        rule = plan.rules[model]
        answer = json.loads(raw)
        choices = options(analyzer, answer, nid, plan.id)
        for choice in choices:
            choice["meanings"] = meanings(analyzer.view, choice["identity"] or {})
        projection = json.loads(data)
        cases.append(
            dict(
                id=nid,
                category=kind,
                source=text(note[rule.source]),
                model=rule.name,
                context=rule.context,
                detail=text(note[rule.context]) if rule.context else "",
                fields=[
                    dict(name=k, value=v[:4096] + ("…" if len(v) > 4096 else ""))
                    for k, v in zip(rule.targets, projection["fields"], strict=True)
                ],
                prefix=rule.prefix,
                tags=projection["tags"],
                choices=choices,
                overwrite=plan.config.overwrite,
                status=answer["status"],
            )
        )
    return dict(
        summary=plan.summary(), cases=cases, stale=stale, next=rows[7][0] if len(rows) > 8 else None
    )


def resolve(plan: Plan, analyzer: Any, row: tuple, action: dict) -> tuple[int | None, int]:
    nid, model, data, raw, kind = row
    rule = plan.rules[model]
    projection = Projection(**json.loads(data))
    mode = action.get("action")
    if mode in ("skip", "keep") and set(action) == {"id", "action"}:
        if mode == "keep" and not any(decide(rule, projection, n, True)[2] for n in (0, 1)):
            raise ValueError(STALE)
        return None, 0
    answer = json.loads(raw)
    choices = options(analyzer, answer, nid, plan.id)
    item = next((c for c in choices if c["id"] == action.get("option")), None)
    if not item:
        raise ValueError(STALE)
    keys = {"id", "option", "action", "replace"}
    score = item["score"]
    expected = "select" if kind == "ambiguous" else "confirm"
    if item["preliminary"] is not None:
        score = item["preliminary"]
        expected = "accept"
    elif score is None:
        expected = "manual"
        keys.add("value")
        score = action.get("value")
    if set(action) != keys or expected != mode or type(score) is not int or not 0 <= score <= 100:
        raise ValueError(STALE)
    _, changes, replaced = decide(rule, projection, score, True)
    if action["replace"] is not (bool(replaced) and not plan.config.overwrite):
        raise ValueError(STALE)
    return score, changes


def apply(
    plan: Plan, analyzer: Any, actions: list, op: Operation, check: Callable[[], None], label: str
) -> dict:
    if not isinstance(actions, list) or not actions or len(actions) > plan.counts["review"]:
        raise ValueError(STALE)
    validated: dict[int, tuple[int | None, int, str]] = {}
    for index, action in enumerate(actions):
        op.report(Progress("fill", index, 2 * len(actions), "notes"))
        op.check()
        if not isinstance(action, dict):
            raise ValueError(STALE)
        row = row_for(plan, action.get("id"))
        if row[0] in validated:
            raise ValueError(STALE)
        validated[row[0]] = (*resolve(plan, analyzer, row, action), action["action"])
    target = None
    finished: dict[int, str] = {}
    state = "done"
    try:
        for ids in batched(validated, SIZE, strict=False):
            op.report(Progress("fill", len(actions) + len(finished), 2 * len(actions), "notes"))
            check()
            rows = [row_for(plan, nid) for nid in ids]
            existing = plan.writable_ids(rows)
            notes = []
            outcomes = {}
            for row in rows:
                op.check()
                nid, model, data, _, _ = row
                note = current(plan, row, existing)
                score, amount, mode = validated[nid]
                if note is None:
                    outcomes[nid] = "stale"
                elif score is None or not amount:
                    outcomes[nid] = "skipped" if mode == "skip" else "kept"
                else:
                    plan.assign(note, plan.rules[model], data, score)
                    notes.append(note)
            op.check()
            check()
            if notes:
                target = plan.write(
                    notes,
                    label,
                    target,
                    {n.id: validated[n.id][1] for n in notes},
                    {r[0]: r[-1] for r in rows},
                )
                finished.update({n.id: "written" for n in notes})
            for nid, outcome in outcomes.items():
                plan.transition(nid, outcome, row_for(plan, nid)[-1])
                finished[nid] = outcome
    except Exception as exc:
        if not finished:
            raise
        state = (
            "cancelled"
            if isinstance(exc, DictionaryError) and exc.kind == ErrorKind.CANCELLED
            else "failed"
        )
    return dict(summary=plan.summary(), finished=finished, state=state)
