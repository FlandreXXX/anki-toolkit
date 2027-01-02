"""Сканирование и безопасный экспорт с настоящей очередью и изолированным кэшем."""

import errno
import logging
import re
import sqlite3
from copy import deepcopy
from dataclasses import asdict
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from anki_toolkit.anki import audio_batch as bulk
from anki_toolkit.anki.localization import localize
from anki_toolkit.audio import cache, dsp, generation, runtime, speech
from anki_toolkit.audio.generation import Recording
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.core.config import Config
from anki_toolkit.dictionaries import DictionaryError
from anki_toolkit.dictionaries.model import Operation


class Note(dict):
    mid = 1

    def __init__(self):
        super().__init__(
            Ударение="まゆげ{眉毛}",
            Кнопка="[文。]",
            Текст="<b>眉毛 まゆげ{眉毛}_audio</b> [文。]_audio [sound:a.mp3]",
        )
        self.templates = [
            dict(
                ord=0,
                qfmt="{{Ударение}} {{audio:Ударение}} {{audio:Кнопка}}",
                afmt="{{FrontSide}} {{Текст}}",
            ),
            dict(ord=1, qfmt="другая сторона", afmt=""),
        ]

    @property
    def fields(self):
        return list(self.values())

    def note_type(self):
        return {"type": 0, "tmpls": self.templates}


class Context:
    def __init__(self, note, card, model, template, fill):
        self.note = lambda: note
        self.card = lambda: card
        self._template = template

    def _partially_render(self):
        def render(key):
            return re.sub(r"{{([^{}]+)}}", lambda m: self.note().get(m[1], ""), self._template[key])

        return SimpleNamespace(qnodes=[render("qfmt")], anodes=[render("afmt")])

    def col(self):
        return SimpleNamespace(_backend=SimpleNamespace(extract_av_tags=_extract_av_tags))


def _extract_av_tags(text: str, question_side: bool = True):
    side = "q" if question_side else "a"
    index = 0

    def replace(_match):
        nonlocal index
        marker = f"[anki:play:{side}:{index}]"
        index += 1
        return marker

    return SimpleNamespace(text=re.sub(r"\[sound:[^\]]+\]", replace, text))


@pytest.fixture
def collection(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "root", lambda: tmp_path / "runtime")
    module = SimpleNamespace(TemplateRenderContext=SimpleNamespace(from_card_layout=Context))
    monkeypatch.setattr(bulk, "import_module", lambda _: module)
    col = Mock()
    col._backend = SimpleNamespace(extract_av_tags=_extract_av_tags)
    col.decks.all_names_and_ids.return_value = [
        SimpleNamespace(id=1, name="Колода"),
        SimpleNamespace(id=2, name="Колода::Дети"),
        SimpleNamespace(id=3, name="Колода2"),
    ]
    db = sqlite3.connect(tmp_path / "cards.sqlite")
    db.execute(
        "CREATE TABLE cards (nid INTEGER, id INTEGER, ord INTEGER, did INTEGER, odid INTEGER)"
    )

    def set_cards(rows):
        db.execute("DELETE FROM cards")
        db.executemany("INSERT INTO cards VALUES (?, ?, ?, ?, ?)", rows)
        db.commit()

    set_cards([(5, 7, 0, 2, 0)])
    col.set_cards = set_cards
    col.db.all.side_effect = lambda sql, *args: db.execute(sql, args).fetchall()
    col.get_note.return_value = Note()
    col.get_card.return_value = SimpleNamespace(ord=0)
    col.media.dir.return_value = str(tmp_path)

    def write(name, data):
        (tmp_path / name).write_bytes(data)
        return name

    col.media.write_data.side_effect = write
    yield col
    db.close()


@pytest.fixture
def prepare(monkeypatch, collection):
    config = Config.from_mapping(
        {
            "audio": {
                "enabled": False,
                "endpoint": "http://127.0.0.1:10101",
                "profiles": {
                    "a": {"style_id": 1, "format": "wav"},
                    "b": {"style_id": 2, "format": "mp3"},
                },
                "word_profile": "a",
                "sentence_profile": "b",
            }
        }
    )

    def plan(config, pronunciation, profile, **kwargs):
        voice = dict(model="voice", version="1", speaker="s", style={"id": profile.style_id})
        return speech.Prepared(config.audio.endpoint, "1", voice, pronunciation, {}, profile, 10)

    def process(self, data, profile, bins, **kwargs):
        track = dsp.Track("wav", 44100, 1, 0.2, -19, -2, [])
        return data, dsp.Processing(track, track, profile, 0, None, 1)

    monkeypatch.setattr(speech, "prepare", plan)
    monkeypatch.setattr(
        speech, "synthesize", Mock(side_effect=lambda p, **kw: p.pronunciation.text.encode())
    )
    monkeypatch.setattr(dsp.Processor, "process", process)

    def run(action="scan", token="", replace=False, stop=False, mode="all"):
        cancel = Event()

        def progress(event):
            if stop and event.phase == "fill":
                cancel.set()

        work = bulk.Work(collection, config, "1", mode, replace, action, token, cancel)
        return work.run(Operation(progress, cancel.is_set), lambda f, *a: f(*a))

    return run


def test_scan_decks_templates_and_visibility(collection):
    note = collection.get_note.return_value
    note["Скрыто"] = "{雨}_audio"
    note.templates[0]["qfmt"] += '<i title="{{Скрыто}}"></i><script>{{Скрыто}}</script>'
    note.templates[1]["afmt"] = "{{Скрыто}}"
    collection.set_cards([(5, 7, 0, 2, 0), (5, 8, 1, 3, 0)])

    def scan(deck, mode="all"):
        return bulk.scan(collection, deck, mode, Operation())

    assert len(scan("1", "word")[5].sites) == 2
    assert len(scan("2", "sentence")[5].sites) == 2
    assert len(scan("")[5].sites) == 5
    assert len(scan("3")[5].sites) == 1
    assert not any(s.safe for s in scan("1")[5].sites)
    with pytest.raises(ValueError, match="сканирование"):
        scan("4")
    note["Скрыто"] = "[sound:a.mp3]"
    assert scan("3") == {}


def test_export_reuse_and_links(prepare, collection, tmp_path):
    note = collection.get_note.return_value
    before = deepcopy(note)
    plan = prepare()
    assert (plan.found, plan.unique, plan.missing) == (4, 2, 2)
    assert prepare("preview").files == 0
    assert prepare("generate", plan.token).generated == 2
    assert prepare().ready == 2
    assert note == before
    preview = prepare("preview")
    assert prepare("export", preview.token).copied == 2
    assert note == before
    assert prepare("preview").existing == 2
    foreign = next(tmp_path.glob("*.wav"))
    foreign.write_bytes(b"other")
    preview = prepare("preview", replace=True)
    assert (preview.files, preview.existing, preview.ambiguous, preview.notes) == (2, 1, 1, 1)
    done = prepare("export", preview.token, True)
    assert done.changed == 1
    assert foreign.read_bytes() == b"other"
    assert note["Ударение"] == before["Ударение"]
    assert re.fullmatch(r"\[sound:atk-[a-f0-9]+\.mp3\]", note["Кнопка"])
    assert note["Текст"].startswith("<b>眉毛 [sound:")
    assert note["Текст"].endswith("-1.wav]</b> " + note["Кнопка"] + " [sound:a.mp3]")
    assert note.templates == before.templates
    collection.update_notes.assert_called_once_with([note])
    cache.maintain(0, clear=True)
    assert len(list(tmp_path.glob("atk-*"))) == 3
    assert prepare().missing == 1


def test_cancel_resume_and_stale(prepare, collection):
    plan = prepare()
    stopped = prepare("generate", plan.token, stop=True)
    assert stopped.cancelled
    assert stopped.generated == 1
    with pytest.raises(ValueError, match="сканирование"):
        prepare("generate", plan.token)
    plan = prepare()
    assert (plan.ready, plan.missing) == (1, 1)
    assert prepare("generate", plan.token).generated == 1
    preview = prepare("preview", replace=True)
    result = prepare("export", preview.token, True, True)
    assert result.cancelled
    assert result.copied == 1
    collection.update_notes.assert_not_called()
    preview = prepare("preview", replace=True)
    collection.get_note.return_value["Текст"] = "правка"
    with pytest.raises(ValueError, match="сканирование"):
        prepare("export", preview.token, True)


@pytest.mark.parametrize("kind,count", [("input", 2), ("unavailable", 1)])
def test_generation_failures(prepare, monkeypatch, kind, count):
    synth = Mock(side_effect=AudioError(kind, "Ошибка синтеза"))
    monkeypatch.setattr(speech, "synthesize", synth)
    result = prepare("generate", prepare().token)
    assert result.errors == synth.call_count == count
    assert result.error == {"kind": f"audio.{kind}", "message": "Ошибка синтеза"}


def test_invalid_profile_and_stale_write(collection):
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", False, "scan", "", Event())
    result = work.run(Operation(), lambda f, *a: f(*a))
    assert result.skipped == 2
    assert result.error is not None
    assert result.error["message"]
    sources = bulk.scan(collection, "1", "all", Operation())
    links = {s.request: "ok.wav" for s in sources[5].sites}
    collection.get_note.return_value["Текст"] = "новый текст"
    with pytest.raises(ValueError, match="сканирование"):
        bulk._write(collection, "1", sources, links, result, Event())
    collection.set_cards([])
    with pytest.raises(ValueError, match="сканирование"):
        bulk._write(collection, "1", sources, links, result, Event())
    collection.update_notes.assert_not_called()


def test_missing_media_prevents_links(prepare, collection):
    prepare("generate", prepare().token)
    plan = prepare("preview", replace=True)
    collection.media.write_data.side_effect = OSError(errno.ENOSPC, "Нет места")
    result = prepare("export", plan.token, True)
    assert result.errors == 1
    assert result.error == {"kind": "audio.space", "message": "Недостаточно места на диске."}
    assert not result.changed
    collection.update_notes.assert_not_called()


def test_filtered_unsafe_and_invalid_slots(collection):
    note = collection.get_note.return_value
    note.templates[0]["afmt"] = "{{Текст}} <a title='{{Текст}}'>слово</a>"
    sites = bulk.scan(collection, "1", "all", Operation())[5].sites
    assert {s.name for s in sites if s.safe} == {"Кнопка"}
    note.templates[0]["afmt"] = "{{Текст}}" * 17
    assert not bulk.scan(collection, "1", "all", Operation())


def test_scan_pages_only_scoped_decks(collection):
    count = 2 * bulk.SCAN_PAGE + 5
    collection.set_cards(
        [(nid, 1000 + nid, 0, 2, 0) for nid in range(1, count + 1)] + [(count + 1, 9000, 0, 3, 0)]
    )
    sources = bulk.scan(collection, "1", "all", Operation())
    assert len(sources) == count
    assert count + 1 not in sources
    assert collection.get_note.call_count == count


def test_scan_shares_scope_between_sources(collection):
    collection.set_cards([(5, 7, 0, 2, 0), (6, 8, 0, 2, 0)])
    sources = bulk.scan(collection, "1", "all", Operation())
    assert len(sources) == 2
    assert sources[5].scope == (1, 2)
    assert sources[5].scope is sources[6].scope


def test_scan_cancels_between_pages(collection):
    collection.set_cards([(nid, 1000 + nid, 0, 2, 0) for nid in range(1, 2 * bulk.SCAN_PAGE + 1)])
    cancel = Event()
    reports = []

    def progress(event):
        reports.append(event.completed)
        cancel.set()

    with pytest.raises(DictionaryError):
        bulk.scan(collection, "1", "all", Operation(progress, cancel.is_set))
    assert reports == [bulk.SCAN_PAGE]
    assert collection.get_note.call_count == bulk.SCAN_PAGE


def test_scan_keeps_independent_field_limits(collection):
    note = collection.get_note.return_value
    note["А"] = " ".join(f"[文{i}。]_audio" for i in range(10))
    note["Б"] = " ".join(f"[話{i}。]_audio" for i in range(10))
    note.templates[0]["qfmt"] = "{{А}}"
    note.templates[0]["afmt"] = "{{Б}}"
    sites = bulk.scan(collection, "1", "all", Operation())[5].sites
    assert len(sites) == 20
    note.templates[0]["qfmt"] = "{{А}} {{Б}}"
    note.templates[0]["afmt"] = ""
    sites = bulk.scan(collection, "1", "all", Operation())[5].sites
    assert len(sites) == 20


def test_copy_uses_actual_media_name_on_conflict(collection, tmp_path):
    data = b"our-audio"
    source = tmp_path / "source.wav"
    source.write_bytes(data)
    planned = bulk._stem(data) + ".wav"
    (tmp_path / planned).write_bytes(b"foreign")

    def write(desired, payload):
        name = desired
        index = 1
        while (tmp_path / name).exists():
            name = desired.removesuffix(".wav") + f"-{index}.wav"
            index += 1
        (tmp_path / name).write_bytes(payload)
        return name

    collection.media.write_data.side_effect = write
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", True, "export", "", Event())
    recording = Recording(source, "key", "source", "source", {}, {}, {})
    names = work._copy({planned: recording}, Operation(), lambda fn, *args: fn(*args))
    assert names == {planned: planned.removesuffix(".wav") + "-1.wav"}
    assert (tmp_path / planned).read_bytes() == b"foreign"
    assert (tmp_path / names[planned]).read_bytes() == data


def test_media_reuses_saved_copy_after_conflict_removed(prepare, collection, tmp_path):
    plan = prepare()
    prepare("generate", plan.token)
    preview = prepare("preview")
    prepare("export", preview.token)
    first = sorted(tmp_path.glob("atk-*"))[0]
    saved = first.with_name(first.stem + "-1" + first.suffix)
    first.rename(saved)
    first.write_bytes(b"foreign")
    first.unlink()
    again = prepare("preview")
    assert (again.files, again.existing) == (2, 2)
    prepare("export", again.token)
    assert len(list(tmp_path.glob("atk-*"))) == 2


def test_copy_rejects_symlink_media(collection, tmp_path):
    data = b"our-audio"
    source = tmp_path / "source.wav"
    source.write_bytes(data)
    recording = Recording(source, "key", "source", "source", {}, {}, {})
    planned = bulk._stem(data) + ".wav"
    target = tmp_path / "target.wav"
    target.write_bytes(data)
    link = tmp_path / planned
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Символические ссылки недоступны")

    def write(desired, payload):
        name = desired
        index = 1
        while (tmp_path / name).exists() or (tmp_path / name).is_symlink():
            name = desired.removesuffix(".wav") + f"-{index}.wav"
            index += 1
        (tmp_path / name).write_bytes(payload)
        return name

    collection.media.write_data.side_effect = write
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", False, "export", "", Event())
    names = work._copy({planned: recording}, Operation(), lambda fn, *args: fn(*args))
    assert names == {planned: planned.removesuffix(".wav") + "-1.wav"}
    assert link.is_symlink()
    assert target.read_bytes() == data
    assert (tmp_path / names[planned]).read_bytes() == data
    assert not (tmp_path / names[planned]).is_symlink()
    collection.media.write_data.side_effect = None
    collection.media.write_data.return_value = planned
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", False, "export", "", Event())
    assert work._copy({planned: recording}, Operation(), lambda fn, *args: fn(*args)) == {}
    assert work.result.error == {
        "kind": "audio.confirm",
        "message": "Не удалось подтвердить запись медиафайла.",
    }


def test_native_av_construct_forbids_field_replacement(collection):
    note = collection.get_note.return_value
    note.clear()
    note.update({"Текст": "まゆげ{眉毛}_audio"})
    note.templates = [dict(ord=0, qfmt="{{Текст}}", afmt="[sound:{{Текст}}]")]
    sites = bulk.scan(collection, "1", "all", Operation())[5].sites
    assert len(sites) == 1
    assert (sites[0].name, sites[0].request.text, sites[0].safe) == (
        "Текст",
        "まゆげ{眉毛}",
        False,
    )
    note.templates[0]["qfmt"] = "[sound:{{Текст}}]"
    note.templates[0]["afmt"] = ""
    assert not bulk.scan(collection, "1", "all", Operation())


def test_write_rechecks_deck_hierarchy(collection):
    sources = bulk.scan(collection, "1", "all", Operation())
    links = {s.request: "ok.wav" for s in sources[5].sites}
    result = bulk.Result()
    collection.decks.all_names_and_ids.return_value = [
        SimpleNamespace(id=1, name="Колода"),
        SimpleNamespace(id=2, name="Колода2::Дети"),
        SimpleNamespace(id=3, name="Колода2"),
    ]
    with pytest.raises(ValueError, match="сканирование"):
        bulk._write(collection, "1", sources, links, result, Event())
    collection.update_notes.assert_not_called()


def test_token_detects_deck_hierarchy_change(prepare, collection):
    preview = prepare("preview")
    collection.decks.all_names_and_ids.return_value = [
        SimpleNamespace(id=1, name="Колода"),
        SimpleNamespace(id=2, name="Колода2::Дети"),
        SimpleNamespace(id=3, name="Колода2"),
    ]
    with pytest.raises(ValueError, match="сканирование"):
        prepare("export", preview.token, True)


def test_scan_serializes_collection_reads(collection):
    calls = []

    def run(fn, *args):
        calls.append(getattr(fn, "__name__", str(fn)))
        return fn(*args)

    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", False, "preview", "", Event())
    work.run(Operation(), run)
    assert "_decks" in calls
    assert "_media_dir" not in calls
    assert "_count_scoped" in calls
    assert "_read_page" in calls


def test_plan_media_serializes_directory_read(collection, tmp_path):
    folder = tmp_path / "media"
    folder.mkdir()
    source = tmp_path / "recording.wav"
    source.write_bytes(b"recording")
    recording = Recording(source, "key", "source", "source", {}, {}, {})
    collection.media.dir.return_value = str(folder)
    calls = []

    def run(fn, *args):
        calls.append(getattr(fn, "__name__", str(fn)))
        return fn(*args)

    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", False, "preview", "", Event())
    work._plan_media({generation.Request("word"): recording}, Operation(), run)
    assert calls == ["_media_dir"]


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("ru", "Выберите стиль голоса в настройках профиля"),
        ("en", "Select a voice style in the profile settings."),
        ("zh-Hans", "配置设置中未选择声音风格。"),
    ],
)
def test_missing_style_is_localized(collection, locale, expected):
    config = Config.from_mapping(
        {
            "audio": {
                "enabled": False,
                "endpoint": "http://127.0.0.1:10101",
                "profiles": {"a": {"format": "wav"}, "b": {"format": "mp3"}},
                "word_profile": "a",
                "sentence_profile": "b",
            }
        }
    )
    work = bulk.Work(collection, config, "1", "all", False, "scan", "", Event())
    result = work.run(Operation(), lambda fn, *args: fn(*args))
    assert result.error == {
        "kind": "audio.voice",
        "message": "Выберите стиль голоса в настройках профиля",
        "reason": "audioStyleMissing",
    }
    value = localize({"ok": True, "value": asdict(result)}, locale)["value"]
    assert value["error"]["message"] == expected


def test_dictionary_failure_does_not_block_sentence_export(prepare, collection, monkeypatch):
    scan = prepare("scan", mode="sentence")
    generated = prepare("generate", scan.token, mode="sentence")
    assert generated.generated == 1
    original = generation.pronunciation_stamp
    message = "Ошибка словаря: хранилище недоступно"

    def stamp(config, mode):
        if mode == "word":
            raise AudioError("dictionary", message)
        return original(config, mode)

    monkeypatch.setattr(generation, "pronunciation_stamp", stamp)
    monkeypatch.setattr(bulk, "pronunciation_stamp", stamp)
    preview = prepare("preview", replace=True)
    assert preview.files == 1
    assert (preview.skipped, preview.errors, preview.notes) == (1, 0, 1)
    assert preview.error == {"kind": "audio.dictionary", "message": message}
    export = prepare("export", preview.token, True)
    assert (export.copied, export.changed) == (1, 1)
    note = collection.get_note.return_value
    assert "[sound:" in note["Кнопка"]
    assert "まゆげ{眉毛}_audio" in note["Текст"]
    assert "[文。]_audio" not in note["Текст"]


@pytest.mark.parametrize(
    ("kind", "message", "locale", "expected"),
    [
        ("unavailable", "Движок недоступен", "ru", "Движок недоступен"),
        ("unavailable", "Движок недоступен", "en", "The AivisSpeech engine is unavailable."),
        ("unavailable", "Движок недоступен", "zh-Hans", "AivisSpeech 引擎不可用。"),
        ("processing", "Обработка не удалась", "ru", "Обработка не удалась"),
        ("processing", "Обработка не удалась", "en", "Audio processing failed"),
        ("processing", "Обработка не удалась", "zh-Hans", "音频处理失败"),
    ],
)
def test_generation_error_is_localized(prepare, monkeypatch, kind, message, locale, expected):
    synth = Mock(side_effect=AudioError(kind, message))
    monkeypatch.setattr(speech, "synthesize", synth)
    result = prepare("generate", prepare().token)
    assert result.error is not None
    assert result.error["kind"] == f"audio.{kind}"
    value = localize({"ok": True, "value": asdict(result)}, locale)["value"]
    assert value["error"]["message"] == expected


@pytest.mark.parametrize("stage", ["synthesis", "dsp", "publish"])
def test_generation_system_error_is_localized_and_logged(prepare, monkeypatch, caplog, stage):
    def fail(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    if stage == "synthesis":
        monkeypatch.setattr(speech, "synthesize", fail)
    elif stage == "dsp":
        monkeypatch.setattr(dsp.Processor, "process", fail)
    else:
        monkeypatch.setattr(cache, "publish", fail)
    with caplog.at_level(logging.WARNING, logger="anki_toolkit.anki.audio_batch"):
        result = prepare("generate", prepare().token)
    assert result.errors == 1
    assert result.generated == 0
    assert result.error == {"kind": "audio.space", "message": "Недостаточно места на диске."}
    assert "No space left on device" in caplog.text
    for locale, expected in (
        ("ru", "Недостаточно места на диске."),
        ("en", "Not enough disk space."),
        ("zh-Hans", "磁盘空间不足。"),
    ):
        value = localize({"ok": True, "value": asdict(result)}, locale)["value"]
        assert value["error"]["message"] == expected


def test_preview_partial_plan_error_blocks_changes_and_allows_retry(
    prepare, collection, monkeypatch, tmp_path
):
    plan = prepare()
    prepare("generate", plan.token)
    original = bulk._media
    calls = 0

    def fail_second(folder, recording, candidates=None):
        nonlocal calls
        calls += 1
        if calls % 2 == 0:
            raise OSError(errno.ENOSPC, "No space left on device")
        return original(folder, recording, candidates)

    monkeypatch.setattr(bulk, "_media", fail_second)
    preview = prepare("preview", replace=True)
    assert (preview.errors, preview.files, preview.notes, preview.ambiguous) == (1, 1, 0, 0)
    assert preview.error == {"kind": "audio.space", "message": "Недостаточно места на диске."}
    blocked = prepare("export", preview.token, True)
    assert (blocked.errors, blocked.copied, blocked.changed) == (1, 0, 0)
    collection.update_notes.assert_not_called()
    assert not list(tmp_path.glob("atk-*"))
    monkeypatch.setattr(bulk, "_media", original)
    retry = prepare("preview", replace=True)
    assert (retry.errors, retry.files, retry.notes) == (0, 2, 1)
    done = prepare("export", retry.token, True)
    assert (done.copied, done.changed) == (2, 1)


def test_plan_media_skips_index_without_ready(collection, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("Каталог не должен читаться без готовых записей")

    monkeypatch.setattr(bulk, "_media_dir", fail)
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", True, "preview", "", Event())
    assert work._plan_media({}, Operation(), lambda fn, *args: fn(*args)) == ({}, {})


def test_plan_media_index_respects_cancellation(collection, tmp_path):
    folder = tmp_path / "media"
    folder.mkdir()
    for index in range(3):
        (folder / f"{bulk._MEDIA_PREFIX}{index:048d}.wav").write_bytes(b"media")
    collection.media.dir.return_value = str(folder)
    source = tmp_path / "recording.wav"
    source.write_bytes(b"recording")
    recording = Recording(source, "key", "source", "source", {}, {}, {})
    checks = 0

    def cancelled():
        nonlocal checks
        checks += 1
        return checks >= 2

    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", True, "preview", "", Event())
    request = generation.Request("word")
    operation = Operation(cancelled=cancelled)

    def run(fn, *args):
        return fn(*args)

    with pytest.raises(DictionaryError):
        work._plan_media({request: recording}, operation, run)
    assert checks == 2
    assert work.result.errors == 0


def test_plan_media_reports_directory_error(collection, tmp_path, caplog):
    broken = tmp_path / "not-a-directory"
    broken.write_bytes(b"file")
    collection.media.dir.return_value = str(broken)
    source = tmp_path / "recording.wav"
    source.write_bytes(b"recording")
    recording = Recording(source, "key", "source", "source", {}, {}, {})
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", True, "preview", "", Event())
    with caplog.at_level(logging.WARNING, logger="anki_toolkit.anki.audio_batch"):
        assert work._plan_media(
            {generation.Request("word"): recording},
            Operation(),
            lambda fn, *args: fn(*args),
        ) == ({}, {})
    assert (work.result.errors, work.result.files) == (1, 0)
    assert work.result.error == {
        "kind": "audio.fileMissing",
        "message": "Файл исчез во время обработки.",
    }
    assert "audio.fileMissing" in caplog.text


@pytest.mark.parametrize(
    ("error", "kind", "messages"),
    [
        (
            OSError(errno.ENOSPC, "No space left on device"),
            "audio.space",
            ("Недостаточно места на диске.", "Not enough disk space.", "磁盘空间不足。"),
        ),
        (
            OSError(errno.EACCES, "Permission denied"),
            "audio.access",
            ("Нет доступа к файлу.", "Access to the file is denied.", "无法访问文件。"),
        ),
        (
            OSError(errno.ENOENT, "No such file or directory"),
            "audio.fileMissing",
            (
                "Файл исчез во время обработки.",
                "The file disappeared during processing.",
                "文件在处理过程中消失。",
            ),
        ),
    ],
)
def test_copy_errors_are_localized_and_logged(collection, tmp_path, caplog, error, kind, messages):
    data = b"our-audio"
    source = tmp_path / "source.wav"
    source.write_bytes(data)
    recording = Recording(source, "key", "source", "source", {}, {}, {})
    planned = bulk._stem(data) + ".wav"
    collection.media.write_data.side_effect = error
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", False, "export", "", Event())
    with caplog.at_level(logging.WARNING, logger="anki_toolkit.anki.audio_batch"):
        assert work._copy({planned: recording}, Operation(), lambda fn, *args: fn(*args)) == {}
    assert work.result.error == {"kind": kind, "message": messages[0]}
    for locale, expected in zip(("ru", "en", "zh-Hans"), messages, strict=True):
        value = localize({"ok": True, "value": asdict(work.result)}, locale)["value"]
        assert value["error"]["message"] == expected
    assert error.strerror in caplog.text


def test_copy_confirms_written_media(collection, tmp_path):
    data = b"our-audio"
    source = tmp_path / "source.wav"
    source.write_bytes(data)
    recording = Recording(source, "key", "source", "source", {}, {}, {})
    planned = bulk._stem(data) + ".wav"

    def write(name, payload):
        (tmp_path / name).write_bytes(b"broken")
        return name

    collection.media.write_data.side_effect = write
    work = bulk.Work(collection, Config.from_mapping({}), "1", "all", False, "export", "", Event())
    assert work._copy({planned: recording}, Operation(), lambda fn, *args: fn(*args)) == {}
    assert work.result.error == {
        "kind": "audio.confirm",
        "message": "Не удалось подтвердить запись медиафайла.",
    }
    for locale, expected in (
        ("ru", "Не удалось подтвердить запись медиафайла."),
        ("en", "Could not confirm the media file was written."),
        ("zh-Hans", "无法确认媒体文件已写入。"),
    ):
        value = localize({"ok": True, "value": asdict(work.result)}, locale)["value"]
        assert value["error"]["message"] == expected
