"""Сверить результаты Anki с сырыми рядами Kanjium и независимыми эталонами."""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from hashlib import file_digest
from pathlib import Path
from typing import Any
from zipfile import ZipFile

if __package__:
    from .user_reference import load as load_users
else:
    from user_reference import load as load_users

type RawRows = dict[str, dict[str, list[dict[str, Any]]]]
type UserPairs = dict[tuple[str, str], list[int | str]]


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


_FULLWIDTH_LATIN = str.maketrans(
    {chr(code): chr(code - 0xFEE0) for code in (*range(0xFF21, 0xFF3B), *range(0xFF41, 0xFF5B))}
)


def _width_key(text: str) -> str:
    wide = re.sub(r"[\uff61-\uff9f]+", lambda match: unicodedata.normalize("NFKC", match[0]), text)
    return unicodedata.normalize("NFC", wide).translate(_FULLWIDTH_LATIN)


def _reading_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", _width_key(text))
    hira = "".join(
        chr(ord(char) - 96) if "ァ" <= char <= "ヶ" or char in "ヽヾ" else char
        for char in decomposed
    )
    return unicodedata.normalize("NFC", hira)


def _load_raw(path: Path, terms: set[str]) -> RawRows:
    source: RawRows = defaultdict(lambda: defaultdict(list))
    with ZipFile(path) as bank:
        names = [
            (int(match[1]), name)
            for name in bank.namelist()
            if (match := re.fullmatch(r"term_meta_bank_(\d+)\.json", name))
        ]
        assert names
        for _, name in sorted(names):
            for term, kind, value in json.loads(bank.read(name)):
                normalized = _width_key(term)
                if normalized in terms and kind == "pitch":
                    source[normalized][_reading_key(value["reading"])].extend(value["pitches"])
    return source


# Каждая строка задаёт гласную и согласные, которые образуют с ней одну мору.
_DIGRAPHS = {
    "ァ": "ウクグツフヴ",
    "ィ": "ウクグスズテデトドフヴ",
    "ゥ": "トドホ",
    "ェ": "イウキギシジチヂニヒビピミリグツフヴ",
    "ォ": "ウグツフヴ",
    "ャ": "キギシジチヂニヒビピミリ",
    "ュ": "キギシジチヂニヒビピミリテデフヴ",
    "ョ": "キギシジチヂニヒビピミリフヴ",
    "ヮ": "クグ",
}
_MORAE = re.compile(
    "|".join(
        f"[{initials}]{small}|[{_reading_key(initials)}]{_reading_key(small)}"
        for small, initials in _DIGRAPHS.items()
    )
    + "|."
)
_EXIT_CODES = {
    "found": 0,
    "partial": 0,
    "not_found": 3,
    "reading_mismatch": 3,
    "reading_not_found": 3,
    "no_accent": 3,
    "invalid_accent": 5,
    "invalid_input": 5,
    "ambiguous": 5,
}
_UPPER_DIAGNOSTICS = {"ambiguous", "invalid_input", "reading_not_found"}


def _check_contour(variant: dict[str, Any], count: int) -> bool:
    position = variant["match"]["pitch"]["position"]
    if isinstance(position, str):
        complete = (
            position if len(position) in (count, count + 1) and set(position) <= {"H", "L"} else ""
        )
    elif 0 <= position <= count:
        complete = (
            "L" + "H" * count
            if position == 0
            else "H" + "L" * count
            if position == 1
            else "L" + "H" * (position - 1) + "L" * (count + 1 - position)
        )
    else:
        complete = ""
    contour = variant["contour"]
    if not complete:
        assert contour is None and variant["diagnostic"]["code"] == "invalid_position"
        return False
    expected_next = complete[count:] or None
    expected_steps = [i for i in range(1, len(complete)) if complete[i - 1 : i + 1] == "HL"]
    assert variant["diagnostic"] is None
    assert "".join(contour["tones"]) == complete[:count]
    assert contour["following_tone"] == expected_next
    assert contour["downsteps"] == expected_steps
    assert contour["word_final_drop"] == (count in expected_steps if expected_next else None)
    return True


def _check_pair(
    report: dict[str, Any],
    term: str,
    reading: str,
    raw: RawRows,
    user: UserPairs,
    revisions: dict[str, str],
) -> str:
    term_key, reading_key = _width_key(term), _reading_key(reading)
    assert (report["term"], report["reading"]) == (term, reading), report
    assert report["normalized_term"] == term_key
    assert report["display_reading"] == _width_key(reading)
    morae = [
        {"text": m[0], "start": m.start(), "end": m.end()}
        for m in _MORAE.finditer(_width_key(reading))
    ]
    assert report["morae"] == morae, report["input"]
    readings = raw.get(term_key, {})
    positions = user.get((term_key, reading_key), [])
    variants = [("user", {"position": position}) for position in positions] + [
        ("kanjium", variant) for variant in readings.get(reading_key, [])
    ]
    actual = []
    valid = []
    for index, variant in enumerate(report["variants"]):
        match = variant["match"]
        assert match["revision"] == revisions[match["source_id"]], report["input"]
        assert _width_key(match["term"]) == term_key
        assert _reading_key(match["reading"]) == reading_key
        actual.append((match["source_id"], match["pitch"]))
        if _check_contour(variant, len(morae)):
            valid.append(index)
    assert actual == variants, (report["input"], actual, variants)
    selected = valid[0] if valid else None
    assert report["selected"] == selected, report["input"]
    status = (
        "found"
        if valid
        else "invalid_accent"
        if variants
        else "reading_mismatch"
        if readings or any(pair[0] == term_key for pair in user)
        else "not_found"
    )
    assert report["status"] == status, report["input"]
    if status != "found":
        assert report["diagnostic"]["code"] == status, report["input"]
    return status


def _check_request(
    item: dict[str, Any],
    expected: dict[str, Any],
    raw: RawRows,
    user: UserPairs,
    revisions: dict[str, str],
) -> tuple[str, list[str]]:
    mode, term = expected["mode"], expected["term"]
    value = expected["value"]
    assert item.get("field_value", item["input"]) == value, (item["guid"], value)
    analysis = item["analysis"]
    if mode == "empty_input":
        assert item["reason"] == mode and item["input"] is None and analysis is None
        return mode, []
    assert analysis["input"] == value
    readings = expected["readings"]
    if mode == "invalid_input":
        assert item["reason"] == mode and item["input"] is None
        status, pairs = mode, []
    elif mode == "single":
        assert item["reason"] is None and item["input"] == value and analysis["schema_version"] == 1
        status = _check_pair(analysis, term, readings[0], raw, user, revisions)
        return status, [status]
    else:
        assert item["reason"] is None and item["input"] == value and analysis["schema_version"] == 2
        assert (analysis["mode"], analysis["term"], analysis["reason"]) == (
            mode,
            term,
            expected["reason"],
        ), (value, analysis["reason"], expected["reason"])
        assert [c["reading"] for c in analysis["candidates"]] == expected["candidates"], value
        assert [pair["reading"] for pair in analysis["analyses"]] == readings, value
        pairs = [
            _check_pair(pair, term, reading, raw, user, revisions)
            for pair, reading in zip(analysis["analyses"], readings, strict=True)
        ]
        if not readings:
            status = "ambiguous" if expected["reason"] == "ambiguous" else "reading_not_found"
        else:
            count = pairs.count("found")
            status = "found" if count == len(pairs) else "partial" if count else "no_accent"
    assert analysis["status"] == status, value
    if status in _UPPER_DIAGNOSTICS:
        assert analysis["diagnostic"]["code"] == status and analysis["diagnostic"]["message"], value
    return status, pairs


def _coverage(registry: list[dict[str, Any]]) -> dict[str, Any]:
    categories = Counter(item["category"] for item in registry)
    modes = Counter(item["mode"] for item in registry)
    resolved = Counter(item["mode"] for item in registry if item["pair_statuses"])
    reading_statuses = Counter(status for item in registry for status in item["pair_statuses"])
    return {
        "input_modes": dict(modes),
        "note_statuses": dict(categories),
        "reading_statuses": dict(reading_statuses),
        "resolved_modes": dict(resolved),
        "accent_coverage": {
            "full": categories["found"],
            "partial": categories["partial"],
            "any": categories["found"] + categories["partial"],
            "all_notes": len(registry),
            "resolved_notes": resolved.total(),
            "found_readings": reading_statuses["found"],
            "all_readings": reading_statuses.total(),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("archive", "first", "restart", "cli", "cli_restart", "output"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("--expected-inputs", required=True, type=Path)
    parser.add_argument("--user-entries", type=Path)
    parser.add_argument("--configuration", type=Path)
    args = parser.parse_args()
    user_pairs: UserPairs = {}
    if args.user_entries:
        for record in load_users(args.user_entries):
            pair = (
                _width_key(record["term"].strip(" \u3000")),
                _reading_key(record["reading"].strip(" \u3000")),
            )
            assert pair not in user_pairs, pair
            user_pairs[pair] = record["positions"]

    first, restart, cli, cli_restart = map(
        _read, (args.first, args.restart, args.cli, args.cli_restart)
    )
    configuration = _read(args.configuration) if args.configuration else None
    if configuration is not None:
        assert all(
            configuration[check]
            for check in (
                "ok",
                "native_config_action",
                "multi_reading_analysis",
                "strict_input",
                "filter",
                "create",
                "preview",
                "edit",
                "remove",
            )
        )
    assert first["ok"] and restart["ok"] and first["pid"] != restart["pid"]
    for field in (
        "startup_state",
        "media_hash",
        "storage_hashes",
        "results",
        "edge",
        "card_counts",
    ):
        assert first[field] == restart[field], field
    for field in ("apkg_sha256", "wheel_sha256", "product"):
        assert first[field] == cli[field] == restart[field], field
    assert cli == cli_restart, "Результаты CLI изменились после перезапуска."
    assert first["results"] == [
        {k: v for k, v in entry.items() if k != "code"} for entry in cli["results"]
    ], "CLI и Anki дали разные результаты для колоды."
    assert first["edge"] == [item["analysis"] for item in cli["edge"]]

    reference = _read(args.expected_inputs)
    entries = reference["notes"]
    assert first["card_counts"] == reference["cards"]
    assert first["cards"] == restart["cards"] == sum(reference["cards"].values())
    assert len(entries) == len(first["results"]) == first["notes"] == restart["notes"]
    assert set(entries) == {item["guid"] for item in first["results"]}

    installed = {item["source"]["id"]: item["archive"] for item in first["installations"]}
    revisions = {source: archive["index"]["revision"] for source, archive in installed.items()}
    assert set(revisions) == (
        {"jmdict", "kanjium", "user"} if args.user_entries else {"jmdict", "kanjium"}
    )
    assert first["apkg_sha256"] == reference["apkg_sha256"]
    assert installed["jmdict"]["sha256"] == reference["jmdict_sha256"]
    with args.archive.open("rb") as stream:
        assert installed["kanjium"]["sha256"] == file_digest(stream, "sha256").hexdigest()
    if args.user_entries:
        assert installed["user"]["statistics"]["records_imported"] == len(user_pairs)
    raw = _load_raw(
        args.archive, {_width_key(entry["term"]) for entry in entries.values() if entry["term"]}
    )
    registry = []
    failures = []
    for item in cli["results"]:
        expected = entries[item["guid"]]
        mode = expected["mode"]
        try:
            status, pairs = _check_request(item, expected, raw, user_pairs, revisions)
            assert item["code"] == _EXIT_CODES.get(status), (status, item["code"])
        except (AssertionError, KeyError, TypeError) as error:
            failures.append(
                {
                    "guid": item["guid"],
                    "expected": expected,
                    "analysis": item["analysis"],
                    "error": str(error),
                }
            )
            continue
        registry.append(item | {"category": status, "mode": mode, "pair_statuses": pairs})
    if failures:
        args.output.with_name("verification-failures.json").write_text(
            json.dumps(failures, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        raise AssertionError(f"Эталону не соответствуют {len(failures)} заметок.")
    coverage = _coverage(registry)
    summary = {
        "notes": first["notes"],
        "cards": first["cards"],
        **coverage,
        "apkg_sha256": first["apkg_sha256"],
        "wheel_sha256": first["wheel_sha256"],
        "product": first["product"],
        "anki": first["anki"],
        "dictionaries": first["installations"],
        "configuration": configuration,
        "stress": {
            phase: item["stress"] for phase, item in (("import", first), ("restart", restart))
        },
    }
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    args.output.with_name("guid-registry.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"Подтверждены заметки: {len(entries)}. "
        f"Точные пары: {coverage['accent_coverage']['all_readings']}."
    )


if __name__ == "__main__":
    main()
