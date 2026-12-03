"""Получить входы из назначенных полей нативно импортированной коллекции."""

from typing import Any, NotRequired, TypedDict

from anki_toolkit.modules.pitch_accent.reading import parse_request


class DeckInput(TypedDict):
    guid: str
    input: str | None
    reason: str | None
    field_value: NotRequired[str]


def read_notes(collection: Any, note_ids: list[int], mappings: dict[str, str]) -> list[DeckInput]:
    results: list[DeckInput] = []
    for nid in note_ids:
        note = collection.get_note(nid)
        field = mappings.get(note.note_type()["name"])
        if field is None:
            results.append(DeckInput(guid=note.guid, input=None, reason="unmapped_note_type"))
            continue
        try:
            value = note[field]
        except KeyError:
            results.append(DeckInput(guid=note.guid, input=None, reason="missing_input_field"))
            continue
        try:
            parse_request(value)
        except ValueError:
            results.append(
                DeckInput(
                    guid=note.guid,
                    input=None,
                    reason="invalid_input" if value.strip() else "empty_input",
                    field_value=value,
                )
            )
        else:
            results.append(DeckInput(guid=note.guid, input=value, reason=None))
    results.sort(key=lambda item: item["guid"])
    if len({item["guid"] for item in results}) != len(results):
        raise ValueError("Фикстура содержит повторный GUID.")
    return results
