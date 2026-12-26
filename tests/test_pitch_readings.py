import json
from pathlib import Path
from unittest.mock import Mock, call, patch

import pytest

from anki_toolkit.cli.main import main
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, Operation
from anki_toolkit.dictionaries.lexical import ReadingFacts, ReadingLookup
from anki_toolkit.dictionaries.model import ErrorKind, LookupResult, Match, Progress
from anki_toolkit.dictionaries.user import UserEntry
from anki_toolkit.modules.pitch_accent import Analysis, RequestAnalysis, analyze_request
from anki_toolkit.modules.pitch_accent.resolution import unique_reading
from tests.dictionary_fixtures import READING_ARTICLES, archive, index, jmdict_file, pitch
from tests.e2e.deck_reference import read_notes


@pytest.fixture
def words(tmp_path: Path) -> DictionaryService:
    service = DictionaryService(tmp_path / "data")
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", READING_ARTICLES))
    return service


@pytest.mark.parametrize(
    ("field", "readings", "reason"),
    [
        ("{工場}", ["こうじょう"], "source_order"),
        ("{事故}", ["じこ"], "reading_commonness"),
        ("*{事故}", ["じこ", "ことゆえ"], "all"),
        ("こうば,こうじょう{工場}", ["こうば", "こうじょう"], "explicit"),
        ("{生}", ["せい"], "source_order"),
        ("{見物}", ["けんぶつ"], "source_order"),
        ("{語}", ["ご"], "only_reading"),
        ("{ご}", ["ご"], "only_reading"),
    ],
)
def test_resolution(words: DictionaryService, field: str, readings: list[str], reason: str) -> None:
    result = analyze_request(field, words)
    assert isinstance(result, RequestAnalysis)
    assert result.reason == reason
    assert result.status == "no_accent_dictionary"
    assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == readings


def test_auto_reports_limited_alternative(words: DictionaryService) -> None:
    result = analyze_request("{事故}", words)
    assert isinstance(result, RequestAnalysis)
    assert [(item.reading, item.decision) for item in result.candidates] == [
        ("じこ", "selected"),
        ("ことゆえ", "limited"),
    ]


@pytest.mark.parametrize(
    ("field", "mode", "schema"),
    [
        ("{語}", "auto", 2),
        ("*{語}", "all", 2),
        ("ご,ことば{語}", "multiple", 2),
        ("ご{語}", None, 1),
    ],
)
def test_cancelled_analysis_preserves_schema(
    field: str, mode: str | None, schema: int, capsys: pytest.CaptureFixture[str]
) -> None:
    with (
        patch.object(DictionaryService, "lookup", side_effect=KeyboardInterrupt),
        patch.object(DictionaryService, "lookup_readings", side_effect=KeyboardInterrupt),
    ):
        assert main(["pitch", "analyze", "--json", field]) == 4
    result = json.loads(capsys.readouterr().out)
    assert result["schema_version"] == schema
    assert result["diagnostic"]["code"] == "cancelled"
    if schema == 2:
        assert (result["mode"], result["term"]) == (mode, "語")
        assert result["candidates"] == result["analyses"] == []


def test_source_priority_breaks_tie_across_dictionary_types(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    lexical = jmdict_file(
        tmp_path / "lexical.gz",
        "<entry><ent_seq>1</ent_seq><k_ele><keb>語</keb></k_ele><r_ele><reb>ご</reb>"
        "</r_ele><sense><gloss>word</gloss></sense></entry>",
    )
    service.import_archive(lexical)
    service.import_archive(
        archive(tmp_path / "pitch.zip", index("1"), [pitch(0, term="語", reading="ことば")]),
        source_id="tones",
    )
    for order, expected in ((("tones", "jmdict"), "ことば"), (("jmdict", "tones"), "ご")):
        service.priority(order)
        result = analyze_request("{語}", service)
        assert isinstance(result, RequestAnalysis)
        assert result.reason == "source_order"
        assert (
            next(item.reading for item in result.candidates if item.decision == "selected")
            == expected
        )


def test_obscure_sense_loses_to_unmarked_reading(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    lexical = jmdict_file(
        tmp_path / "lexical.gz",
        "<entry><ent_seq>1</ent_seq><k_ele><keb>語</keb></k_ele><r_ele><reb>ご</reb></r_ele>"
        "<r_ele><reb>ことば</reb></r_ele><sense><stagr>ご</stagr><misc>obsc</misc>"
        "<gloss>word</gloss></sense><sense><stagr>ことば</stagr><gloss>word</gloss></sense></entry>",
    )
    service.import_archive(lexical)
    result = analyze_request("{語}", service)
    assert isinstance(result, RequestAnalysis)
    assert result.reason == "usage_restriction"
    assert [(item.reading, item.usage, item.decision) for item in result.candidates] == [
        ("ご", "limited", "limited"),
        ("ことば", "unmarked", "selected"),
    ]


@pytest.mark.parametrize(
    ("left_sense", "right_sense", "right_priority", "reason"),
    [
        ("<gloss>word</gloss>", "<gloss>word</gloss>", "news1", "source_order"),
        ("<gloss>word</gloss>", "<gloss>word</gloss>", "", "reading_commonness"),
        (
            "<gloss>word</gloss>",
            "<gloss>word</gloss><gloss>term</gloss>",
            "news1",
            "source_order",
        ),
        (
            "<gloss>word</gloss>",
            "<field>ling</field><gloss>word</gloss>",
            "news1",
            "source_order",
        ),
        (
            "<gloss>word</gloss>",
            "<xref>語・ご</xref><s_inf>less colloquial than ご</s_inf><gloss>word</gloss>",
            "news1",
            "source_order",
        ),
        (
            "<gloss>word</gloss>",
            "<s_inf>less colloquial than ご</s_inf><gloss>word</gloss>",
            "news1",
            "source_order",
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
    assert isinstance(result, RequestAnalysis)
    assert result.reason == reason
    assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == ["ご"]


@pytest.mark.parametrize(
    ("ordinary_priority", "alternative_info", "alternative_priority", "selected"),
    [
        ("news1", "hist", "", ["たび"]),
        ("news1", "dated", "", ["たび"]),
        ("news1", "obs", "", ["たび"]),
        ("nf42", "hist", "", ["たび"]),
        ("nf42", "", "", ["たび"]),
        ("", "sk", "", ["たび"]),
        ("", "", "", ["たび"]),
        ("news1", "dated", "ichi1", ["たび"]),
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
    assert result.candidates[0].usage == "common"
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
    assert isinstance(result, RequestAnalysis)
    assert result.status == "no_accent_dictionary"
    assert result.candidates[0].usage == "conflict"
    assert result.candidates[0].decision == "selected"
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
    assert isinstance(result, RequestAnalysis)
    assert result.status == "found"
    explicit = analyze_request("でんげんをきる{電源を切る}", reopened)
    assert isinstance(explicit, Analysis)
    first, alternative = result.analyses[0].variants
    assert explicit.variants == (first, alternative)
    assert first.contour is not None
    assert first.contour.following_tone is None
    assert alternative.contour is not None
    assert alternative.contour.following_tone == "L"
    assert alternative.contour.downsteps == (2, 5)
    second = service.save_user_entry("電源を切る", "でんげんをきります", (0,))
    for _ in range(2):
        automatic = analyze_request("{電源を切る}", service)
        assert isinstance(automatic, RequestAnalysis)
        assert automatic.status == "found"
        assert automatic.reason == "user_priority"
        assert automatic.analyses[0].parsed is not None
        assert automatic.analyses[0].parsed.reading == entry.reading
    assert analyze_request("*{電源を切る}", service).status == "found"
    with pytest.raises(DictionaryError):
        service.save_user_entry("電源を切る", entry.reading, ("X",), previous=entry)
    assert set(service.user_entries()) == {entry, second}
    service.verify("user")
    service.rebuild("user")
    service.remove_user_entry(entry)
    remaining = analyze_request("{電源を切る}", service)
    assert isinstance(remaining, RequestAnalysis)
    assert remaining.status == "found"
    assert remaining.analyses[0].parsed is not None
    assert remaining.analyses[0].parsed.reading == second.reading

    data = archive(tmp_path / "pitch.zip", index("original"), [pitch(0)])
    service.import_archive(data, source_id="external")
    assert analyze_request("{文句}", service).status == "found"
    original = service.lookup("文句", "もんく").matches[0]
    override = service.save_user_entry("文句", "モンク", ("HLHH",))
    service.priority(("external", "user"))
    match, fallback = service.lookup("文句", "もんく").matches
    assert match.source_id == "user"
    assert fallback.source_id == original.source_id
    restarted = analyze_request("もんく{文句}", DictionaryService(directory))
    assert isinstance(restarted, Analysis)
    assert restarted.variants[0].contour is not None
    assert restarted.variants[0].contour.following_tone == "H"
    edited = service.save_user_entry("文句", "もんく", (1,), previous=override)
    with pytest.raises(DictionaryError):
        service.remove_user_entry(override)
    service.remove_user_entry(edited)
    result = analyze_request("もんく{文句}", service)
    assert isinstance(result, Analysis)
    assert result.variants[0].match.source_id == "external"


def test_user_archive_progress_counts_records(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    service.save_user_entry("語", "ご", (0,))
    events: list[Progress] = []

    service.verify("user", operation=Operation(progress=events.append))

    archive_events = [event for event in events if event.total is not None]
    assert [event.unit for event in archive_events] == ["records", "records"]


def test_batch_installs_atomically_using_the_same_validation(tmp_path: Path) -> None:
    directory = tmp_path / "batch"
    service = DictionaryService(directory)
    entries = (
        UserEntry("Ａ語", "きャ", ("HL",)),
        UserEntry("語", "ささ", (2,)),
    )
    with patch.object(service, "_publish", wraps=service._publish) as publish:
        assert service.save_user_entries(entries) == entries
        assert publish.call_count == 1
    reopened = DictionaryService(directory)
    sequential = DictionaryService(tmp_path / "sequential")
    for entry in entries:
        sequential.save_user_entry(entry.term, entry.reading, entry.positions)
    assert reopened.user_entries() == sequential.user_entries() == entries
    assert reopened.verify("user").archive == sequential.verify("user").archive
    assert reopened.lookup("A語", "きゃ") == sequential.lookup("A語", "きゃ")
    result = analyze_request("きゃ{A語}", reopened)
    assert isinstance(result, Analysis)
    assert result.status == "found"
    assert result.variants[0].contour is not None
    assert result.variants[0].contour.tones == ("H",)
    assert tuple(mora.text for mora in result.morae) == ("きゃ",)
    new = UserEntry("別", "べつ", (0,))
    for rejected, kind in (
        (UserEntry("A語", "きゃ", (0,)), ErrorKind.CONFLICT),
        (UserEntry("Ａ語", "きャ", ("HLL",)), ErrorKind.INVALID_INPUT),
        (new, ErrorKind.CONFLICT),
    ):
        with pytest.raises(DictionaryError) as failure:
            reopened.save_user_entries((new, rejected))
        assert failure.value.kind == kind
        assert reopened.user_entries() == entries
    original = reopened.verify("user")
    with (
        patch(
            "anki_toolkit.dictionaries.storage.save",
            side_effect=DictionaryError(ErrorKind.CANCELLED, "Отмена публикации."),
        ),
        pytest.raises(DictionaryError, match="Отмена публикации"),
    ):
        reopened.save_user_entries((new,))
    assert reopened.user_entries() == entries
    assert reopened.verify("user") == original


def test_partial_results_and_user_reading_union(tmp_path: Path, words: DictionaryService) -> None:
    path = archive(
        tmp_path / "pitch.zip",
        index("source"),
        [pitch(0, term="工場", reading="こうば")],
    )
    words.import_archive(path)
    automatic = analyze_request("{工場}", words)
    assert isinstance(automatic, RequestAnalysis)
    assert automatic.status == "no_accent"
    assert automatic.reason == "source_order"
    assert automatic.analyses[0].parsed is not None
    assert automatic.analyses[0].parsed.reading == "こうじょう"
    partial = analyze_request("こうじょう,こうば{工場}", words)
    assert isinstance(partial, RequestAnalysis)
    assert partial.status == "partial"
    assert [item.status for item in partial.analyses] == ["reading_mismatch", "found"]
    words.save_user_entry("工場", "コウバ", ("LHL",))
    all_readings = analyze_request("{工場}", words)
    assert isinstance(all_readings, RequestAnalysis)
    assert all_readings.status == "found"
    assert len(all_readings.candidates) == 2
    assert {fact.origin for fact in all_readings.candidates[1].facts} == {
        "lexical",
        "pitch",
        "user",
    }
    words.save_user_entry("工場", "はたば", ("HLL",))
    for _ in range(2):
        automatic = analyze_request("{工場}", words)
        assert isinstance(automatic, RequestAnalysis)
        assert automatic.status == "found"
        assert automatic.reason == "user_priority"
        assert automatic.analyses[0].parsed is not None
        assert automatic.analyses[0].parsed.reading == "コウバ"
    assert analyze_request("こうば{工場}", words).status == "found"
    assert analyze_request("{不明}", words).status == "reading_not_found"


def test_user_accent_decides_between_meanings(words: DictionaryService) -> None:
    assert analyze_request("{生}", words).status == "no_accent_dictionary"
    words.save_user_entry("生", "せい", (1,))
    automatic = analyze_request("{生}", words)
    assert isinstance(automatic, RequestAnalysis)
    assert automatic.status == "found"
    assert automatic.reason == "user_priority"
    assert automatic.analyses[0].parsed is not None
    assert automatic.analyses[0].parsed.reading == "せい"
    assert analyze_request("せい{生}", words).status == "found"


@pytest.mark.parametrize(
    ("left_priorities", "right_priorities", "expected", "reason"),
    [
        (("nf42",), ("nf03",), "ことば", "reading_frequency_group"),
        (("nf07",), ("nf07",), "ご", "source_order"),
        (("nf11",), (), "ご", "reading_frequency_group"),
        (("nf42", "nf03"), ("nf04",), "ご", "reading_frequency_group"),
        (("nf99",), ("nf48",), "ことば", "reading_frequency_group"),
        (("nf48",), ("nf99",), "ご", "reading_frequency_group"),
        ((), ("nf1２",), "ご", "source_order"),
        ((), ("nf00",), "ご", "source_order"),
    ],
)
def test_frequency_groups_and_stable_fallback(
    tmp_path: Path,
    left_priorities: tuple[str, ...],
    right_priorities: tuple[str, ...],
    expected: str,
    reason: str,
) -> None:
    service = DictionaryService(tmp_path / "data")
    entries = []
    for identifier, reading, priorities in (
        (1, "ご", left_priorities),
        (2, "ことば", right_priorities),
    ):
        markers = "".join(f"<re_pri>{item}</re_pri>" for item in priorities)
        entries.append(
            f"<entry><ent_seq>{identifier}</ent_seq><k_ele><keb>語</keb></k_ele>"
            f"<r_ele><reb>{reading}</reb>{markers}</r_ele>"
            f"<sense><gloss>word</gloss></sense></entry>"
        )
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", "".join(entries)))
    for _ in range(2):
        result = analyze_request("{語}", service)
        assert isinstance(result, RequestAnalysis)
        assert result.status == "no_accent_dictionary"
        assert result.reason == reason
        assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == [
            expected
        ]


def test_reading_priority_precedes_shared_spelling_priority(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    article = """<entry><ent_seq>1</ent_seq>
    <k_ele><keb>この間</keb><ke_pri>ichi1</ke_pri></k_ele>
    <r_ele><reb>このかん</reb></r_ele>
    <r_ele><reb>このあいだ</reb><re_pri>news1</re_pri></r_ele>
    <sense><gloss>the other day</gloss></sense></entry>"""
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", article))

    result = analyze_request("{この間}", service)
    assert isinstance(result, RequestAnalysis)
    assert result.status == "no_accent_dictionary"
    assert result.reason == "reading_commonness"
    assert [(item.reading, item.decision) for item in result.candidates] == [
        ("このかん", "ambiguous"),
        ("このあいだ", "selected"),
    ]
    assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == [
        "このあいだ"
    ]


@pytest.mark.parametrize("preferred", ["ご", "ことば"])
@pytest.mark.parametrize(
    ("reason", "strong_form", "weak_sense"),
    [
        ("spelling_commonness", "<ke_pri>ichi1</ke_pri>", ""),
        ("spelling_frequency_group", "<ke_pri>nf48</ke_pri>", ""),
        ("usage_restriction", "", "<misc>&arch;</misc>"),
    ],
)
def test_spelling_and_usage_can_choose_either_reading(
    tmp_path: Path, preferred: str, reason: str, strong_form: str, weak_sense: str
) -> None:
    entries = []
    for ordinal, reading in enumerate(("ご", "ことば"), 1):
        strength = strong_form if reading == preferred else ""
        restriction = weak_sense if reading != preferred else ""
        entries.append(
            f"<entry><ent_seq>{ordinal}</ent_seq><k_ele><keb>語</keb>{strength}</k_ele>"
            f"<r_ele><reb>{reading}</reb></r_ele>"
            f"<sense>{restriction}<gloss>word</gloss></sense></entry>"
        )
    service = DictionaryService(tmp_path / "data")
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", "".join(entries)))
    result = analyze_request("{語}", service)
    assert isinstance(result, RequestAnalysis)
    assert result.reason == reason
    assert [item.reading for item in result.candidates if item.decision == "selected"] == [
        preferred
    ]


def test_auto_and_all_skip_unusable_external_readings() -> None:
    dictionary = Mock(spec=DictionaryService)
    dictionary.lookup_readings.return_value = ReadingLookup(
        "found",
        (
            ReadingFacts("yomitan", "1", "abc", origin="pitch"),
            ReadingFacts("yomitan", "1", "せい", origin="pitch"),
        ),
    )
    dictionary.lookup.return_value = LookupResult("no_dictionary")

    automatic = analyze_request("{生}", dictionary)
    assert isinstance(automatic, RequestAnalysis)
    assert automatic.status == "no_accent_dictionary"
    assert [item.reading for item in automatic.candidates if item.decision == "selected"] == [
        "せい"
    ]
    assert automatic.candidates[0].decision == "limited"
    assert dictionary.lookup.call_args_list == [call("生", "せい")]

    dictionary.lookup.reset_mock()
    all_readings = analyze_request("*{生}", dictionary)
    assert isinstance(all_readings, RequestAnalysis)
    assert all_readings.status == "no_accent_dictionary"
    assert [item.reading for item in all_readings.candidates if item.decision == "selected"] == [
        "せい"
    ]
    assert dictionary.lookup.call_args_list == [call("生", "せい")]


def test_auto_and_all_use_the_user_raw_reading_for_equivalent_keys() -> None:
    dictionary = Mock(spec=DictionaryService)
    dictionary.lookup_readings.return_value = ReadingLookup(
        "found",
        (
            ReadingFacts("kanjium", "1", "キゃ", origin="pitch"),
            ReadingFacts("user", "1", "きゃ", origin="user"),
        ),
    )
    dictionary.lookup.return_value = LookupResult(
        "match",
        (Match("仮名", "きゃ", {"position": 0}, "user", "1", 0, 0, 0),),
    )

    for field in ("{仮名}", "*{仮名}"):
        result = analyze_request(field, dictionary)
        assert isinstance(result, RequestAnalysis)
        assert result.status == "found"
        assert len(result.candidates) == 1
        assert result.candidates[0].reading == "きゃ"
        assert result.analyses[0].parsed is not None
        assert result.analyses[0].parsed.reading == "きゃ"
        assert len(result.analyses[0].morae) == 1


def test_candidate_uses_the_next_usable_raw_reading() -> None:
    dictionary = Mock(spec=DictionaryService)
    dictionary.lookup_readings.return_value = ReadingLookup(
        "found",
        (
            ReadingFacts("kanjium", "1", "ノゝ", origin="pitch"),
            ReadingFacts("jmdict", "1", "のゝ", entry_id="1", reading_info=("sk",)),
        ),
    )
    dictionary.lookup.return_value = LookupResult("no_dictionary")

    result = analyze_request("{仮名}", dictionary)
    assert isinstance(result, RequestAnalysis)
    assert result.status == "no_accent_dictionary"
    assert result.candidates[0].reading == "のゝ"
    assert result.analyses[0].parsed is not None
    assert result.analyses[0].parsed.reading == "のゝ"


def test_external_source_named_user_does_not_get_user_priority() -> None:
    dictionary = Mock(spec=DictionaryService)
    dictionary.lookup_readings.return_value = ReadingLookup(
        "found",
        (
            ReadingFacts("user", "pitch-revision", "しょう", origin="pitch"),
            ReadingFacts(
                "jmdict", "lexical-revision", "せい", entry_id="1", reading_priorities=("ichi1",)
            ),
        ),
    )
    dictionary.lookup.return_value = LookupResult("no_dictionary")

    result = analyze_request("{生}", dictionary)
    assert isinstance(result, RequestAnalysis)
    assert result.reason == "reading_commonness"
    assert [item.parsed.reading for item in result.analyses if item.parsed is not None] == ["せい"]


def test_partial_results_do_not_hide_dictionary_errors() -> None:
    dictionary = Mock(spec=DictionaryService)
    dictionary.lookup.side_effect = (
        LookupResult(
            "match",
            (Match("生", "せい", {"position": 1}, "pitch", "1", 0, 0, 0),),
        ),
        DictionaryError(ErrorKind.INDEX_MISMATCH, "Повреждён индекс."),
    )

    result = analyze_request("せい,しょう{生}", dictionary)
    assert isinstance(result, RequestAnalysis)
    assert result.status == "dictionary_error"
    assert [item.status for item in result.analyses] == ["found", "dictionary_unavailable"]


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
    assert (
        run(5, *user, "preview", "仮名", "かな", "--position", "１")["error"]["kind"]
        == "invalid_input"
    )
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


def test_cli_explains_automatic_reading_and_unavailable_dictionary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    args = ["pitch", "analyze", "{工場}", "--data-dir", str(tmp_path)]
    assert main(args) == 4
    error = capsys.readouterr()
    assert error.err.strip() == "Хранилище ещё не создано."
    service = DictionaryService(tmp_path)
    service.save_user_entry("工場", "こうば", (1,))
    service.save_user_entry("工場", "こうじょう", (0,))
    assert main(args) == 0
    report = capsys.readouterr()
    assert "Другие чтения — こうじょう" in report.out
    assert "工場 — こうば" in report.out
    assert "Моры — こ・う・ば" in report.out
    assert not report.err


def test_frequency_uses_pitch_exclusions_but_not_rank(words: DictionaryService) -> None:
    assert unique_reading(words.lookup_readings("事故")) == "じこ"
    assert unique_reading(words.lookup_readings("工場")) is None
    first = ReadingFacts("test", "1", "あく", entry_id="1")
    search = ReadingFacts("test", "1", "すく", entry_id="1", reading_info=("sk",))
    assert unique_reading(ReadingLookup("found", (search, first))) == "あく"


def test_frequency_does_not_choose_between_two_restricted_readings() -> None:
    readings = tuple(
        ReadingFacts("test", "1", kana, entry_id="1", reading_info=("rk",))
        for kana in ("あく", "すく")
    )
    assert unique_reading(ReadingLookup("found", readings)) is None


def test_frequency_rechecks_only_known_readings_after_pos_filter() -> None:
    lookup = ReadingLookup(
        "found",
        (
            ReadingFacts("test", "1", "かれ", entry_id="1"),
            ReadingFacts("test", "1", "かの", entry_id="2"),
            ReadingFacts("test", "1", "あれ", entry_id="3", reading_info=("rk",)),
        ),
    )
    assert unique_reading(lookup) is None
    assert unique_reading(lookup, {"かれ", "あれ"}) == "かれ"
    assert unique_reading(lookup, {"かれ", "かの"}) is None
    assert unique_reading(lookup, {"かれ", "ほか"}) is None
    assert unique_reading(lookup, {"かれ", None}) is None
