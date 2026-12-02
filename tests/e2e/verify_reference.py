"""Сверить результаты Anki с сырыми рядами Kanjium и независимыми эталонами."""

import argparse
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any
from zipfile import ZipFile


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _reading_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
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
                normalized = unicodedata.normalize("NFC", term)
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("archive", "first", "restart", "cli", "output"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    first, restart, cli = map(_read, (args.first, args.restart, args.cli))
    assert first["ok"] and restart["ok"]
    assert first["pid"] != restart["pid"]
    for key in ("startup_state", "media_hash", "storage_hashes", "results", "edge"):
        assert first[key] == restart[key], key
    assert cli in first["edge"], "CLI и Anki дали различные результаты одной пары."
    reports = [item["analysis"] for item in first["results"]]
    raws = _load_raw(args.archive, {item["normalized_term"] for item in reports if item["term"]})
    checked = 0
    cases: dict[str, Any] = {}
    classified = 0
    for report in reports:
        if report["status"] not in {"found", "invalid_accent", "not_found", "reading_mismatch"}:
            continue
        readings = raws.get(report["normalized_term"], {})
        variants = readings.get(_reading_key(report["display_reading"]), [])
        assert variants == [item["match"]["pitch"] for item in report["variants"]], report["input"]
        if not variants:
            assert report["status"] == ("reading_mismatch" if readings else "not_found")
        else:
            assert report["status"] in {"found", "invalid_accent"}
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
    assert all(
        name in cases for name in ("без падения", "падение на границе", "одна мора", "ёон")
    ), sorted(cases)
    summary = {
        "dictionary_checked": classified,
        "standard_contours_checked": checked,
        "cases": cases,
    }
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Сверено со словарём: {classified}. Сверено стандартных контуров: {checked}.")


if __name__ == "__main__":
    main()
