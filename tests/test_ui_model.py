from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from anki_toolkit.anki import ui_model
from anki_toolkit.anki.ui_model import UiModel
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.dictionaries.model import Operation
from anki_toolkit.dictionaries.storage import Stored
from anki_toolkit.dictionaries.user import UserEntry


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize("external", [False, True])
def test_entries_does_not_publish_snapshot_read_before_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cached: bool, external: bool
) -> None:
    model = UiModel(tmp_path)
    entry = model.service.save_user_entry("客", "きゃく", ("HL",))
    read = model.service.user_entries_snapshot
    captured, release = Event(), Event()

    def delayed_read(
        snapshot: tuple[Stored | None, tuple[UserEntry, ...]] | None = None,
    ) -> tuple[Stored | None, tuple[UserEntry, ...]]:
        metadata, items = read(snapshot)
        if items and not captured.is_set():
            captured.set()
            assert release.wait(5)
        return metadata, items

    if cached:
        assert model.entries("", 0, refresh=True)["total"] == 1
        view = ui_model.entry_view

        def delayed_view(item: UserEntry, *, compact: bool = False) -> dict:
            captured.set()
            assert release.wait(5)
            return view(item, compact=compact)

        monkeypatch.setattr(ui_model, "entry_view", delayed_view)
    else:
        monkeypatch.setattr(model.service, "user_entries_snapshot", delayed_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(model.entries, "", 0, refresh=not cached)
        try:
            assert captured.wait(5)
            if external:
                DictionaryService(tmp_path).remove_user_entry(entry)
                assert model.entries("キャク", 99, refresh=False)["entries"] == []
            else:
                model.run(
                    "removeEntry",
                    {
                        "entry": {
                            "term": entry.term,
                            "reading": entry.reading,
                            "positions": list(entry.positions),
                        }
                    },
                    Operation(),
                )
        finally:
            release.set()
        assert pending.result(timeout=5)["entries"] == []
    assert model.entries("", 0, refresh=False)["total"] == 0


def test_entries_follows_changes_from_another_service(tmp_path: Path) -> None:
    model = UiModel(tmp_path)
    external = DictionaryService(tmp_path)
    assert model.entries("", 0, refresh=False)["total"] == 0
    original = external.save_user_entry("客", "きゃく", (0,))
    assert model.entries("キャク", 99, refresh=False)["matched"] == 1
    latest = external.save_user_entry("客", "きゃく", (1,), previous=original)
    page = model.entries("客", 99, refresh=False)
    assert page["page"] == 0
    assert page["entries"][0]["entry"]["positions"] == (1,)
    external.remove_user_entry(latest)
    assert model.entries("", 0, refresh=False)["total"] == 0
    external.save_user_entry("語", "ご", (0,))
    assert model.entries("", 0, refresh=False)["total"] == 1
    external.remove("user")
    assert model.entries("", 0, refresh=False)["total"] == 0


def test_long_stored_entry_is_valid_on_all_ui_paths(tmp_path: Path) -> None:
    model = UiModel(tmp_path)
    reading = "あ" * 1025
    external = DictionaryService(tmp_path)
    external.save_user_entry("語", reading, (0,))
    external.save_user_entry("客", "きゃく", (1,))
    operation = Operation()
    page = model.entries("", 0, refresh=False)
    assert page["total"] == 2
    [item] = model.run("entries", {"query": reading, "page": 0, "refresh": False}, operation)[
        "entries"
    ]
    payload = {**item["entry"], "positions": [0]}
    assert len(model.run("entry", {"entry": payload}, operation)["morae"]) == 1025
    assert model.run("existing", {"term": "語", "reading": reading}, operation) == item
    assert len(ui_model.segmentation("ア" * 1025)["morae"]) == 1025
    with pytest.raises(ValueError):
        ui_model.segmentation("あ\0")
    changed = {**payload, "positions": [1]}
    model.run("saveEntry", {"entry": changed, "previous": payload}, operation)
    model.run("removeEntry", {"entry": changed}, operation)
    assert model.entries("", 0, refresh=False)["total"] == 1


@pytest.mark.parametrize(
    ("action", "args", "message"),
    [
        ("removeSource", {"id": "../user"}, "идентификатор"),
        ("removeSource", {"id": "\ud800"}, "символы"),
        ("priority", {"order": "user"}, "порядок"),
        ("update", {"id": "user", "replace": 1}, "режим"),
        ("install", {"id": "tatoeba-jpn", "expected": "bad"}, "версия"),
        ("entries", {"page": True, "refresh": False, "query": ""}, "страница"),
        ("removeEntry", {"entry": {}}, "написание"),
        ("saveEntry", {"entry": {"term": "語", "reading": "ご", "positions": [True]}}, "позицию"),
    ],
)
def test_invalid_bridge_arguments_preserve_entries(
    tmp_path: Path, action: str, args: dict[str, object], message: str
) -> None:
    model = UiModel(tmp_path)
    saved = model.service.save_user_entry("語", "ご", (0,))
    operation = Operation()
    with pytest.raises(ValueError, match=message):
        model.run(action, args, operation)
    assert DictionaryService(tmp_path).user_entries() == (saved,)
    assert (
        model.run("existing", {"term": "語", "reading": "ゴ"}, operation)["entry"]["term"] == "語"
    )


def test_frequency_query_accepts_exact_sublemma(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from contextlib import contextmanager
    from dataclasses import dataclass

    from anki_toolkit.anki import morphology

    @dataclass
    class Result:
        status: str

    seen = []

    class Analyzer:
        def analyze(self, request):
            seen.append(request)
            return Result("complete")

    @contextmanager
    def series(_service, _operation):
        yield Analyzer()

    monkeypatch.setattr(morphology, "series", series)
    model = UiModel(tmp_path)
    result = model.run("frequency", {"text": "記憶", "exact_sublemma": True}, Operation())
    assert result == {"status": "complete"}
    assert [(request.exact_sublemma, request.lemma) for request in seen] == [(True, None)]
    result = model.run("frequency", {"text": "記憶", "lemma": "記憶"}, Operation())
    assert result == {"status": "complete"}
    assert (seen[-1].exact_sublemma, seen[-1].lemma) == (False, "記憶")
    with pytest.raises(ValueError):
        model.run("frequency", {"text": "記憶", "unknown": True}, Operation())
