import json
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.dictionaries.storage import ARCHIVES_NAME
from anki_toolkit.modules.pitch_accent import analyze, interpret, parse_input, segment_morae
from anki_toolkit.modules.pitch_accent.reading import parse_request

from .dictionary_fixtures import archive, index, pitch


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        ("かっこ", "か っ こ"),
        ("ちゃんと", "ちゃ ん と"),
        ("とうきょう", "と う きょ う"),
        ("ぎゅう", "ぎゅ う"),
        ("コート", "コ ー ト"),
        ("ディスコ", "ディ ス コ"),
        ("ファイル", "ファ イ ル"),
        ("おじょうさん", "お じょ う さ ん"),
        ("こゝろ", "こ ゝ ろ"),
        ("ツァクヮフョ", "ツァ クヮ フョ"),
        ("っゃこぁァあぃ", "っ ゃ こ ぁ ァ あ ぃ"),
        ("きャ", "きャ"),
        ("ぁ", "ぁ"),
    ],
)
def test_segment_morae(reading: str, expected: str) -> None:
    morae = segment_morae(reading)
    assert [mora.text for mora in morae] == expected.split()
    offset = 0
    for mora in morae:
        assert mora.start == offset
        assert reading[mora.start : mora.end] == mora.text
        offset = mora.end
    assert offset == len(reading)


def test_parsing_preserves_width_and_composed_forms() -> None:
    parsed = parse_input("　 ｶﾞき\u3099ﾊﾟー { ｶﾞ𠮷　} ")
    assert (parsed.term, parsed.normalized_term) == ("ｶﾞ𠮷", "ガ𠮷")
    assert (parsed.reading, parsed.display_reading) == ("ｶﾞき\u3099ﾊﾟー", "ガぎパー")
    assert [mora.text for mora in segment_morae(parsed.display_reading)] == list("ガぎパー")


def test_latin_terms_accept_ascii_and_fullwidth_letters() -> None:
    ascii_term = parse_input("てぃーしゃつ{Tシャツ}")
    fullwidth_term = parse_input("てぃーしゃつ{Ｔシャツ}")
    assert ascii_term.normalized_term == fullwidth_term.normalized_term == "Tシャツ"
    assert fullwidth_term.term == "Ｔシャツ"
    assert parse_input("でぃーきゅーえぬ{DQN}").normalized_term == "DQN"
    assert parse_request("{Yシャツ}").mode == "auto"
    assert parse_request("てぃーしゃつ{Tシャツ}").mode == "single"
    assert parse_request("てぃーしゃつ,わいしゃつ{Ｔシャツ}").mode == "multiple"
    assert parse_request("*{PETボトル}").mode == "all"


def test_user_dictionary_matches_latin_terms_across_widths(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    entry = service.save_user_entry("Ｔシャツ", "てぃーしゃつ", (0,))

    assert service.lookup("Tシャツ", "てぃーしゃつ").matches[0].source_id == "user"
    (reading,) = service.lookup_readings("Tシャツ").readings
    assert reading.origin == "user"
    with pytest.raises(DictionaryError):
        service.save_user_entry("Tシャツ", "てぃーしゃつ", (0,))
    service.remove_user_entry(entry)
    assert service.user_entries() == ()


def test_current_user_contour_with_mixed_kana(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path)
    entry = service.save_user_entry("客", "きャく", ("HHL", 2, "HL"))
    service = DictionaryService(tmp_path)
    assert service.user_entries() == (entry,)
    for spelling in ("きャく", "きゃく"):
        result = analyze(f"{spelling}{{客}}", service)
        assert result.status == "found"
        assert result.selected == 0
        assert [variant.contour for variant in result.variants] == [
            interpret("HHL", 2),
            interpret(2, 2),
            interpret("HL", 2),
        ]
    with pytest.raises(DictionaryError):
        service.save_user_entry(entry.term, entry.reading, ("LHLH",), previous=entry)


def test_identify_unmarked_current_archive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    service = DictionaryService(tmp_path)
    entry = service.save_user_entry("客", "きャく", ("HHL", 0))
    digest = service.verify("user").archive.sha256
    with closing(sqlite3.connect(tmp_path / ARCHIVES_NAME)) as db, db:
        db.execute("UPDATE sources SET manifest = json_remove(manifest, '$.user_contours')")
    result = analyze("きゃく{客}", service)
    ambiguous, identical = result.variants
    assert ambiguous.contour is None
    assert ambiguous.diagnostic is not None
    assert "не установлена версия" in ambiguous.diagnostic.message
    assert identical.contour == interpret(0, 2)
    assert result.selected == 1
    with pytest.raises(DictionaryError, match="客"):
        service.user_entries()
    options = ["--data-dir", str(tmp_path), "--json"]
    assert (
        main(
            [
                "dictionary",
                "user",
                "identify-contours",
                "--sha256",
                digest,
                "--semantics",
                "current",
                *options,
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "identified"
    assert service.verify("user").archive.sha256 == digest
    assert service.user_entries() == (entry,)
    with pytest.raises(DictionaryError, match="уже установлена"):
        service.set_user_contour_semantics(digest, "legacy")
    assert main(["pitch", "analyze", "きゃく{客}", *options]) == 0
    result_json = json.loads(capsys.readouterr().out)
    assert result_json["schema_version"] == 1
    assert result_json["selected"] == 0
    match = result_json["variants"][0]["match"]
    assert set(match) == {
        "term",
        "reading",
        "pitch",
        "source_id",
        "revision",
        "priority",
        "record_order",
        "variant_order",
    }
    assert main(["dictionary", "lookup", "--term", "客", "--reading", "きゃく", *options]) == 0
    assert json.loads(capsys.readouterr().out)["matches"][0] == match


@pytest.mark.parametrize(
    "value",
    [
        None,
        2,
        b"go",
        "",
        "語",
        "ご{} ",
        "{語}",
        "ご{語",
        "ご語}",
        "ご{{語}}",
        "ご{語}です",
        "ご{語}ご{語}",
        "ご｛語｝",
        "語{語}",
        "ご{語\n}",
        "ご{語\u200d}",
        "ご{語 語}",
        "\tご{語}",
        "ご{<b>語</b>}",
        "&gt;{語}",
        "あ\u309a{語}",
        "ーご{語}",
        "ゝご{語}",
        "のヽ{語}",
        "ちゃゞ{語}",
        "<ruby>語<rt>ご</rt></ruby>",
    ],
)
def test_invalid_input_never_uses_dictionary(value: object, tmp_path: Path) -> None:
    result = analyze(value, DictionaryService(tmp_path))
    assert result.status == "invalid_input"
    assert result.diagnostic is not None
    assert result.diagnostic.dictionary_kind is None


@pytest.mark.parametrize(
    ("position", "count", "tones", "following", "drops", "boundary"),
    [
        (0, 3, "LHH", "H", (), False),
        (1, 3, "HLL", "L", (1,), False),
        (2, 3, "LHL", "L", (2,), False),
        (3, 3, "LHH", "L", (3,), True),
        (0, 1, "L", "H", (), False),
        (1, 1, "H", "L", (1,), True),
        ("LHH", 3, "LHH", None, (), None),
        ("LHHH", 3, "LHH", "H", (), False),
        ("LHHL", 3, "LHH", "L", (3,), True),
        ("HLHLH", 5, "HLHLH", None, (1, 3), None),
        ("HLHLHL", 5, "HLHLH", "L", (1, 3, 5), True),
    ],
)
def test_tones(
    position: int | str,
    count: int,
    tones: str,
    following: str | None,
    drops: tuple[int, ...],
    boundary: bool | None,
) -> None:
    model = interpret(position, count)
    assert ("".join(model.tones), model.following_tone) == (tones, following)
    assert (model.downsteps, model.word_final_drop) == (drops, boundary)


@pytest.mark.parametrize("position", [-1, 4, True, False, "", "HL", "HHHLL", "HHL ", "hhl", "HML"])
def test_invalid_position(position: int | str) -> None:
    with pytest.raises(ValueError):
        interpret(position, 3)


@pytest.mark.parametrize(
    ("term", "reading", "morae", "position", "levels"),
    [
        ("眉毛", "まゆげ", "ま ゆ げ", 1, "HLL"),
        ("文句", "もんく", "も ん く", 1, "HLL"),
        ("おしゃれ", "おしゃれ", "お しゃ れ", 2, "LHL"),
        ("お嬢さん", "おじょうさん", "お じょ う さ ん", 2, "LHLLL"),
    ],
)
def test_analysis_examples(
    tmp_path: Path, term: str, reading: str, morae: str, position: int, levels: str
) -> None:
    service = DictionaryService(tmp_path / "data")
    source = archive(
        tmp_path / "source.zip", index("r1"), [pitch(position, term=term, reading=reading)]
    )
    service.import_archive(source, source_id="reference")
    result = analyze(f"{reading}{{{term}}}", service)
    assert result.parsed is not None
    assert result.parsed.term == term
    assert [mora.text for mora in result.morae] == morae.split()
    assert result.status == "found"
    assert result.selected == 0
    contour = result.variants[0].contour
    assert contour is not None
    assert "".join(contour.tones) == levels
    assert contour.following_tone == "L"


def test_selection_tracks_dictionary_state_without_mutating_lookup(tmp_path: Path) -> None:
    data = tmp_path / "data"
    service = DictionaryService(data)
    main_zip = archive(
        tmp_path / "main.zip",
        index("r1"),
        [pitch(8), pitch("LHH", tags=["variant"], devoice=[1], nasal=2), pitch(0)],
    )
    second_zip = archive(tmp_path / "second.zip", index("r2"), [pitch(0), pitch(1)])
    service.import_archive(main_zip, source_id="main")
    service.import_archive(second_zip, source_id="second")

    def fingerprint() -> dict[str, str]:
        return {
            str(path.relative_to(data)): sha256(path.read_bytes()).hexdigest()
            for path in data.rglob("*")
            if path.is_file()
        }

    value = "モンク{文句}"
    before = fingerprint()
    first = analyze(value, service)
    assert first == analyze(value, service)
    assert fingerprint() == before
    assert [variant.match.source_id for variant in first.variants] == ["main"] * 3 + ["second"] * 2
    assert first.selected == 1
    assert first.selection_reason == "first_valid_after_rejections"
    assert first.variants[0].diagnostic is not None
    assert first.variants[0].contour is None
    assert first.variants[1].match.pitch == {
        "position": "LHH",
        "tags": ["variant"],
        "devoice": [1],
        "nasal": 2,
    }

    service.priority(("second", "main"))
    changed = analyze(value, service)
    assert changed.selected == 0
    assert changed.variants[0].match.source_id == "second"
    replacement = archive(tmp_path / "new.zip", index("r3"), [pitch(3)])
    service.import_archive(replacement, source_id="second", replace_existing=True)
    updated = analyze(value, service)
    assert updated.variants[0].match.revision == "r3"
    assert updated.variants[0].match.pitch["position"] == 3
    service.remove("second")
    assert analyze(value, service).selected == 1
    service.remove("main")
    assert analyze(value, service).status == "dictionary_unavailable"


def test_pitch_cli_errors_config_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "данные"
    dictionary = DictionaryService(data)
    source = archive(tmp_path / "source.zip", index("r1"), [pitch(90)])
    dictionary.import_archive(source, source_id="reference")
    config = tmp_path / "конфиг.json"
    config.write_text(
        '{"dictionaries":{"data_dir":false},"pitch_accent":{"enabled":false}}', encoding="utf-8"
    )
    base = ["pitch", "analyze"]
    options = ["-c", str(config), "--data-dir", str(data)]
    for value, code, status in (
        ("もんく{文句}", 5, "invalid_accent"),
        ("もん{文句}", 3, "reading_mismatch"),
        ("ご{語}", 3, "not_found"),
        ("\x1b{語}", 5, "invalid_input"),
    ):
        assert main([*base, value, *options, "--json"]) == code
        captured = capsys.readouterr()
        result = json.loads(captured.out)
        assert captured.err == ""
        assert result["schema_version"] == (2 if status == "invalid_input" else 1)
        assert result["status"] == status
        assert result["diagnostic"]["code"] == status
        assert result.get("selected") is None
        assert result["input"] == value

    source = archive(tmp_path / "valid.zip", index("r2"), [pitch(3)])
    dictionary.import_archive(source, source_id="reference", replace_existing=True)
    assert main([*base, "もんく{文句}", *options]) == 0
    output = capsys.readouterr().out
    assert "も・ん・く" in output
    assert "LHH" in output
    assert main([*base, "もんく{文句}", *options, "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["variants"][result["selected"]]["contour"]["word_final_drop"] is True
    assert main([*base, "もんく{文句}", "-c", str(config), "--json"]) == 1
    assert "error" in json.loads(capsys.readouterr().out)
    assert main(base) == 2
    assert "обязательные аргументы" in capsys.readouterr().err
    assert main([*base, "もんく{文句}", "--json"]) == 4
    assert json.loads(capsys.readouterr().out)["diagnostic"]["dictionary_kind"] == "not_configured"
    (catalog,) = data.glob(ARCHIVES_NAME)
    catalog.write_bytes(b"not sqlite")
    assert main([*base, "もんく{文句}", *options, "--json"]) == 5
    document = json.loads(capsys.readouterr().out)
    assert document["status"] == "dictionary_unavailable"
    assert document["diagnostic"]["dictionary_kind"] == "storage_corrupt"
    assert str(data) not in json.dumps(document, ensure_ascii=False)
