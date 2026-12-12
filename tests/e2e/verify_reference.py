"""Сверить результаты Anki с сырыми рядами Kanjium и независимыми эталонами."""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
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


def sha256_file(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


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


def _user_pairs(entries: Iterable[Mapping[str, Any]]) -> UserPairs:
    return {
        (
            _width_key(entry["term"].strip(" \u3000")),
            _reading_key(entry["reading"].strip(" \u3000")),
        ): entry["positions"]
        for entry in entries
    }


def _load_raw(path: Path, terms: set[str], *, raw_readings: bool = False) -> RawRows:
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
                    reading = value["reading"] if raw_readings else _reading_key(value["reading"])
                    source[normalized][reading].extend(value["pitches"])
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
        f"[{initials}{_reading_key(initials)}][{small}{_reading_key(small)}]"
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
}
_UPPER_DIAGNOSTICS = {"invalid_input", "reading_not_found"}


def _expected_tones(position: int | str, count: int) -> str:
    if isinstance(position, str):
        return (
            position if len(position) in (count, count + 1) and set(position) <= {"H", "L"} else ""
        )
    if 0 <= position <= count:
        return (
            "L" + "H" * count
            if position == 0
            else "H" + "L" * count
            if position == 1
            else "L" + "H" * (position - 1) + "L" * (count + 1 - position)
        )
    return ""


def _check_contour(variant: dict[str, Any], count: int) -> bool:
    complete = _expected_tones(variant["match"]["pitch"]["position"], count)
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


def expected_card(
    expected: dict[str, Any], raw: RawRows, user: UserPairs
) -> tuple[str, str, list[dict[str, Any]], list[str]]:
    mode, term, readings = expected["mode"], expected["term"], expected["readings"]
    if mode == "empty_input":
        return mode, expected["value"], [], []
    if mode == "invalid_input":
        return mode, expected["value"], [], []
    if not readings:
        return "reading_not_found", term, [], []

    term_key = _width_key(term)
    alternatives = raw.get(term_key, {})
    payloads = []
    statuses = []
    for reading in readings:
        key = _reading_key(reading)
        morae = _MORAE.findall(_width_key(reading))
        positions = [
            *user.get((term_key, key), []),
            *(variant["position"] for variant in alternatives.get(key, [])),
        ]
        tones = next(
            (value for pos in positions if (value := _expected_tones(pos, len(morae)))), ""
        )
        if tones:
            statuses.append("found")
            payloads.append(
                {
                    "morae": morae,
                    "tones": list(tones[: len(morae)]),
                    "following": tones[len(morae) :] or None,
                }
            )
        else:
            statuses.append(
                "invalid_accent"
                if positions
                else "reading_mismatch"
                if alternatives or any(pair[0] == term_key for pair in user)
                else "not_found"
            )
    count = statuses.count("found")
    status = (
        statuses[0]
        if mode == "single"
        else "found"
        if count == len(readings)
        else "partial"
        if count
        else "no_accent"
    )
    return status, " ".join(map(_width_key, readings)), payloads, statuses


def _check_pair(
    report: dict[str, Any],
    term: str,
    reading: str,
    raw: RawRows,
    user: UserPairs,
    revisions: dict[str, str],
) -> str:
    assert report["schema_version"] == 1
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
    expected_reason = (
        None
        if selected is None
        else "first_valid"
        if selected == 0
        else "first_valid_after_rejections"
    )
    assert report["selection_reason"] == expected_reason, report["input"]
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
    _check_diagnostic(report, None if status == "found" else status)
    return status


def _check_diagnostic(report: dict[str, Any], code: str | None) -> None:
    diagnostic = report["diagnostic"]
    if code is None:
        assert diagnostic is None
    else:
        assert diagnostic["code"] == code and diagnostic["message"]
        assert diagnostic["dictionary_kind"] is None


def _check_candidates(
    actual: list[dict[str, Any]], expected: list[dict[str, Any]], revisions: dict[str, str]
) -> None:
    projected = []
    for candidate in actual:
        facts = []
        for fact in candidate["facts"]:
            assert fact["revision"] == revisions[fact["source_id"]]
            facts.append({key: value for key, value in fact.items() if key != "revision"})
        projected.append(candidate | {"facts": facts})
    assert projected == expected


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
        assert analysis["schema_version"] == 2
        assert all(analysis[key] is None for key in ("mode", "term", "reason"))
        assert analysis["analyses"] == analysis["candidates"] == []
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
        _check_candidates(analysis["candidates"], expected["candidates"], revisions)
        assert [pair["reading"] for pair in analysis["analyses"]] == readings, value
        pairs = [
            _check_pair(pair, term, reading, raw, user, revisions)
            for pair, reading in zip(analysis["analyses"], readings, strict=True)
        ]
        assert [pair["input"] for pair in analysis["analyses"]] == [
            f"{reading}{{{term}}}" for reading in readings
        ]
        if not readings:
            status = "reading_not_found"
        else:
            count = pairs.count("found")
            status = "found" if count == len(pairs) else "partial" if count else "no_accent"
    assert analysis["status"] == status, value
    _check_diagnostic(analysis, status if status in _UPPER_DIAGNOSTICS else None)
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


def _check_coverage(coverage: dict[str, Any], criteria: dict[str, Any]) -> None:
    assert set(criteria) == {"full", "note_statuses", "reading_statuses"}
    assert type(criteria["full"]) is bool
    for key in ("note_statuses", "reading_statuses"):
        assert set(criteria[key]) <= coverage[key].keys(), (criteria[key], coverage[key])
    if criteria["full"]:
        counts = coverage["accent_coverage"]
        assert counts["full"] == counts["all_notes"] > 0
        assert counts["found_readings"] == counts["all_readings"] > 0


def _check_exit(actual: int | None, status: str) -> None:
    assert actual == (None if status == "empty_input" else _EXIT_CODES[status]), (status, actual)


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
                "native_action_failures_rejected",
                "noncancellable_close_waited",
                "identical_card_faces",
                "import_confirmation",
                "multi_reading_analysis",
                "user_reading_priority",
                "strict_input",
                "filter",
                "create",
                "required_tones",
                "edit",
                "remove",
            )
        )
        for field in ("wheel_sha256", "product"):
            assert configuration[field] == first[field], field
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
    assert revisions.keys() == reference["sources"].keys()
    assert revisions == reference["revisions"]
    assert first["apkg_sha256"] == reference["apkg_sha256"]
    assert {key: installed[key]["sha256"] for key in installed if key != "user"} == {
        key: digest for key, digest in reference["sources"].items() if key != "user"
    }
    with args.archive.open("rb") as stream:
        assert reference["sources"]["kanjium"] == file_digest(stream, "sha256").hexdigest()
    if args.user_entries:
        with args.user_entries.open("rb") as stream:
            assert reference["sources"]["user"] == file_digest(stream, "sha256").hexdigest()
        assert installed["user"]["sha256"] == reference["revisions"]["user"]
        assert installed["user"]["statistics"]["records_imported"] == len(user_pairs)
    else:
        assert "user" not in reference["sources"]
    edges = reference["edge"]
    raw = _load_raw(
        args.archive,
        {_width_key(entry["term"]) for entry in [*entries.values(), *edges] if entry["term"]},
    )
    for edge, expected in zip(cli["edge"], edges, strict=True):
        value = expected["value"]
        invalid = expected["mode"] == "invalid_input"
        status, _ = _check_request(
            edge
            | {
                "guid": value,
                "input": None if invalid else value,
                "field_value": value,
                "reason": "invalid_input" if invalid else None,
            },
            expected,
            raw,
            user_pairs,
            revisions,
        )
        _check_exit(edge["code"], status)
    registry = []
    failures = []
    for item in cli["results"]:
        expected = entries[item["guid"]]
        mode = expected["mode"]
        try:
            status, pairs = _check_request(item, expected, raw, user_pairs, revisions)
            _check_exit(item["code"], status)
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
    _check_coverage(coverage, reference["criteria"])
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
