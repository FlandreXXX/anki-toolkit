"""Получить входы из назначенных полей нативно импортированной коллекции."""

import re
from html.parser import HTMLParser
from typing import Any, TypedDict

from anki_toolkit.modules.pitch_accent.reading import parse_request

_SOUND = re.compile(r"\[sound:[^\[\]]+\]")


class DeckInput(TypedDict):
    guid: str
    input: str | None
    reason: str | None


class FieldMarkup(HTMLParser):
    def __init__(self, focus_class: str) -> None:
        super().__init__(convert_charrefs=True)
        self.focus_class = focus_class
        self.full: list[str] = []
        self.focus: list[list[str]] = []
        self._span_stack: list[list[str] | None] = []
        self._ignored = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"rt", "rp", "script", "style"}:
            self._ignored += 1
        if tag in {"br", "p", "div", "li"}:
            self.full.append(" ")
        if tag == "span":
            classes = (dict(attrs).get("class") or "").split()
            focus = None
            if self.focus_class and self.focus_class in classes and not self._ignored:
                focus = []
                self.focus.append(focus)
            self._span_stack.append(focus)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"rt", "rp", "script", "style"} and self._ignored:
            self._ignored -= 1
        if tag == "span" and self._span_stack:
            self._span_stack.pop()
        if tag in {"p", "div", "li"}:
            self.full.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._ignored:
            self.full.append(data)
            for focus in self._span_stack:
                if focus is not None:
                    focus.append(data)


def extract(value: str, focus_class: str) -> tuple[str | None, str | None]:
    markup = FieldMarkup(focus_class)
    markup.feed(_SOUND.sub("", value))
    markup.close()
    # Полное выражение из поля имеет приоритет над выделенным фрагментом.
    full = "".join(markup.full).strip()
    candidates = tuple(dict.fromkeys("".join(parts).strip() for parts in markup.focus))
    for candidate in (full, *candidates) if len(candidates) == 1 else (full,):
        try:
            parse_request(candidate)
        except ValueError:
            continue
        return candidate, None
    return None, "no_input_in_field"


def read_notes(
    collection: Any, note_ids: list[int], mappings: dict[str, dict[str, str]]
) -> list[DeckInput]:
    results: list[DeckInput] = []
    for nid in note_ids:
        note = collection.get_note(nid)
        fields = dict(note.items())
        mapping = mappings.get(note.note_type()["name"])
        accent = mapping["accent"] if mapping else "Ударение"
        if fields.get(accent, ""):
            raise ValueError(f"Фикстура содержит непустое поле {accent}, GUID {note.guid}.")
        if mapping is None or mapping["word"] not in fields:
            results.append(DeckInput(guid=note.guid, input=None, reason="unmapped_note_type"))
            continue
        value, reason = extract(fields[mapping["word"]], mapping.get("focus_class", ""))
        results.append(DeckInput(guid=note.guid, input=value, reason=reason))
    results.sort(key=lambda item: item["guid"])
    if len({item["guid"] for item in results}) != len(results):
        raise ValueError("Фикстура содержит повторный GUID.")
    return results
