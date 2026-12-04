"""Построить эталон из APKG, CrowdAnki и исходных словарей до запуска приложения."""

import argparse
import gzip
import io
import json
import re
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Iterator
from hashlib import sha256
from itertools import groupby, pairwise
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from zipfile import ZipFile

from .reference_inputs import apkg_inputs, crowd_inputs
from .user_reference import load as load_users
from .verify_reference import _MORAE, _load_raw, _reading_key, _width_key, sha256_file

_KANA = re.compile(r"[ぁ-ゖァ-ヺーゝゞヽヾ]+")
_COMMON = ("ichi1", "news1", "gai1", "spec1", "spec2")
_SECONDARY = ("ichi2", "news2", "gai2")
_LIMITED = {"arch", "obs", "obsc", "hist", "dated", "rare", "poet"}
_USAGE_ORDER = ("limited", "conflict", "unmarked", "common")
_REPEATABLE = re.compile(r"[あ-ゖヷ-ヺ]")
_REPEAT_EXCLUDED = set("ぁぃぅぇぉっゃゅょゎんゕゖ")


def _can_read(reading: str) -> bool:
    width = _width_key(reading.strip(" \u3000"))
    if not _KANA.fullmatch(width) or width[0] in "ーゝゞヽヾ":
        return False
    tokens = _MORAE.findall(width)
    return all(
        following not in "ゝゞヽヾ"
        or (
            (following in "ゝゞ") == ("あ" <= previous <= "ゖ")
            and (kana := previous if previous in "ヷヸヹヺ" else _reading_key(previous))
            not in _REPEAT_EXCLUDED
            and _REPEATABLE.fullmatch(kana)
        )
        for previous, following in pairwise(tokens)
    )


def _parse(value: str) -> tuple[str, str | None, list[str]]:
    prefix, bracket, tail = value.strip(" \u3000").partition("{")
    term = tail[:-1].strip(" \u3000")
    invalid = ("invalid_input", None, [])
    if not bracket or not tail.endswith("}") or not term:
        return invalid
    for char in _width_key(term):
        if (
            _KANA.fullmatch(char)
            or char in "々〆〇・"
            or "A" <= char <= "Z"
            or "a" <= char <= "z"
            or unicodedata.name(char, "").startswith(
                ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")
            )
        ):
            continue
        return invalid
    prefix = prefix.strip(" \u3000")
    if prefix in ("", "*"):
        return ("all" if prefix else "auto"), term, []
    readings = [item.strip(" \u3000") for item in prefix.split(",")]
    if not all(map(_can_read, readings)) or len(set(map(_reading_key, readings))) != len(readings):
        return invalid
    return ("single" if len(readings) == 1 else "multiple"), term, readings


def _tags(node: ElementTree.Element, tag: str) -> list[str]:
    return [child.text for child in node.iterfind(tag) if child.text]


def _senses(entry: ElementTree.Element) -> Iterator[list[Any]]:
    pos: list[str] = []
    for ordinal, node in enumerate(entry.iterfind("sense")):
        pos = _tags(node, "pos") or pos
        language = "{http://www.w3.org/XML/1998/namespace}lang"
        yield [
            ordinal,
            {
                "spellings": _tags(node, "stagk"),
                "readings": _tags(node, "stagr"),
                "misc": _tags(node, "misc"),
                "dialect": _tags(node, "dial"),
                "pos": pos,
                "glosses": [
                    {
                        "text": gloss.text,
                        "language": gloss.get(language, "eng"),
                        "type": gloss.get("g_type"),
                    }
                    for gloss in node.iterfind("gloss")
                    if gloss.text and gloss.get(language, "eng") in ("eng", "jpn")
                ],
                "qualifiers": {
                    field: _tags(node, tag)
                    for field, tag in [
                        ("fields", "field"),
                        ("notes", "s_inf"),
                        ("references", "xref"),
                        ("antonyms", "ant"),
                    ]
                },
            },
        ]


def _fact(source: str, origin: str, reading: str, **fields: Any) -> dict[str, Any]:
    return {
        "source_id": source,
        "origin": origin,
        "reading": reading,
        "entry_id": None,
        "spelling_priorities": [],
        "spelling_info": [],
        "reading_priorities": [],
        "reading_info": [],
        "senses": [],
    } | fields


def _article(entry: ElementTree.Element, terms: set[str]) -> Iterator[tuple[str, dict[str, Any]]]:
    spellings = list(entry.iterfind("k_ele"))
    readings = list(entry.iterfind("r_ele"))
    keys = {_width_key(node.findtext("keb", "")) for node in spellings}
    keys |= {_width_key(node.findtext("reb", "")) for node in readings}
    if not keys & terms:
        return
    senses = list(_senses(entry))
    for node in readings:
        reading = node.findtext("reb", "")
        restrictions = set(_tags(node, "re_restr"))
        eligible = (
            [
                (form.findtext("keb", ""), form)
                for form in spellings
                if not restrictions or form.findtext("keb", "") in restrictions
            ]
            if node.find("re_nokanji") is None
            else []
        )
        kana = _width_key(reading)
        written = [
            (key, text, form)
            for text, form in eligible
            for key in dict.fromkeys((_width_key(text), kana))
        ]
        if not eligible and kana in terms:
            written = [(kana, "", ElementTree.Element("k_ele"))]
        for key, text, form in written:
            if key not in terms:
                continue
            applicable = [
                [ordinal, sense]
                for ordinal, sense in senses
                if (not sense["spellings"] or text in sense["spellings"])
                and (not sense["readings"] or reading in sense["readings"])
            ]
            if applicable or not senses:
                yield (
                    key,
                    _fact(
                        "jmdict",
                        "lexical",
                        reading,
                        entry_id=entry.findtext("ent_seq"),
                        spelling_priorities=_tags(form, "ke_pri"),
                        spelling_info=_tags(form, "ke_inf"),
                        reading_priorities=_tags(node, "re_pri"),
                        reading_info=_tags(node, "re_inf"),
                        senses=applicable,
                    ),
                )


def _articles(path: Path, terms: set[str]) -> dict[str, list[dict[str, Any]]]:
    # Эталон читает зафиксированный исходный JMdict. Метки сущностей нужны как коды.
    content = path.read_bytes()
    xml = gzip.decompress(content) if content.startswith(b"\x1f\x8b") else content
    xml = re.sub(rb"&(?!amp;|lt;|gt;|quot;|apos;)([a-zA-Z][\w-]*);", rb"\1", xml)
    rows: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for _, node in ElementTree.iterparse(io.BytesIO(xml), events=("end",)):
        if node.tag == "entry":
            for term, fact in _article(node, terms):
                rows[term].append(fact)
            node.clear()
    return rows


def _usage(facts: list[dict[str, Any]]) -> str:
    labels = set()
    for fact in facts:
        tags = set(fact["reading_info"])
        historical = bool(fact["senses"]) and all(
            _LIMITED.intersection(sense["misc"]) for _, sense in fact["senses"]
        )
        has_limit = historical or bool(tags & {"ok", "rk", "sk"})
        common = set(_COMMON).intersection(fact["spelling_priorities"] + fact["reading_priorities"])
        if common and has_limit and "sk" not in tags:
            return "conflict"
        if has_limit or set(fact["spelling_info"]) & {"oK", "rK", "sK"}:
            labels.add("limited")
        else:
            labels.add("common" if common else "unmarked")
    if "limited" in labels and len(labels) > 1:
        return "conflict"
    return next((label for label in ("common", "limited") if label in labels), "unmarked")


def _decide(
    facts: list[dict[str, Any]], mode: str
) -> tuple[list[dict[str, Any]], list[str], str | None]:
    if not facts:
        return [], [], None
    sorted_facts = sorted(facts, key=lambda row: _reading_key(row["reading"]))
    grouped = {
        key: list(group)
        for key, group in groupby(sorted_facts, lambda row: _reading_key(row["reading"]))
    }
    keys = list(dict.fromkeys(_reading_key(row["reading"]) for row in facts))
    ordinary_articles = {
        row["entry_id"] for row in facts if row["entry_id"] and "sk" not in row["reading_info"]
    }
    candidates = []
    priority: dict[tuple[int, str], set[str]] = {}
    for ordinal, key in enumerate(keys):
        rows = grouped[key]
        lexical = [row for row in rows if row["origin"] == "lexical"]
        ordinary = [row for row in lexical if "sk" not in row["reading_info"]]
        used = ordinary or lexical
        for area in ("reading", "spelling"):
            priority[ordinal, area] = {tag for row in used for tag in row[f"{area}_priorities"]}
        # При равенстве сохраняется очередность источников и строк.
        eligible = sorted(
            rows,
            key=lambda row: (
                not _can_read(row["reading"]),
                row["origin"] != "user",
                mode != "all" and "sk" in row["reading_info"],
            ),
        )
        representative = eligible[0] if _can_read(eligible[0]["reading"]) else rows[0]
        candidates.append(
            {"reading": representative["reading"], "usage": _usage(used), "facts": rows}
        )

    usable = [i for i, candidate in enumerate(candidates) if _can_read(candidate["reading"])]
    active = usable
    if not usable:
        selected, reason = [], "no_usable_reading"
    elif mode == "all":
        selected, reason = usable, "all"
    else:
        active = [
            i
            for i in usable
            if any(
                "sk" not in row["reading_info"] or row["entry_id"] not in ordinary_articles
                for row in candidates[i]["facts"]
            )
        ] or usable
        users = [
            i for i in active if any(row["origin"] == "user" for row in candidates[i]["facts"])
        ]
        if users:
            active = users
            selected = users[:1]
            reason = "only_reading" if len(candidates) == 1 else "user_priority"
        else:
            selected, reason = _choose(candidates, active, priority)
    for i, candidate in enumerate(candidates):
        candidate["decision"] = (
            "selected"
            if i in selected
            else "limited"
            if i not in active or candidate["usage"] == "limited"
            else "ambiguous"
        )
    return candidates, [candidates[i]["reading"] for i in selected], reason


def _choose(
    candidates: list[dict[str, Any]], active: list[int], priority: dict[tuple[int, str], set[str]]
) -> tuple[list[int], str]:
    if len(active) == 1:
        return active, "only_reading"

    def common(i: int, area: str) -> int:
        if candidates[i]["usage"] in {"limited", "conflict"}:
            return 0
        tags = priority[i, area]
        return 2 if tags.intersection(_COMMON) else int(bool(tags.intersection(_SECONDARY)))

    def frequency(i: int, area: str) -> int:
        return next((48 - n + 1 for n in range(1, 49) if f"nf{n:02}" in priority[i, area]), 0)

    contenders = active
    rules: list[tuple[str, Callable[[int], int]]] = [
        ("reading_commonness", lambda i: common(i, "reading")),
        ("reading_frequency_group", lambda i: frequency(i, "reading")),
        ("spelling_commonness", lambda i: common(i, "spelling")),
        ("spelling_frequency_group", lambda i: frequency(i, "spelling")),
        ("usage_restriction", lambda i: _USAGE_ORDER.index(candidates[i]["usage"])),
    ]
    for reason, score in rules:
        best = max(map(score, contenders))
        contenders = [i for i in contenders if score(i) == best]
        if len(contenders) == 1:
            return contenders, reason
    return contenders[:1], "source_order"


def build(
    apkg: Path,
    crowdanki: Path,
    jmdict: Path,
    kanjium: Path,
    config: dict[str, Any],
    user_entries: Path | None,
    criteria: dict[str, Any],
) -> dict[str, Any]:
    notes, cards = apkg_inputs(apkg, config["note_types"])
    assert notes == crowd_inputs(crowdanki, config["note_types"]), "APKG и CrowdAnki расходятся."
    edge: list[str] = config["edge_inputs"]
    parsed = {value: _parse(value) for value in dict.fromkeys([*notes.values(), *edge])}
    terms = {
        _width_key(term) for mode, term, _ in parsed.values() if mode in {"auto", "all"} and term
    }
    articles = _articles(jmdict, terms)
    accents = _load_raw(kanjium, terms, raw_readings=True)
    users: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sources = {"jmdict": sha256_file(jmdict), "kanjium": sha256_file(kanjium)}
    with jmdict.open("rb") as stream:
        compressed = stream.read(2) == b"\x1f\x8b"
        stream.seek(0)
        if compressed:
            with gzip.GzipFile(fileobj=stream) as xml:
                header = xml.read(128 * 1024)
        else:
            header = stream.read(128 * 1024)
    date = re.search(rb"<!--\s*JMdict created:\s*(\d{4}-\d{2}-\d{2})\s*-->", header)
    with ZipFile(kanjium) as archive:
        kanjium_revision = json.loads(archive.read("index.json"))["revision"]
    revisions = {
        "jmdict": date[1].decode("ascii") if date else sources["jmdict"],
        "kanjium": kanjium_revision,
    }
    if user_entries is not None:
        sources["user"] = sha256_file(user_entries)
        stored = []
        for record in load_users(user_entries):
            term = _width_key(record["term"].strip(" \u3000"))
            reading = record["reading"].strip(" \u3000")
            users[term].append(_fact("user", "user", reading))
            stored.append(
                dict(
                    term=record["term"].strip(" \u3000"),
                    reading=reading,
                    positions=record["positions"],
                )
            )
        payload = json.dumps(stored, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        revisions["user"] = sha256(payload.encode()).hexdigest()

    def expectation(value: str, *, note: bool = False) -> dict[str, Any]:
        mode, term, readings = (
            ("empty_input", None, []) if note and not value.strip() else parsed[value]
        )
        candidates = []
        reason = "explicit" if mode == "multiple" else None
        if mode in {"auto", "all"} and term is not None:
            key = _width_key(term)
            # Стенды устанавливают Kanjium, затем JMdict, затем пользовательский словарь.
            facts = (
                [_fact("kanjium", "pitch", reading) for reading in accents.get(key, {})]
                + articles.get(key, [])
                + users.get(key, [])
            )
            candidates, readings, reason = _decide(facts, mode)
        return dict(
            value=value,
            mode=mode,
            term=term,
            readings=readings,
            reason=reason,
            candidates=candidates,
        )

    return {
        "apkg_sha256": sha256_file(apkg),
        "crowdanki_sha256": sha256_file(crowdanki),
        "sources": sources,
        "revisions": revisions,
        "criteria": criteria,
        "cards": cards,
        "notes": {guid: expectation(value, note=True) for guid, value in notes.items()},
        "edge": [expectation(value) for value in edge],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("apkg", "crowdanki", "jmdict", "kanjium", "config", "criteria", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--user-entries", type=Path)
    args = parser.parse_args()
    result = build(
        args.apkg,
        args.crowdanki,
        args.jmdict,
        args.kanjium,
        json.loads(args.config.read_bytes()),
        args.user_entries,
        json.loads(args.criteria.read_bytes()),
    )
    args.output.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
