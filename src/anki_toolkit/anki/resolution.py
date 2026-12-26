"""Очередь решений одного плана частотности."""

import json
import logging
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

from .batch import SIZE, STALE, Plan, Projection, WriteConfirmationError, decide, has_value

CATEGORIES = ("ambiguous", "missing", "protected")
_LOG = logging.getLogger(__name__)
_POS = {
    "名詞": ("noun", ("n", "n-adv", "n-t", "n-pr", "n-pref", "n-suf")),
    "名詞-固有名詞": ("proper noun", ("n-pr",)),
    "名詞-数詞": ("numeric", ("num",)),
    "動詞": ("verb", ("v",)),
    "形容詞": ("adjective", ("adj-i", "adj-ix", "adj-kari", "adj-ku")),
    "副詞": ("adverb", ("adv", "adv-to")),
    "助詞": ("particle", ("prt",)),
    "接続詞": ("conjunction", ("conj",)),
    "代名詞": ("pronoun", ("pn",)),
    "感動詞": ("interjection", ("int",)),
    "形状詞": ("adjectival", ("adj-na", "adj-nari")),
    "助動詞": ("auxiliary", ("aux", "aux-v", "aux-adj", "cop")),
    "連体詞": ("adnominal", ("adj-pn",)),
    "接頭辞": ("prefix", ("pref", "n-pref")),
    "接尾辞": ("suffix", ("suf", "n-suf")),
    "連語": ("phrase", ("exp",)),
}


def compatible(pos: str | None, tags: list[str]) -> bool:
    if not pos or not tags:
        return True
    key = pos
    while key not in _POS and "-" in key:
        key = key.rsplit("-", 1)[0]
    if key not in _POS:
        return False
    word, codes = _POS[key]
    for t in tags:
        lower = t.lower()
        if (
            t in codes
            or (key == "動詞" and t.startswith("v"))
            or (key == "名詞-固有名詞" and "proper noun" in lower)
            or word in lower.split()
        ):
            return True
    return False


def _fact_glosses(fact: Any, wanted: str, pos: Any):
    if reading_key(fact.reading) != wanted:
        return
    for _, sense in fact.senses:
        if compatible(pos, sense["pos"]):
            for gloss in sense["glosses"]:
                yield gloss["text"][:256]


def _dictionary_glosses(view: Any, key: str, wanted: str, pos: Any):
    for entry in view.lexical(key):
        for fact in facts(key, entry, "", ""):
            yield from _fact_glosses(fact, wanted, pos)


def meanings(view: Any, identity: dict[str, Any]) -> list[str]:
    reading = identity.get("reading")
    if not reading:
        return []
    values: dict[str, None] = {}
    for gloss in _dictionary_glosses(
        view, identity["lemma"], reading_key(reading), identity.get("pos")
    ):
        values[gloss] = None
        if len(values) >= 16:
            return list(values)
    return list(values)


def _candidate_choice(analyzer: Any, result: Any, candidate: Any) -> tuple:
    chosen = analyzer.candidate(result, candidate)
    if chosen.status == "personal" and chosen.identity is not None:
        return asdict(chosen.identity), chosen.score, None, chosen.status
    matched = chosen.identity == candidate
    return (
        asdict(candidate),
        chosen.score if matched else None,
        chosen.preliminary if matched else None,
        chosen.status,
    )


def options(analyzer: Any, answer: dict, nid: int, session: str) -> list[dict]:
    from anki_toolkit.modules.frequency import Request

    items = []
    if answer["status"] == "ambiguous" and not answer.get("conflict"):
        result = analyzer.analyze(
            Request(answer["request"], reading=answer.get("reading"), pos=answer.get("pos"))
        )
        if (
            result.status != "ambiguous"
            or [asdict(i) for i in result.candidates] != answer["candidates"]
        ):
            raise ValueError(STALE)
        items.extend(
            _candidate_choice(analyzer, result, candidate)
            for candidate in dict.fromkeys(result.candidates)
        )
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
            {
                "id": sha256(token.encode()).hexdigest(),
                "identity": identity,
                "score": score,
                "preliminary": preliminary,
            }
        )
    return result_items


def prepare(plan: Plan, analyzer: Any, op: Operation) -> None:
    """Сохранить варианты в пределах плана, пока доступен индекс сканирования."""
    rows = plan.db.execute("SELECT id,analysis FROM notes WHERE review IS NOT NULL")
    for nid, raw in rows:
        op.check()
        choices = options(analyzer, json.loads(raw), nid, plan.id)
        for choice in choices:
            choice["meanings"] = meanings(analyzer.view, choice["identity"] or {})
        plan.db.execute(
            "INSERT INTO choices VALUES(?,?)", (nid, json.dumps(choices, ensure_ascii=False))
        )
    plan.db.commit()


def _choices(plan: Plan, nid: int) -> list[dict]:
    row = plan.db.execute("SELECT items FROM choices WHERE id=?", (nid,)).fetchone()
    if row is None:
        raise ValueError(STALE)
    return json.loads(row[0])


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
    if note is None or str(note.mid) != rule.model or plan.current(note, rule) != data:
        return None
    return note


def _check_page_args(after: object, category: object) -> None:
    if type(after) is not int or not 0 <= after < 2**53 or category not in ("", *CATEGORIES):
        raise ValueError(STALE)


def _page_case(
    plan: Plan,
    rule: Any,
    note: Any,
    nid: int,
    kind: str,
    status: str,
    data: str,
    choices: list,
    reason: str | None = None,
) -> dict:
    projection = json.loads(data)
    return {
        "id": nid,
        "category": kind,
        "source": text(note[rule.source]),
        "fields": [
            {
                "name": k,
                "value": v[:4096] + ("…" if len(v) > 4096 else ""),
                "filled": has_value(v),
            }
            for k, v in zip(rule.targets, projection["fields"], strict=True)
        ],
        "prefix": rule.prefix,
        "tags": projection["tags"],
        "choices": choices,
        "overwrite": plan.config.overwrite,
        "status": status,
        "reason": reason,
    }


def _page_cases(
    plan: Plan,
    rows: list[Any],
    existing: set[int],
    op: Operation,
) -> tuple[list[dict], list[int], list[tuple[int, str]]]:
    cases: list[dict] = []
    stale: list[int] = []
    stale_rows: list[tuple[int, str]] = []
    for index, row in enumerate(rows[:8]):
        op.report(Progress("scan", index, min(len(rows), 8), "notes"))
        op.check()
        nid, model, data, raw, kind = row
        note = current(plan, row, existing)
        if note is None:
            stale_rows.append((nid, kind))
            stale.append(nid)
            continue
        rule = plan.rules[model]
        answer = json.loads(raw)
        choices = _choices(plan, nid)
        reason = answer.get("reason") if answer.get("conflict") else None
        hint = answer.get("pos") or (answer.get("reading") and not answer.get("inferred"))
        if answer["status"] == "unresolved" and answer.get("unit") == "word" and hint:
            reason = "freqHintMismatch"
        cases.append(
            _page_case(plan, rule, note, nid, kind, answer["status"], data, choices, reason)
        )
    return cases, stale, stale_rows


def page(
    plan: Plan,
    view: Any,
    after: int,
    category: str,
    op: Operation,
    check: Callable[[], None] | None = None,
) -> dict:
    _check_page_args(after, category)
    condition = "review=?" if category else "review IS NOT NULL"
    rows = plan.db.execute(
        "SELECT id,model,data,analysis,review FROM notes WHERE id>? AND "
        + condition
        + " ORDER BY id LIMIT 9",
        (after, category) if category else (after,),
    ).fetchall()
    existing = plan.writable_ids(rows) if rows else set()
    cases, stale, stale_rows = _page_cases(plan, rows, existing, op)
    op.check()
    if check is not None:
        check()
    for nid, kind in stale_rows:
        plan.transition(nid, "stale", kind)
    return {
        "summary": plan.summary(),
        "cases": cases,
        "jmdict": view.has_jmdict,
        "matched": plan.counts[category or "review"]
        - (plan.counts["unsafe"] if category == "protected" else 0),
        "stale": stale,
        "next": rows[7][0] if len(rows) > 8 else None,
    }


def resolve(plan: Plan, row: tuple, action: dict) -> tuple[int | None, int]:
    nid, model, data, _, kind = row
    rule = plan.rules[model]
    projection = Projection(**json.loads(data))
    mode = action.get("action")
    if mode in ("skip", "keep") and set(action) == {"id", "action"}:
        if mode == "keep" and not any(decide(rule, projection, n, True)[2] for n in (0, 1)):
            raise ValueError(STALE)
        return None, 0
    choices = _choices(plan, nid)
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


def _validated_actions(plan: Plan, actions: list, op: Operation) -> dict:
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
        validated[row[0]] = (*resolve(plan, row, action), action["action"])
    return validated


def _batch_outcomes(
    plan: Plan, validated: dict, rows: list[tuple], existing: set[int], op: Operation
) -> tuple[list, dict[int, str]]:
    notes: list[Any] = []
    outcomes: dict[int, str] = {}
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
    return notes, outcomes


def _write_batch(
    plan: Plan,
    validated: dict,
    ids: tuple[int, ...],
    op: Operation,
    check: Callable[[], None],
    label: str,
    target: int | None,
    finished: dict[int, str],
) -> int | None:
    rows = [row_for(plan, nid) for nid in ids]
    existing = plan.writable_ids(rows)
    notes, outcomes = _batch_outcomes(plan, validated, rows, existing, op)
    op.check()
    check()
    if notes:
        try:
            target = plan.write(
                notes,
                label,
                target,
                {n.id: validated[n.id][1] for n in notes},
                {r[0]: r[-1] for r in rows},
            )
        except WriteConfirmationError as exc:
            finished.update(dict.fromkeys(exc.written, "written"))
            raise
        finished.update({n.id: "written" for n in notes})
    for nid, outcome in outcomes.items():
        plan.transition(nid, outcome, row_for(plan, nid)[-1])
        finished[nid] = outcome
    return target


def apply(plan: Plan, actions: list, op: Operation, check: Callable[[], None], label: str) -> dict:
    validated = _validated_actions(plan, actions, op)
    target = None
    finished: dict[int, str] = {}
    state = "done"
    total = len(actions)
    try:
        for ids in batched(validated, SIZE, strict=False):
            op.report(Progress("fill", total + len(finished), 2 * total, "notes"))
            check()
            target = _write_batch(plan, validated, ids, op, check, label, target, finished)
    except Exception as exc:
        if not finished:
            raise
        state = (
            "cancelled"
            if isinstance(exc, DictionaryError) and exc.kind == ErrorKind.CANCELLED
            else "failed"
        )
        if state == "failed":
            _LOG.exception(
                "Ручное применение частотности прервано: обработано %d из %d, записано %d.",
                len(finished),
                total,
                sum(value == "written" for value in finished.values()),
            )
    return {"summary": plan.summary(), "finished": finished, "state": state}
