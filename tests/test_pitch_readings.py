import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import DictionaryError, DictionaryService
from anki_toolkit.modules.pitch_accent import Analysis, RequestAnalysis, analyze_request
from tests.dictionary_fixtures import archive, index, pitch
from tests.e2e.deck_reference import read_notes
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
<sense><pos>n</pos><gloss>show</gloss></sense></entry>
<entry><ent_seq>34</ent_seq><k_ele><keb>見物</keb></k_ele>
<r_ele><reb>みもの</reb><re_pri>ichi1</re_pri></r_ele>
<sense><pos>adv</pos><gloss>show</gloss></sense></entry>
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
        ("{工場}", ["こうじょう", "こうば"], "same_senses"),
        ("{事故}", ["じこ"], "common_over_limited"),
        ("*{事故}", ["じこ", "ことゆえ"], "all"),
        ("こうば,こうじょう{工場}", ["こうば", "こうじょう"], "explicit"),
        ("{生}", [], "ambiguous"),
        ("{見物}", [], "ambiguous"),
        ("{語}", ["ご"], "only_reading"),
        ("{ご}", ["ご"], "only_reading"),
    ],
)
def test_resolution(words: DictionaryService, field: str, readings: list[str], reason: str) -> None:
    result = analyze_request(field, words)
    assert isinstance(result, RequestAnalysis) and result.reason == reason
    assert result.status == ("no_accent_dictionary" if readings else "ambiguous")
    assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == readings
    if field == "{事故}":
        assert [(item.reading, item.decision) for item in result.candidates] == [
            ("じこ", "selected"),
            ("ことゆえ", "limited"),
        ]


@pytest.mark.parametrize(
    ("left_sense", "right_sense", "right_priority", "reason"),
    [
        ("<gloss>word</gloss>", "<gloss>word</gloss>", "news1", "same_senses"),
        ("<gloss>word</gloss>", "<gloss>word</gloss>", "", "ambiguous"),
        ("<gloss>word</gloss>", "<gloss>word</gloss><gloss>term</gloss>", "news1", "ambiguous"),
        ("<gloss>word</gloss>", "<field>ling</field><gloss>word</gloss>", "news1", "ambiguous"),
        (
            "<gloss>word</gloss>",
            "<xref>語・ご</xref><s_inf>less colloquial than ご</s_inf><gloss>word</gloss>",
            "news1",
            "same_senses",
        ),
        (
            "<gloss>word</gloss>",
            "<s_inf>less colloquial than ご</s_inf><gloss>word</gloss>",
            "news1",
            "ambiguous",
        ),
    ],
)
def test_meanings_between_articles(
    tmp_path: Path, left_sense: str, right_sense: str, right_priority: str, reason: str
) -> None:
    service = DictionaryService(tmp_path / "data")
    articles = []
    for identifier, reading, priority, sense in (
        (1, "ご", "ichi1", left_sense),
        (2, "ことば", right_priority, right_sense),
    ):
        marker = f"<re_pri>{priority}</re_pri>" if priority else ""
        articles.append(
            f"<entry><ent_seq>{identifier}</ent_seq><k_ele><keb>語</keb></k_ele>"
            f"<r_ele><reb>{reading}</reb>{marker}</r_ele>"
            f"<sense><pos>n</pos>{sense}</sense></entry>"
        )
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", "".join(articles)))
    result = analyze_request("{語}", service)
    assert isinstance(result, RequestAnalysis) and result.reason == reason
    expected = ["ご", "ことば"] if reason == "same_senses" else []
    assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == expected


@pytest.mark.parametrize(
    ("ordinary_priority", "alternative_info", "alternative_priority", "selected"),
    [
        ("news1", "hist", "", ["たび"]),
        ("news1", "dated", "", ["たび"]),
        ("news1", "obs", "", ["たび"]),
        ("nf42", "hist", "", ["たび"]),
        ("nf42", "", "", []),
        ("", "sk", "", ["たび"]),
        ("", "", "", []),
        ("news1", "dated", "ichi1", []),
    ],
)
def test_usage_is_evaluated_on_original_forms(
    tmp_path: Path,
    ordinary_priority: str,
    alternative_info: str,
    alternative_priority: str,
    selected: list[str],
) -> None:
    first = f"<re_pri>{ordinary_priority}</re_pri>" if ordinary_priority else ""
    second = f"<re_pri>{alternative_priority}</re_pri>" if alternative_priority else ""
    info = f"<re_inf>{alternative_info}</re_inf>" if alternative_info == "sk" else ""
    misc = f"<misc>{alternative_info}</misc>" if alternative_info and not info else ""
    article = f"""
    <entry><ent_seq>1</ent_seq><k_ele><keb>旅</keb><ke_pri>news1</ke_pri></k_ele>
    <r_ele><reb>タビ</reb><re_inf>sk</re_inf></r_ele>
    <r_ele><reb>たび</reb>{first}</r_ele>
    <r_ele><reb>りょ</reb>{info}{second}</r_ele>
    <sense><stagr>たび</stagr><stagr>タビ</stagr><gloss>trip</gloss></sense>
    <sense><stagr>りょ</stagr>{misc}<gloss>battalion</gloss></sense></entry>
    """
    service = DictionaryService(tmp_path / "data")
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", article))
    result = analyze_request("{旅}", service)
    assert isinstance(result, RequestAnalysis)
    assert [item.reading for item in result.candidates if item.decision == "selected"] == selected
    assert [fact.reading for fact in result.candidates[0].facts] == ["タビ", "たび"]
    assert result.candidates[0].usage == ("common" if ordinary_priority == "news1" else "unmarked")
    all_readings = analyze_request("*{旅}", service)
    assert isinstance(all_readings, RequestAnalysis)
    assert [item.reading for item in all_readings.candidates] == ["タビ", "りょ"]


def test_real_conflict_is_reported_for_a_single_candidate(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    article = """<entry><ent_seq>1</ent_seq>
    <r_ele><reb>ご</reb><re_pri>news1</re_pri></r_ele>
    <sense><misc>hist</misc><gloss>word</gloss></sense></entry>"""
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", article))
    result = analyze_request("{ご}", service)
    assert isinstance(result, RequestAnalysis) and result.status == "ambiguous"
    assert result.candidates[0].usage == "conflict"
    assert analyze_request("*{ご}", service).status == "no_accent_dictionary"


@pytest.mark.parametrize(
    "field",
    [
        "",
        "工場",
        "工 場",
        "{}",
        "{増える}{減る}",
        "留学生が{増える}。",
        "{工場}だ",
        "<b>{工場}</b>",
        "{工場}[sound:工場.mp3]",
        "{工 場}",
        "*,こうば{工場}",
        "こうば,{工場}",
        "こうば,コウバ{工場}",
        "ー,こうば{工場}",
        "ー{工場}",
    ],
)
def test_invalid_request_never_uses_dictionary(field: str) -> None:
    dictionary = Mock(spec=DictionaryService)
    assert analyze_request(field, dictionary).status == "invalid_input"
    assert not dictionary.mock_calls


def test_user_records_override_exact_pairs_and_restore(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    service = DictionaryService(directory)
    assert analyze_request("{電源を切る}", service).status == "no_reading_dictionary"
    assert analyze_request("でんげんをきる{電源を切る}", service).status == "dictionary_unavailable"
    # Синтетические контуры для проверки нескольких падений и неизвестного следующего тона.
    entry = service.save_user_entry("電源を切る", "でんげんをきる", ("LHHLLLL", "HHLLHLLL"))
    assert service.lookup("電源を切る", "でんげんをきる").matches[0].source_id == "user"
    reopened = DictionaryService(directory)
    result = analyze_request("{電源を切る}", reopened)
    assert isinstance(result, RequestAnalysis) and result.status == "found"
    explicit = analyze_request("でんげんをきる{電源を切る}", reopened)
    assert isinstance(explicit, Analysis)
    first, alternative = result.analyses[0].variants
    assert explicit.variants == (first, alternative)
    assert first.contour is not None and first.contour.following_tone is None
    assert alternative.contour is not None and alternative.contour.following_tone == "L"
    assert alternative.contour.downsteps == (2, 5)
    second = service.save_user_entry("電源を切る", "でんげんをきります", (0,))
    assert analyze_request("{電源を切る}", service).status == "ambiguous"
    assert analyze_request("*{電源を切る}", service).status == "found"
    with pytest.raises(DictionaryError):
        service.save_user_entry("電源を切る", entry.reading, ("X",), previous=entry)
    assert set(service.user_entries()) == {entry, second}
    service.verify("user")
    service.rebuild("user")

    data = archive(tmp_path / "pitch.zip", index("original"), [pitch(0)])
    service.import_archive(data, source_id="external")
    assert analyze_request("{文句}", service).status == "reading_not_found"
    original = service.lookup("文句", "もんく").matches[0]
    override = service.save_user_entry("文句", "モンク", ("HLHH",))
    service.priority(("external", "user"))
    match, fallback = service.lookup("文句", "もんく").matches
    assert match.source_id == "user" and fallback.source_id == original.source_id
    restarted = analyze_request("もんく{文句}", DictionaryService(directory))
    assert isinstance(restarted, Analysis)
    assert restarted.variants[0].contour is not None
    assert restarted.variants[0].contour.following_tone == "H"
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
    partial = analyze_request("{工場}", words)
    assert isinstance(partial, RequestAnalysis) and partial.status == "partial"
    assert [item.status for item in partial.analyses] == ["found", "reading_mismatch"]
    words.save_user_entry("工場", "コウバ", ("LHL",))
    all_readings = analyze_request("{工場}", words)
    assert isinstance(all_readings, RequestAnalysis) and all_readings.status == "found"
    assert len(all_readings.candidates) == 2 and len(all_readings.candidates[1].facts) == 2
    words.save_user_entry("工場", "はたば", ("HLL",))
    assert analyze_request("{工場}", words).status == "ambiguous"
    assert analyze_request("こうば{工場}", words).status == "found"
    assert analyze_request("{不明}", words).status == "reading_not_found"


def test_user_accent_does_not_decide_between_meanings(words: DictionaryService) -> None:
    assert analyze_request("{生}", words).status == "ambiguous"
    words.save_user_entry("生", "せい", (1,))
    assert analyze_request("{生}", words).status == "ambiguous"
    assert analyze_request("せい{生}", words).status == "found"


def test_user_cli_crud_preview_and_json_compatibility(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = ["--data-dir", str(tmp_path / "data"), "--json"]

    def run(code: int, *args: str):
        assert main([*args, *options]) == code
        return json.loads(capsys.readouterr().out)

    assert run(4, "pitch", "analyze", "{語}")["status"] == "no_reading_dictionary"
    assert run(5, "pitch", "analyze", "語")["status"] == "invalid_input"
    user = ("dictionary", "user")
    preview = run(0, *user, "preview", "仮名", "かな", "--position", "HL")
    assert preview["contours"][0]["following_tone"] is None
    assert run(0, *user, "add", "仮名", "かな", "--position", "HL", "--position", "1")["entry"][
        "positions"
    ] == ["HL", 1]
    assert run(0, "pitch", "analyze", "かな{仮名}")["schema_version"] == 1
    assert run(0, "pitch", "analyze", "{仮名}")["schema_version"] == 2
    assert run(0, *user, "edit", "仮名", "かな", "--position", "HLL")["status"] == "saved"
    assert run(0, *user, "list")["entries"][0]["positions"] == ["HLL"]
    assert run(0, *user, "remove", "仮名", "かな")["status"] == "removed"
    assert run(0, *user, "list")["entries"] == []


@pytest.mark.parametrize(
    ("note_type", "field", "value", "reason"),
    [
        ("Слова", "Анализ", " {電源を切る}　", None),
        ("Выражения", "Запрос", " {電源を切る}　", None),
        ("Слова", "Анализ", '<span class="word-focus">{工場}</span>', "invalid_input"),
        ("Слова", "Анализ", "", "empty_input"),
        ("Слова", "Анализ", None, "missing_input_field"),
        ("Без назначения", "Запрос", "{工場}", "unmapped_note_type"),
    ],
)
def test_only_the_designated_field_supplies_the_input(
    note_type: str, field: str, value: str | None, reason: str | None
) -> None:
    class Note:
        guid = "id"

        def __init__(self) -> None:
            self.requested: list[str] = []

        def note_type(self) -> dict[str, str]:
            return {"name": note_type}

        def __getitem__(self, key: str) -> str:
            self.requested.append(key)
            fields = {
                "Слово": '<span class="word-focus">増えている</span>',
                "Значение": "こうば{工場}",
            }
            if value is not None:
                fields[field] = value
            return fields[key]

    note = Note()
    collection = Mock()
    collection.get_note.return_value = note
    (result,) = read_notes(collection, [1], {"Слова": "Анализ", "Выражения": "Запрос"})
    assert result["reason"] == reason
    assert result["input"] == (value if reason is None else None)
    assert note.requested == ([] if note_type == "Без назначения" else [field])
