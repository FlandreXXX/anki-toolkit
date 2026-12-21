"""Контракты личной частотности, правил и сетевой установки."""

import bz2
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from anki_toolkit.anki.ui_model import UiModel
from anki_toolkit.cli.main import main
from anki_toolkit.core.config import Config
from anki_toolkit.core.errors import ConfigValueError
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, Operation
from anki_toolkit.dictionaries.frequency import unpack
from anki_toolkit.dictionaries.user import UserArchive, UserEntry, validated
from anki_toolkit.modules.frequency import Analyzer, Request

from .test_frequency_analysis import install


def test_personal_priority(tmp_path, monkeypatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    word = validated("食べる", "たべる", (2,), 0)
    service.save_user_entries([word, validated("端", "はし", (), 90)])
    service.verify("user")
    service.rebuild("user")
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("食べた"))
        assert (result.status, result.score, result.evidence, result.automatic) == (
            "personal",
            0,
            (),
            False,
        )
        assert analyzer.analyze(Request("端")).status == "ambiguous"
        assert analyzer.analyze(Request("端", reading="ハシ")).score == 90
    changed = service.save_user_entry(word.term, word.reading, (1,), previous=word)
    assert changed.frequency == 0
    with pytest.raises(DictionaryError):
        service.remove_user_entry(word)
    service.save_user_entries([UserEntry("食べる", "たべる", (1,))], previous=changed)
    with service.frequency_snapshot() as view:
        assert Analyzer(view).analyze(Request("食べた")).score == 80


def test_offline_entry(tmp_path):
    model = UiModel(tmp_path)
    for term, unit in (("記憶", "word"), ("雪が降る", "expression")):
        entry = {"term": term, "unit": unit, "reading": "", "positions": [], "frequency": 0}
        saved = model.run("saveEntry", {"entry": entry}, Operation())
        assert not saved["contours"]
        assert model.entries(term, 0, refresh=False)["entries"][0]["entry"]["frequency"] == 0
        with model.service.frequency_snapshot() as view:
            assert Analyzer(view).analyze(Request(term)).score == 0
        model.service.verify("user")
        model.run("removeEntry", {"entry": entry}, Operation())
        with model.service.frequency_snapshot() as view:
            assert Analyzer(view).analyze(Request(term)).score is None


@pytest.mark.parametrize("value", [-1, 101, False, True, 0.5, "0", None])
def test_invalid_scores(value):
    with pytest.raises(ValueError):
        validated("雨", "", (), value)


def test_keys(tmp_path):
    service = DictionaryService(tmp_path)
    one = validated("橋", "はし", (0,), 0, pos="名詞-普通名詞-一般")
    two = validated("橋", "ハシ", (), 1, pos="名詞-固有名詞-人名-姓")
    service.save_user_entries([one, two])
    with pytest.raises(DictionaryError):
        service.save_user_entry("橋", "はし", (1,))
    with service.frequency_snapshot() as view:
        a = Analyzer(view)
        assert a.analyze(Request("橋", reading="はし")).status == "ambiguous"
        assert a.analyze(Request("橋", reading="はし", pos=one.pos)).score == 0
    with pytest.raises(ValueError):
        validated("雪が降る", "ゆき", (), 1, "expression")


def test_cli(tmp_path, capsys):
    def run(*args):
        assert main([*args, "--data-dir", str(tmp_path), "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    user = ("dictionary", "user")
    run(*user, "add", "記憶", "きおく", "--position", "0")
    assert run(*user, "edit", "記憶", "きおく", "--frequency", "0")["entry"]["positions"] == [0]
    assert run("frequency", "記憶")["score"] == 0
    assert run(*user, "edit", "記憶", "きおく", "--clear-accent")["entry"]["frequency"] == 0
    run(*user, "remove", "記憶", "きおく")
    run(*user, "add", "雪が降る", "--unit", "expression", "--frequency", "50")
    assert run("frequency", "雪が降る")["score"] == 50


RULE = {
    "collection": "a",
    "model": "123",
    "schema": "sig",
    "name": "型",
    "source": "表",
    "targets": ["裏"],
    "prefix": "頻度::点",
}


@pytest.mark.parametrize("change", [{}, {"targets": []}, {"prefix": None}])
def test_rule_roundtrip(change):
    mapping = {"frequency": {"overwrite": True, "rules": [RULE | change]}}
    config = Config.from_mapping(mapping)
    assert config.to_mapping()["frequency"] == mapping["frequency"]
    assert Config.from_mapping(config.to_mapping()) == config
    assert not Config.from_mapping({}).frequency.rules


@pytest.mark.parametrize(
    "change",
    [
        {"targets": ["表"]},
        {"targets": ["裏", "裏"]},
        {"targets": [], "prefix": None},
        {"prefix": "x y"},
        {"prefix": "x::::y"},
        {"source": ""},
        {"model": 123},
    ],
)
def test_invalid_rule(change):
    with pytest.raises(ConfigValueError):
        Config.from_mapping({"frequency": {"rules": [RULE | change]}})
    with pytest.raises(ConfigValueError):
        Config.from_mapping({"frequency": {"rules": [RULE, RULE]}})


def test_download(tmp_path: Path):
    class Transport:
        data = bz2.compress("1\tjpn\t雪が降る。\n".encode())

        def fetch(self, url, target, limit, operation):
            assert url.startswith("https://downloads.tatoeba.org/")
            target.write(self.data)

    transport = Transport()
    service = DictionaryService(tmp_path, _transport=transport)
    first = service.install("tatoeba-jpn").installation
    assert first.origin_confirmed
    transport.data = b"!"
    with pytest.raises(DictionaryError):
        service.install("tatoeba-jpn", replace_existing=True)
    assert service.verify("tatoeba-jpn").archive == first.archive
    model = UiModel(tmp_path)
    assert not model.sources()["priority"]
    assert len([s for s in model.sources()["sources"] if s["id"] == "tatoeba-jpn"]) == 1
    model.service.save_user_entry("雨", "あめ", (1,))
    assert model.run("priority", {"order": ["user"]}, Operation()) == ("user",)
    assert service.priority() == ("tatoeba-jpn", "user")


def test_zip_member():
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("dir/2_cejc_frequencylist_suw_token.tsv", b"tsv")
    out = BytesIO()
    unpack("cejc-suw", data, out, Operation())
    assert out.read() == b"tsv"
    with pytest.raises(DictionaryError):
        unpack("bccwj-suw", data, out, Operation())


def test_explicit_property_removal_keeps_the_other():
    combined = validated("記憶", "きおく", (0,), 0, pos="名詞-普通名詞-一般")
    frequency_only = validated(
        combined.term, combined.reading, (), combined.frequency, pos=combined.pos
    )
    accent_only = validated(combined.term, combined.reading, combined.positions)
    assert combined.key == frequency_only.key
    assert accent_only.key == combined.pair
    assert frequency_only.frequency == 0 and not frequency_only.positions
    assert accent_only.frequency is None and accent_only.positions == (0,)
    with pytest.raises(ValueError):
        validated("記憶", "きおく", (), None)
    with pytest.raises(ValueError):
        validated("記憶", "きおく", (0,), 0, pos="  ")
    with pytest.raises(ValueError):
        validated("記憶", "きおく", (0,), 0, unit="expression")


def test_personal_identity_requires_a_single_applicable_record(tmp_path, monkeypatch):
    service = install(tmp_path, monkeypatch, "bccwj-suw", 100)
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    broad = validated("端", "はし", (), 10)
    with service.frequency_snapshot() as view:
        positions = [pos for reading, pos in Analyzer(view).lexicon("端") if reading == "はし"]
    assert len(positions) == 1
    refined = validated("端", "はし", (), 20, pos=positions[0])
    service.save_user_entries([broad, refined])
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        assert analyzer.analyze(Request("端", reading="はし")).status == "ambiguous"
        assert analyzer.analyze(Request("端", reading="はし")).score is None
        assert analyzer.analyze(Request("端", reading="ハタ")).preliminary is not None
    service.remove_user_entry(broad)
    with service.frequency_snapshot() as view:
        analyzer = Analyzer(view)
        result = analyzer.analyze(Request("端", reading="はし"))
        assert (result.status, result.score, result.evidence, result.automatic) == (
            "personal",
            20,
            (),
            False,
        )
        assert analyzer.analyze(Request("端")).status == "ambiguous"
    service.remove_user_entry(refined)
    with service.frequency_snapshot() as view:
        assert Analyzer(view).analyze(Request("端", reading="はし")).automatic


def test_personal_frequency_survives_restart_and_legacy_archive_loads(tmp_path):
    service = DictionaryService(tmp_path)
    saved = service.save_user_entries(
        [
            validated("学校", "", (), 0, unit="expression"),
            validated("記憶", "きおく", (0,), 42),
        ]
    )
    reopened = DictionaryService(tmp_path)
    assert reopened.user_entries() == saved
    assert reopened.user_entries()[0].frequency == 0
    assert reopened.user_entries()[0].reading == ""
    reopened.verify("user")
    reopened.rebuild("user")
    assert reopened.user_entries() == saved
    legacy = BytesIO(
        json.dumps([{"term": "雨", "reading": "あめ", "positions": [1]}]).encode("utf8")
    )
    archive = UserArchive(legacy, Operation(), "current")
    assert archive.entries == (validated("雨", "あめ", (1,)),)
    assert archive.entries[0].frequency is None


def test_user_transfer_replaces_refined_and_expression_entries(tmp_path, capsys):
    directory = tmp_path / "store"
    service = DictionaryService(directory)
    service.save_user_entries(
        [
            validated("橋", "はし", (), 10, pos="名詞-普通名詞-一般"),
            validated("雪が降る", "", (), 50, unit="expression"),
        ]
    )
    exported = tmp_path / "entries.json"
    assert (
        main(
            [
                "dictionary",
                "user",
                "export",
                "--output",
                str(exported),
                "--data-dir",
                str(directory),
                "--json",
            ]
        )
        == 0
    )
    capsys.readouterr()
    document = json.loads(exported.read_text("utf8"))
    document["entries"][0]["frequency"] = 75
    document["entries"][1]["frequency"] = 60
    incoming = tmp_path / "incoming.json"
    incoming.write_text(json.dumps(document), encoding="utf8")
    code = main(
        [
            "dictionary",
            "user",
            "import",
            "--input",
            str(incoming),
            "--replace",
            "橋",
            "はし",
            "--replace",
            "雪が降る",
            "",
            "--apply",
            "--data-dir",
            str(directory),
            "--json",
        ]
    )
    assert code == 0
    assert json.loads(capsys.readouterr().out)["applied"] is True
    entries = {item.unit: item for item in service.user_entries()}
    assert entries["word"].frequency == 75
    assert entries["word"].pos == "名詞-普通名詞-一般"
    assert entries["expression"].frequency == 60


def test_morphology_errors_are_typed(tmp_path, monkeypatch):
    from anki_toolkit.anki import morphology
    from anki_toolkit.dictionaries import ErrorKind

    with monkeypatch.context() as patch:
        patch.setattr(morphology.sys, "platform", "plan9")
        with pytest.raises(DictionaryError) as unsupported:
            morphology._platform()
        assert unsupported.value.kind == ErrorKind.STORAGE_UNAVAILABLE
        assert unsupported.value.location == "sudachi"
    monkeypatch.setitem(
        morphology.sys.modules,
        "sudachipy",
        SimpleNamespace(__file__=str(tmp_path / "other" / "sudachipy" / "__init__.py")),
    )
    with pytest.raises(DictionaryError) as conflict:
        morphology._load(tmp_path / "target")
    assert conflict.value.kind == ErrorKind.CONFLICT
    assert conflict.value.location == "sudachi"
