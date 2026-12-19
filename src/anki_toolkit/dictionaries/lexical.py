"""Структура лексических статей и факты для заданного написания."""

from dataclasses import dataclass
from typing import Literal, NotRequired, TypedDict

from anki_toolkit.core.text import term_key


class Spelling(TypedDict):
    text: str
    priorities: list[str]
    info: list[str]


class Reading(TypedDict):
    text: str
    only_kana: bool
    spellings: list[str]
    priorities: list[str]
    info: list[str]


class Gloss(TypedDict):
    text: str
    language: Literal["eng", "jpn"]
    type: str | None


class Qualifiers(TypedDict):
    fields: list[str]
    notes: list[str]
    references: list[str]
    antonyms: list[str]


class Sense(TypedDict):
    spellings: list[str]
    readings: list[str]
    misc: list[str]
    dialect: list[str]
    pos: list[str]
    glosses: list[Gloss]
    qualifiers: NotRequired[Qualifiers]


class LexicalEntry(TypedDict):
    id: str
    spellings: list[Spelling]
    readings: list[Reading]
    senses: list[Sense]


@dataclass(frozen=True, slots=True)
class ReadingFacts:
    source_id: str
    revision: str
    reading: str
    entry_id: str | None = None
    spelling_priorities: tuple[str, ...] = ()
    spelling_info: tuple[str, ...] = ()
    reading_priorities: tuple[str, ...] = ()
    reading_info: tuple[str, ...] = ()
    senses: tuple[tuple[int, Sense], ...] = ()
    origin: Literal["lexical", "pitch", "user"] = "lexical"


@dataclass(frozen=True, slots=True)
class ReadingLookup:
    status: Literal["found", "not_found", "no_dictionary"]
    readings: tuple[ReadingFacts, ...] = ()


def spelling_keys(entry: LexicalEntry) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(term_key(form["text"]) for form in (*entry["spellings"], *entry["readings"]))
    )


def _effective_senses(entry: LexicalEntry) -> list[Sense]:
    effective_senses: list[Sense] = []
    pos: list[str] = []
    for sense in entry["senses"]:
        # JMdict переносит POS предыдущего значения, если новое значение его не задаёт.
        pos = sense["pos"] or pos
        effective = sense.copy()
        effective["pos"] = pos
        effective_senses.append(effective)
    return effective_senses


def _applicable_senses(
    senses: list[Sense], spelling: str, reading: str
) -> tuple[tuple[int, Sense], ...]:
    return tuple(
        (index, sense)
        for index, sense in enumerate(senses)
        if (not sense["spellings"] or spelling in sense["spellings"])
        and (not sense["readings"] or reading in sense["readings"])
    )


def facts(term: str, entry: LexicalEntry, source_id: str, revision: str) -> list[ReadingFacts]:
    result: list[ReadingFacts] = []
    effective_senses = _effective_senses(entry)
    for form in entry["readings"]:
        reading = form["text"]
        kana_match = term_key(reading) == term
        applicable = [
            spelling
            for spelling in entry["spellings"]
            if not form["only_kana"]
            and (kana_match or term_key(spelling["text"]) == term)
            and (not form["spellings"] or spelling["text"] in form["spellings"])
        ]
        if kana_match and not applicable:
            applicable.append(Spelling(text="", priorities=[], info=[]))
        for spelling in applicable:
            senses = _applicable_senses(effective_senses, spelling["text"], reading)
            if not senses and entry["senses"]:
                continue
            result.append(
                ReadingFacts(
                    source_id,
                    revision,
                    reading,
                    entry["id"],
                    tuple(spelling["priorities"]),
                    tuple(spelling["info"]),
                    tuple(form["priorities"]),
                    tuple(form["info"]),
                    senses,
                )
            )
    return result
