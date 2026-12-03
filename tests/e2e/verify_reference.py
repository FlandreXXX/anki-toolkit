"""Сверить результаты Anki с сырыми рядами Kanjium и независимыми эталонами."""

import argparse
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile

if __package__:
    from .user_reference import load as load_users
else:
    from user_reference import load as load_users


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _width_key(text: str) -> str:
    wide = re.sub(r"[\uff61-\uff9f]+", lambda match: unicodedata.normalize("NFKC", match[0]), text)
    return unicodedata.normalize("NFC", wide)


def _reading_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", _width_key(text))
    hira = "".join(
        chr(ord(char) - 96) if "ァ" <= char <= "ヶ" or char in "ヽヾ" else char
        for char in decomposed
    )
    return unicodedata.normalize("NFC", hira)


def _load_raw(path: Path, terms: set[str]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    source: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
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


_STANDARD_MORA = re.compile(r"[きぎしじちぢにひびぴみり][ゃゅょ]|[あ-ろわ-んー]")


def _check_standard_sample(report: dict[str, Any]) -> dict[str, Any] | None:
    reading = report["display_reading"]
    if reading is None:
        return None
    oracle_morae = _STANDARD_MORA.findall(reading)
    if "".join(oracle_morae) != reading or set(reading).intersection("ぁぃぅぇぉゎ"):
        return None
    contour = report["variants"][report["selected"]]["contour"]
    position = report["variants"][report["selected"]]["match"]["pitch"]["position"]
    if type(position) is not int:
        return None
    span = len(oracle_morae)
    assert 0 <= position <= span
    if position == 0:
        tones = "L" + "H" * span
    elif position == 1:
        tones = "H" + "L" * span
    else:
        tones = "L" + "H" * (position - 1) + "L" * (span + 1 - position)
    assert [item["text"] for item in report["morae"]] == oracle_morae, report["input"]
    assert "".join(contour["tones"]) + contour["following_tone"] == tones, report["input"]
    assert contour["downsteps"] == ([position] if position else []), report["input"]
    assert contour["word_final_drop"] == (position == span), report["input"]
    return {"morae": oracle_morae, "position": position, "tones_with_boundary": tones}


def _check_contour(variant: dict[str, Any], count: int) -> None:
    position = variant["match"]["pitch"]["position"]
    if isinstance(position, str):
        complete = position if len(position) in (count, count + 1) else ""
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
        assert contour is None and variant["diagnostic"] is not None
        return
    expected_next = complete[count:] or None
    expected_steps = [i for i in range(1, len(complete)) if complete[i - 1 : i + 1] == "HL"]
    assert "".join(contour["tones"]) == complete[:count]
    assert contour["following_tone"] == expected_next
    assert contour["downsteps"] == expected_steps
    assert contour["word_final_drop"] == (count in expected_steps if expected_next else None)


def _check_jmdict_examples(edge: list[dict[str, Any]], *, external_only: bool = True) -> None:
    examples = {item["input"]: item for item in edge}
    for value, (reason, readings) in {
        "{地震}": ("common_over_limited", ["じしん"]),
        "{事故}": ("common_over_limited", ["じこ"]),
        "{髪形}": ("common_over_limited", ["かみがた"]),
        "{旅}": ("common_over_limited", ["たび"]),
        "{県}": ("common_over_limited", ["けん"]),
        "{腕}": ("common_over_limited", ["うで"]),
        "{蕎麦}": ("common_over_limited", ["そば"]),
        "{電子レンジ}": ("ordinary_over_search", ["でんしレンジ"]),
        "{昨夜}": ("same_senses", ["ゆうべ", "さくや"]),
        "{工場}": ("same_senses", ["こうじょう", "こうば"]),
        "{毎月}": ("same_senses", ["まいつき", "まいげつ"]),
        "{見物}": ("ambiguous", []),
        "{生}": ("ambiguous", []),
        "{能力}": ("ambiguous", []),
        "{立場}": ("ambiguous", []),
        "{辞典}": ("ambiguous", []),
        "*{事故}": ("all", ["じこ", "ことゆえ"]),
        "こうじょう,こうば{工場}": ("explicit", ["こうじょう", "こうば"]),
    }.items():
        assert value in examples, f"Отсутствует контрольный запрос {value}."
        if external_only:
            result = examples[value]
            assert result["reason"] == reason, value
            assert [item["reading"] for item in result["analyses"]] == readings, value
    for value in ("工場", "{}", "留学生が{増える}。"):
        assert value in examples, f"Отсутствует контрольный запрос {value}."
        assert examples[value]["status"] == "invalid_input", value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("archive", "first", "restart", "configuration", "cli", "output"):
        parser.add_argument(argument, type=Path)
    parser.add_argument("--expected-inputs", required=True, type=Path)
    parser.add_argument("--mode", choices=("auto", "explicit", "final"), default="auto")
    parser.add_argument("--user-entries", type=Path)
    args = parser.parse_args()
    assert (args.mode == "final") == (args.user_entries is not None)
    user_pairs = {}
    if args.user_entries:
        for record in load_users(args.user_entries):
            pair = (
                _width_key(record["term"].strip(" \u3000")),
                _reading_key(record["reading"].strip(" \u3000")),
            )
            assert pair not in user_pairs, pair
            user_pairs[pair] = record["positions"]
    first, restart, configuration, cli = map(
        _read, (args.first, args.restart, args.configuration, args.cli)
    )
    assert first["ok"] and restart["ok"] and configuration["ok"]
    assert all(
        configuration[check]
        for check in (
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
    assert first["pid"] != restart["pid"]
    for key in ("startup_state", "media_hash", "storage_hashes", "results", "edge"):
        assert first[key] == restart[key], key
    for key in ("apkg_sha256", "wheel_sha256", "product"):
        assert first[key] == cli[key] == restart[key], key
    expected = [{k: v for k, v in entry.items() if k != "code"} for entry in cli["results"]]
    assert first["results"] == expected, "CLI и Anki дали разные результаты для колоды."
    assert first["edge"] == [item["analysis"] for item in cli["edge"]]
    _check_jmdict_examples(first["edge"], external_only=args.mode != "final")
    assert all(
        item["code"]
        == (
            0
            if item["analysis"]["status"] in {"found", "partial"}
            else 3
            if item["analysis"]["status"]
            in {"not_found", "reading_mismatch", "reading_not_found", "no_accent"}
            else 4
            if item["analysis"]["status"] in {"no_reading_dictionary", "no_accent_dictionary"}
            else 5
        )
        for item in cli["results"]
        if item["analysis"] is not None
    )
    registry = [
        item | {"category": item["analysis"]["status"] if item["analysis"] else item["reason"]}
        for item in first["results"]
    ]
    assert len(registry) == first["notes"] == first["cards"] == 976
    assert len({item["guid"] for item in registry}) == first["notes"]
    expected_inputs = _read(args.expected_inputs)
    assert {item["guid"] for item in registry} == set(expected_inputs)
    input_differences = []
    for item in registry:
        expected_input = expected_inputs[item["guid"]]
        if (
            item["input"] != expected_input
            or item["analysis"] is None
            or (args.mode == "auto" and item["analysis"].get("mode") != "auto")
        ):
            input_differences.append(
                {"guid": item["guid"], "expected": expected_input, "observed": item["input"]}
            )
    categories = Counter(item["category"] for item in registry)
    assert not categories["dictionary_error"]
    automatic: Counter[str] = Counter()
    reports = []
    for item in registry:
        analysis = item["analysis"]
        if analysis is None:
            continue
        if analysis["schema_version"] == 2:
            readings = analysis["analyses"]
            if readings and analysis["mode"] == "auto":
                automatic["single" if len(readings) == 1 else "multiple"] += 1
            reports.extend(readings)
        else:
            automatic["explicit_in_field"] += 1
            reports.append(analysis)
    reading_statuses = Counter(item["status"] for item in reports)
    assert all(
        not item["diagnostic"] or item["diagnostic"]["dictionary_kind"] is None for item in reports
    )
    raws = _load_raw(args.archive, {item["normalized_term"] for item in reports if item["term"]})
    revisions = {
        item["source"]["id"]: item["archive"]["index"]["revision"]
        for item in first["installations"]
    }
    checked = 0
    cases: dict[str, Any] = {}
    classified = 0
    for report in reports:
        if report["status"] not in {"found", "invalid_accent", "not_found", "reading_mismatch"}:
            continue
        readings = raws.get(report["normalized_term"], {})
        reading = _reading_key(report["display_reading"])
        variants = readings.get(reading, [])
        positions = user_pairs.get((report["normalized_term"], reading), [])
        actual = [
            (item["match"]["source_id"], item["match"]["pitch"]) for item in report["variants"]
        ]
        assert actual == [("user", {"position": position}) for position in positions] + [
            ("kanjium", variant) for variant in variants
        ], report["input"]
        if not actual:
            assert report["status"] == ("reading_mismatch" if readings else "not_found")
        else:
            assert report["status"] in {"found", "invalid_accent"}
        for variant in report["variants"]:
            match = variant["match"]
            assert match["revision"] == revisions[match["source_id"]], report["input"]
            _check_contour(variant, len(report["morae"]))
        classified += 1
        if report["status"] != "found":
            cases.setdefault(report["status"], {"input": report["input"], "raw_variants": variants})
            continue
        oracle = _check_standard_sample(report)
        if oracle is None:
            continue
        checked += 1
        position, count = oracle["position"], len(oracle["morae"])
        criteria = {
            "без падения": position == 0,
            "падение на границе": position == count,
            "одна мора": count == 1,
            "ёон": any(len(item) == 2 for item in oracle["morae"]),
            "несколько вариантов": len(variants) > 1,
            "внутреннее падение": 1 < position < count,
        }
        for name, qualifies in criteria.items():
            if qualifies:
                cases.setdefault(
                    name, {"input": report["input"], **oracle, "raw_variants": variants}
                )
    summary = {
        "mode": args.mode,
        "notes": first["notes"],
        "cards": first["cards"],
        "input_differences": input_differences,
        "note_statuses": dict(categories),
        "reading_statuses": dict(reading_statuses),
        "selected_modes": dict(automatic),
        "readings": len(reports),
        "accent_coverage": {
            "full": categories["found"],
            "partial": categories["partial"],
            "any": categories["found"] + categories["partial"],
            "all_notes": first["notes"],
            "resolved_notes": sum(automatic.values()),
            "found_readings": reading_statuses["found"],
            "all_readings": len(reports),
        },
        "apkg_sha256": first["apkg_sha256"],
        "wheel_sha256": first["wheel_sha256"],
        "product": first["product"],
        "anki": first["anki"],
        "dictionaries": first["installations"],
        "configuration": configuration,
        "stress": {
            phase: item["stress"] for phase, item in (("import", first), ("restart", restart))
        },
        "dictionary_checked": classified,
        "standard_contours_checked": checked,
        "cases": cases,
    }
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    args.output.with_name("guid-registry.json").write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    assert not input_differences, f"Расходятся входы {len(input_differences)} заметок."
    assert all(
        name in cases for name in ("без падения", "падение на границе", "одна мора", "ёон")
    ), sorted(cases)
    print(f"Сверено со словарём: {classified}. Сверено стандартных контуров: {checked}.")


if __name__ == "__main__":
    main()
