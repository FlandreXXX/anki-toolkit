from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from anki_toolkit.anki import ui_model
from anki_toolkit.anki.ui_model import UiModel
from anki_toolkit.dictionaries.model import Operation
from anki_toolkit.dictionaries.user import UserEntry


@pytest.mark.parametrize("cached", [False, True])
def test_entries_does_not_publish_snapshot_read_before_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cached: bool
) -> None:
    model = UiModel(tmp_path)
    entry = model.service.save_user_entry("客", "きゃく", ("HL",))
    read = model.service.user_entries
    captured, release = Event(), Event()

    def delayed_read() -> tuple[UserEntry, ...]:
        items = read()
        if items:
            captured.set()
            assert release.wait(5)
        return items

    if cached:
        assert model.entries("", 0, refresh=True)["total"] == 1
        view = ui_model.entry_view

        def delayed_view(item: UserEntry, *, compact: bool = False) -> dict:
            captured.set()
            assert release.wait(5)
            return view(item, compact=compact)

        monkeypatch.setattr(ui_model, "entry_view", delayed_view)
    else:
        monkeypatch.setattr(model.service, "user_entries", delayed_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(model.entries, "", 0, refresh=not cached)
        try:
            assert captured.wait(5)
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
