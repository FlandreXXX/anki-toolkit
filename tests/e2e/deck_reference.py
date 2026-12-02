"""Подготовить независимые входы из CrowdAnki и локального JMdict."""

import argparse
import gzip
import json
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from hashlib import file_digest, sha256
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from xml.etree import ElementTree

_KANA = re.compile(r"[ぁ-ゖァ-ヺーゝゞヽヾ]+")
_SOUND = re.compile(r"\[sound:([^\[\]]+)\]")
_XML_LANGUAGE = "{http://www.w3.org/XML/1998/namespace}lang"


class FieldMarkup(HTMLParser):
    def __init__(self, focus_class: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.focus_class = focus_class
        self.images: list[str] = []
        self.text: list[str] = []
        self.captures: dict[str, list[str]] = defaultdict(list)
        self._active: list[tuple[str, str, list[str]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "img" and (src := attributes.get("src")):
            self.images.append(unquote(src))
        if tag in {"br", "div", "p", "li"}:
            self.text.append(" ")
        classes = (attributes.get("class") or "").split()
        if tag in {"rb", "rt"}:
            self._active.append((tag, tag, []))
        if self.focus_class and self.focus_class in classes:
            self._active.append((tag, "focus", []))

    def handle_endtag(self, tag: str) -> None:
        if self._active and self._active[-1][0] == tag:
            _, key, parts = self._active.pop()
            self.captures[key].append("".join(parts).strip())

    def handle_data(self, data: str) -> None:
        self.text.append(data)
        for _, _, parts in self._active:
            parts.append(data)


@dataclass(frozen=True)
class Note:
    guid: str
    fields: dict[str, str]
    term: str | None
    explicit: frozenset[str]
    image: str | None
    pos: str
    meaning: str
    context: str
    focus: tuple[str, ...]


@dataclass
class Candidate:
    ids: set[str] = field(default_factory=set)
    positions: set[str] = field(default_factory=set)
    glosses: set[str] = field(default_factory=set)


def _normalize_reading(value: str) -> str:
    kana = unicodedata.normalize("NFKC", value.strip())
    return "".join(chr(ord(char) - 0x60) if "ァ" <= char <= "ヶ" else char for char in kana)


def _plain(value: str) -> str:
    return " ".join(re.findall(r"\w+", value.casefold()))


def _looks_japanese(value: str) -> bool:
    return bool(value) and all(
        _KANA.fullmatch(char)
        or char in "々〆〇・"
        or unicodedata.name(char, "").startswith(
            ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")
        )
        for char in value
    )


def _markup(value: str, focus_class: str = "") -> FieldMarkup:
    markup = FieldMarkup(focus_class)
    markup.feed(value)
    markup.close()
    return markup


def read_notes(document: dict[str, Any], config: dict[str, Any]) -> list[Note]:
    mapping = config["fields"]
    media_pair = (
        re.compile(config["media_pair_pattern"]) if "media_pair_pattern" in config else None
    )
    models: dict[str, list[str]] = {}
    notes: list[Note] = []

    def collect(deck: dict[str, Any]) -> None:
        models.update(
            (model["crowdanki_uuid"], [item["name"] for item in model["flds"]])
            for model in deck["note_models"]
        )
        for source in deck["notes"]:
            fields = dict(zip(models[source["note_model_uuid"]], source["fields"], strict=True))
            if mapping["word"] not in fields:
                notes.append(Note(source["guid"], fields, None, frozenset(), None, "", "", "", ()))
                continue
            word = _markup(fields[mapping["word"]], config.get("focus_class", ""))
            accent = _markup(fields.get(mapping.get("accent"), ""))
            sounds = _SOUND.findall("".join(word.text))
            focus = tuple(item for item in word.captures["focus"] if _looks_japanese(item))
            media_terms: set[str] = set()
            media_readings: dict[str, set[str]] = defaultdict(set)
            for name in [*sounds, *accent.images]:
                stem = Path(name).stem
                match = media_pair.fullmatch(stem) if media_pair else None
                if match is not None:
                    term, reading = match["term"], _normalize_reading(match["reading"])
                    if _looks_japanese(term) and _KANA.fullmatch(reading):
                        media_terms.add(term)
                        media_readings[term].add(reading)
                elif name in sounds and _looks_japanese(stem):
                    media_terms.add(stem)
            overlapping = media_terms.intersection(focus)
            terms = overlapping or media_terms or set(focus) or set(word.captures["rb"])
            term = next(iter(terms)) if len(terms) == 1 else None
            ruby = word.captures["rt"] if word.captures["rb"] == [term] else []
            declared = [
                *media_readings.get(term or "", ()),
                *ruby,
                "".join(_markup(fields.get(mapping.get("reading"), "")).text),
            ]
            explicit = frozenset(
                reading
                for value in declared
                if _KANA.fullmatch(reading := _normalize_reading(value))
            )

            details = {
                role: " ".join(_markup(fields.get(mapping.get(role), "")).text)
                for role in ("pos", "meaning", "context")
            }

            image = accent.images[0] if len(accent.images) == 1 else None
            notes.append(
                Note(
                    source["guid"],
                    fields,
                    term,
                    explicit,
                    image,
                    details["pos"],
                    details["meaning"],
                    details["context"],
                    focus,
                )
            )
        for child in deck["children"]:
            collect(child)

    collect(document)
    if len({note.guid for note in notes}) != len(notes):
        raise ValueError("Экспорт CrowdAnki содержит повторяющиеся GUID заметок.")
    return notes


def load_jmdict(path: Path, terms: set[str]) -> dict[str, dict[str, Candidate]]:
    lexicon: dict[str, dict[str, Candidate]] = defaultdict(dict)
    with gzip.open(path, "rb") as stream:
        for _, entry in ElementTree.iterparse(stream):
            if entry.tag != "entry":
                continue
            words = {node.text for node in entry.findall("k_ele/keb") if node.text is not None}
            readings = entry.findall("r_ele")
            if not terms.intersection(words | {item.findtext("reb", "") for item in readings}):
                entry.clear()
                continue
            entry_id = entry.findtext("ent_seq", "")
            inherited_pos: set[str] = set()
            senses = []
            for sense in entry.findall("sense"):
                inherited_pos = {node.text or "" for node in sense.findall("pos")} or inherited_pos
                glosses = {
                    _plain(node.text or "")
                    for node in sense.findall("gloss")
                    if node.get(_XML_LANGUAGE) == "rus"
                } - {""}
                senses.append(
                    (
                        {node.text for node in sense.findall("stagk")},
                        {node.text for node in sense.findall("stagr")},
                        inherited_pos,
                        glosses,
                    )
                )
            for reading in readings:
                value = reading.findtext("reb", "")
                kana = _normalize_reading(value)
                if not _KANA.fullmatch(kana):
                    continue
                restrictions = {node.text for node in reading.findall("re_restr")}
                available = (
                    {value}
                    if reading.find("re_nokanji") is not None
                    else (restrictions or words) | {value}
                )
                for term in terms.intersection(available):
                    candidate = lexicon[term].setdefault(kana, Candidate())
                    candidate.ids.add(entry_id)
                    for kanji, kana_limits, positions, glosses in senses:
                        if (not kanji or term in kanji) and (
                            not kana_limits or value in kana_limits
                        ):
                            candidate.positions.update(positions)
                            candidate.glosses.update(glosses)
            entry.clear()
    return lexicon


def read_image(path: Path, name: str | None) -> str | None:
    if name is None or name != Path(name).name or not (path / name).is_file():
        return None
    result = subprocess.run(
        ["tesseract", str(path / name), "stdout", "-l", "jpn", "--psm", "7"],
        capture_output=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    if result.returncode:
        return None
    kana = _normalize_reading("".join(result.stdout.split()))
    return kana if _KANA.fullmatch(kana) else None


def resolve(
    note: Note,
    choices: dict[str, Candidate],
    pos_rules: dict[str, str],
    image_reading: str | None,
) -> tuple[str | None, str]:
    if note.term is None:
        return None, "нет однозначного написания или сопоставления полей"
    if len(note.explicit) > 1:
        return None, "явные чтения расходятся"
    if note.explicit:
        return next(iter(note.explicit)), "явное чтение в поле или имени медиа"
    if not choices:
        return None, "написание отсутствует в JMdict и явное чтение отсутствует"
    if len(choices) == 1:
        return next(iter(choices)), "единственное чтение JMdict"

    russian = f" {_plain(note.meaning)} {_plain(note.context)} "
    by_gloss = {
        reading
        for reading, candidate in choices.items()
        if any(len(gloss) >= 5 and f" {gloss} " in russian for gloss in candidate.glosses)
    }
    positions = [pattern for hint, pattern in pos_rules.items() if re.search(hint, note.pos, re.I)]
    by_pos = {
        reading
        for reading, candidate in choices.items()
        if any(re.search(pattern, label) for label in candidate.positions for pattern in positions)
    }
    by_image = {image_reading} if image_reading in choices else set()
    evidence = [options for options in (by_gloss, by_pos, by_image) if options]
    compatible = set.intersection(*evidence) if evidence else set(choices)
    if len(compatible) == 1:
        return next(iter(compatible)), "JMdict и контекст или изображение"
    if not compatible:
        return None, "смысл, часть речи или распознанное изображение расходятся"
    return None, "несколько чтений JMdict без однозначного подтверждения"


def _sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def build_reference(
    notes: list[Note], config: dict[str, Any], jmdict: Path, media: Path, *, ocr: bool
) -> dict[str, Any]:
    lexicon = load_jmdict(jmdict, {note.term for note in notes if note.term is not None})
    resolved: list[dict[str, Any]] = []
    excluded = []
    for note in notes:
        candidates = lexicon.get(note.term or "", {})
        image = (
            read_image(media, note.image)
            if ocr and not note.explicit and len(candidates) > 1
            else None
        )
        reading, reason = resolve(note, candidates, config.get("pos_rules", {}), image)
        identity = {
            "guid": note.guid,
            "field_hashes": {
                name: sha256(value.encode()).hexdigest() for name, value in note.fields.items()
            },
            "term": note.term,
            "reason": reason,
        }
        if reading is None:
            excluded.append(identity | {"candidates": sorted(candidates), "ocr": image})
        else:
            resolved.append(
                identity
                | {
                    "reading": reading,
                    "input": f"{reading}{{{note.term}}}",
                    "jmdict_ids": sorted(candidates[reading].ids) if reading in candidates else [],
                    "ocr": image,
                    "spelling_confirmed_by_focus": note.term in note.focus,
                }
            )
    return {
        "jmdict_sha256": _sha(jmdict),
        "notes": len(notes),
        "resolved_counts": dict(Counter(item["reason"] for item in resolved)),
        "excluded_counts": dict(Counter(item["reason"] for item in excluded)),
        "resolved": resolved,
        "excluded": excluded,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("deck", "config", "jmdict", "output"):
        parser.add_argument(argument, type=Path)
    parser.add_argument(
        "--ocr", action="store_true", help="Сверять неоднозначные чтения с изображениями."
    )
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding="utf-8"))
    deck = json.loads(args.deck.read_text(encoding="utf-8"))
    report = build_reference(
        read_notes(deck, config), config, args.jmdict, args.deck.parent / "media", ocr=args.ocr
    )
    report.update(deck_sha256=_sha(args.deck), config_sha256=_sha(args.config))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {key: value for key, value in report.items() if key not in {"resolved", "excluded"}},
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
