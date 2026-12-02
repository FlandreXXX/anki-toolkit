import json
from pathlib import Path

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.modules.pitch_accent import Analysis, RequestAnalysis, analyze_request
from tests.dictionary_fixtures import archive, index, pitch
from tests.e2e.deck_reference import extract
from tests.test_jmdict import jmdict_file

_TERMS = """<entry><ent_seq>30</ent_seq><k_ele><keb>工場</keb></k_ele>
<r_ele><reb>こうじょう</reb></r_ele><r_ele><reb>こうば</reb></r_ele>
<sense><gloss>factory</gloss></sense></entry>
<entry><ent_seq>31</ent_seq><k_ele><keb>事故</keb></k_ele>
<r_ele><reb>じこ</reb><re_pri>news1</re_pri></r_ele><r_ele><reb>ことゆえ</reb></r_ele>
<sense><stagr>じこ</stagr><gloss>accident</gloss></sense>
<sense><stagr>ことゆえ</stagr><misc>&arch;</misc><gloss>reason</gloss></sense></entry>
<entry><ent_seq>32</ent_seq><k_ele><keb>生</keb></k_ele>
<r_ele><reb>せい</reb></r_ele><r_ele><reb>しょう</reb></r_ele>
<sense><gloss>life</gloss></sense>
<sense><stagr>せい</stagr><gloss>student</gloss></sense></entry>
<entry><ent_seq>33</ent_seq><k_ele><keb>見物</keb></k_ele>
<r_ele><reb>けんぶつ</reb><re_pri>ichi1</re_pri></r_ele>
<sense><gloss>show</gloss></sense></entry>
<entry><ent_seq>34</ent_seq><k_ele><keb>見物</keb></k_ele>
<r_ele><reb>みもの</reb></r_ele><sense><gloss>show</gloss></sense></entry>
<entry><ent_seq>35</ent_seq><k_ele><keb>語</keb></k_ele>
<r_ele><reb>ご</reb></r_ele><sense><gloss>word</gloss></sense></entry>"""


@pytest.fixture
def words(tmp_path: Path) -> DictionaryService:
    service = DictionaryService(tmp_path / "data")
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", _TERMS))
    return service


@pytest.mark.parametrize(
    ("field", "readings", "reason"),
    [
        ("工場", ["こうじょう", "こうば"], "same_senses"),
        ("事故", ["じこ"], "common_over_limited"),
        ("*{事故}", ["じこ", "ことゆえ"], "all"),
        ("こうば,こうじょう{工場}", ["こうば", "こうじょう"], "explicit"),
        ("生", [], "ambiguous"),
        ("見物", [], "ambiguous"),
        ("語", ["ご"], "only_reading"),
        ("ご", ["ご"], "only_reading"),
    ],
)
def test_resolution(words: DictionaryService, field: str, readings: list[str], reason: str) -> None:
    result = analyze_request(field, words)
    assert isinstance(result, RequestAnalysis) and result.reason == reason
    assert result.status == ("no_accent_dictionary" if readings else "ambiguous")
    assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == readings
    if field == "事故":
        assert [(item.reading, item.decision) for item in result.candidates] == [
            ("じこ", "selected"),
            ("ことゆえ", "limited"),
        ]


@pytest.mark.parametrize(
    "field",
    [
        "{工場}",
        "工 場",
        "*,こうば{工場}",
        "こうば,{工場}",
        "こうば,コウバ{工場}",
        "ー,こうば{工場}",
    ],
)
def test_list_input_rejects_invalid_syntax(words: DictionaryService, field: str) -> None:
    assert analyze_request(field, words).status == "invalid_input"


def test_user_records_override_exact_pairs_and_restore(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    service = DictionaryService(directory)
    entry = service.save_user_entry("電源を切る", "でんげんをきる", ("LHHLLLL", "HHLLHLLL"))
    assert service.lookup("電源を切る", "でんげんをきる").matches[0].source_id == "user"
    result = analyze_request("電源を切る", DictionaryService(directory))
    assert isinstance(result, RequestAnalysis) and result.status == "found"
    contour = result.analyses[0].variants[0].contour
    assert contour is not None and contour.following_tone is None
    assert len(result.analyses[0].variants) == 2
    second = service.save_user_entry("電源を切る", "でんげんをきります", (0,))
    assert analyze_request("電源を切る", service).status == "ambiguous"
    assert analyze_request("*{電源を切る}", service).status == "found"
    with pytest.raises(DictionaryError):
        service.save_user_entry("電源を切る", entry.reading, ("X",), previous=entry)
    assert set(service.user_entries()) == {entry, second}
    service.verify("user")
    service.rebuild("user")

    data = archive(tmp_path / "pitch.zip", index("original"), [pitch(0)])
    service.import_archive(data, source_id="external")
    assert analyze_request("文句", service).status == "reading_not_found"
    original = service.lookup("文句", "もんく").matches[0]
    override = service.save_user_entry("文句", "モンク", ("HLHH",))
    service.priority(("external", "user"))
    match, fallback = service.lookup("文句", "もんく").matches
    assert match.source_id == "user" and fallback.source_id == original.source_id
    edited = service.save_user_entry("文句", "もんく", (1,), previous=override)
    with pytest.raises(DictionaryError):
        service.remove_user_entry(override)
    service.remove_user_entry(edited)
    result = analyze_request("もんく{文句}", service)
    assert isinstance(result, Analysis) and result.variants[0].match.source_id == "external"


def test_partial_results_and_user_reading_union(tmp_path: Path, words: DictionaryService) -> None:
    path = archive(
        tmp_path / "pitch.zip",
        index("source"),
        [pitch(0, term="工場", reading="こうじょう")],
    )
    words.import_archive(path)
    partial = analyze_request("工場", words)
    assert isinstance(partial, RequestAnalysis) and partial.status == "partial"
    assert [item.status for item in partial.analyses] == ["found", "reading_mismatch"]
    words.save_user_entry("工場", "コウバ", ("LHL",))
    all_readings = analyze_request("工場", words)
    assert isinstance(all_readings, RequestAnalysis) and all_readings.status == "found"
    assert len(all_readings.candidates) == 2 and len(all_readings.candidates[1].facts) == 2
    words.save_user_entry("工場", "はたば", ("HLL",))
    assert analyze_request("工場", words).status == "ambiguous"
    assert analyze_request("こうば{工場}", words).status == "found"
    assert analyze_request("不明", words).status == "reading_not_found"


def test_user_cli_crud_preview_and_json_compatibility(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = ["--data-dir", str(tmp_path / "data"), "--json"]

    def run(code: int, *args: str):
        assert main([*args, *options]) == code
        return json.loads(capsys.readouterr().out)

    assert run(4, "pitch", "analyze", "語")["status"] == "no_reading_dictionary"
    user = ("dictionary", "user")
    preview = run(0, *user, "preview", "仮名", "かな", "--position", "HL")
    assert preview["contours"][0]["following_tone"] is None
    assert run(0, *user, "add", "仮名", "かな", "--position", "HL", "--position", "1")["entry"][
        "positions"
    ] == ["HL", 1]
    assert run(0, "pitch", "analyze", "かな{仮名}")["schema_version"] == 1
    assert run(0, "pitch", "analyze", "仮名")["schema_version"] == 2
    assert run(0, *user, "edit", "仮名", "かな", "--position", "HLL")["status"] == "saved"
    assert run(0, *user, "list")["entries"][0]["positions"] == ["HLL"]
    assert run(0, *user, "remove", "仮名", "かな")["status"] == "removed"
    assert run(0, *user, "list")["entries"] == []


def test_only_the_designated_field_supplies_the_input() -> None:
    assert extract(
        '<img src="違.png"><span class="word-focus">工場</span>[sound:こうば.mp3]', "word-focus"
    ) == ("工場", None)
    assert extract('<span class="word-focus">電源</span>を切る', "word-focus") == (
        "電源を切る",
        None,
    )
    assert extract("[sound:工場.mp3]", "word-focus") == (None, "no_input_in_field")
