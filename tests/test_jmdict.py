import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path
from typing import IO

import pytest

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, Operation
from anki_toolkit.dictionaries.archive import CHUNK
from anki_toolkit.dictionaries.jmdict import DOWNLOAD, JMdictArchive
from anki_toolkit.dictionaries.storage import INDEX_NAME
from anki_toolkit.modules.pitch_accent import RequestAnalysis, analyze_request

from .dictionary_fixtures import ARTICLE, archive, index, jmdict_file, pitch


def test_confirm_import_uses_detected_id_and_staged_contents(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    service = DictionaryService(directory)
    lexical = jmdict_file(tmp_path / "lexical.data")
    lexical.write_bytes(b" " * 65536 + lexical.read_bytes().split(b"?>", 1)[1])
    assert service.import_archive(lexical).installation.source.id == "jmdict"
    confirmed = []

    def reject(identifier: str) -> bool:
        confirmed.append(identifier)
        return False

    with pytest.raises(DictionaryError) as rejected:
        service.import_archive(lexical, confirm_replace=reject)
    assert rejected.value.kind == ErrorKind.CANCELLED
    misleading_name = archive(tmp_path / "accent.xml", index("r1"), [pitch()])
    original = service.import_archive(misleading_name).installation.source.id
    assert original != "jmdict"
    archive(misleading_name, index("r2"), [pitch(2)])

    def replace(identifier: str) -> bool:
        confirmed.append(identifier)
        archive(misleading_name, index("r3"), [pitch(3)])
        return True

    assert (
        service.import_archive(
            misleading_name, source_id=original, confirm_replace=replace
        ).installation.archive.index.revision
        == "r2"
    )
    assert confirmed == ["jmdict", original]


def test_lexical_lifecycle(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    service = DictionaryService(directory)
    service.import_archive(archive(tmp_path / "pitch.zip", index("a"), [pitch()]), source_id="demo")
    installed = service.lookup("文句", "もんく")
    assert service.lookup("文句", "もんく") == installed
    assert service.lookup_readings("表記").status == "not_found"
    path = jmdict_file(tmp_path / "lexical.xml.gz")
    assert service.verify_archive(path).statistics.variants == 0
    item = service.import_archive(path).installation
    assert item.source.capabilities == ("readings", "meanings")
    assert item.archive.index.format == "jmdict"
    restarted = DictionaryService(directory)
    assert restarted.lookup("文句", "もんく") == installed
    (reading,) = restarted.lookup_readings("表記").readings
    assert (reading.reading, reading.entry_id, reading.spelling_priorities) == (
        "ひょうき",
        "12",
        ("news1",),
    )
    assert reading.reading_priorities == ("ichi1",)
    alternate = restarted.lookup_readings("標記").readings[1]
    assert alternate.reading == "しるし"
    assert alternate.spelling_info == ("oK",)
    ((sense_id, sense),) = alternate.senses
    assert sense_id == 1
    assert sense["misc"] == ["arch"]
    assert sense["dialect"] == ["ksb"]
    assert [gloss["language"] for gloss in sense["glosses"]] == ["jpn"]
    assert [item.reading for item in restarted.lookup_readings("ひょう").readings] == ["ひょう"]
    (kana,) = restarted.lookup_readings("しるし").readings
    assert kana == alternate
    assert [ordinal for ordinal, _ in restarted.lookup_readings("ひょうき").readings[0].senses] == [
        0
    ]
    assert restarted.verify("jmdict") == item
    assert restarted.priority(("jmdict", "demo")) == ("jmdict", "demo")
    with closing(sqlite3.connect(directory / INDEX_NAME, autocommit=True)) as db:
        db.execute("DELETE FROM lexical_keys WHERE term = '表記'")
    with pytest.raises(DictionaryError) as failure:
        restarted.verify("jmdict")
    assert failure.value.kind == ErrorKind.INDEX_MISMATCH
    restarted.rebuild("jmdict")
    assert restarted.lookup_readings("表記").readings[0] == reading
    restarted.remove("jmdict")
    assert restarted.lookup_readings("表記").status == "not_found"


@pytest.mark.parametrize(("qualified", "remove_qualifiers"), [(0, True), (1, True), (0, False)])
def test_current_index_requires_qualified_document(
    tmp_path: Path, qualified: int, remove_qualifiers: bool
) -> None:
    service = DictionaryService(tmp_path / "data")
    source = jmdict_file(
        tmp_path / "lexical.gz",
        """<entry><ent_seq>1</ent_seq><r_ele><reb>ご</reb></r_ele>
        <sense><field>ling</field><s_inf>technical</s_inf><gloss>word</gloss></sense></entry>""",
    )
    installation = service.import_archive(source).installation
    with closing(sqlite3.connect(tmp_path / "data" / INDEX_NAME, autocommit=True)) as db:
        db.execute("UPDATE lexical_entries SET qualified = ?", (qualified,))
        if remove_qualifiers:
            db.execute(
                "UPDATE lexical_entries "
                "SET document = json_remove(document, '$.senses[0].qualifiers')"
            )
        with pytest.raises(DictionaryError) as failure:
            service.verify("jmdict")
        assert failure.value.kind == ErrorKind.INDEX_MISMATCH
    service.rebuild("jmdict")
    (reading,) = service.lookup_readings("ご").readings
    qualifiers = reading.senses[0][1].get("qualifiers")
    assert qualifiers is not None
    assert qualifiers["notes"] == ["technical"]
    assert service.verify("jmdict") == installation


def test_part_of_speech_is_inherited_before_filtering_senses(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    article = """<entry><ent_seq>1</ent_seq><k_ele><keb>生</keb></k_ele>
    <r_ele><reb>せい</reb></r_ele><r_ele><reb>しょう</reb></r_ele>
    <sense><stagr>せい</stagr><pos>n</pos><gloss>life</gloss></sense>
    <sense><stagr>しょう</stagr><gloss>living</gloss></sense></entry>"""
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", article))
    readings = service.lookup_readings("生").readings
    assert [(item.reading, item.senses[0][1]["pos"]) for item in readings] == [
        ("せい", ["n"]),
        ("しょう", ["n"]),
    ]


def test_pitch_index_supplies_exact_reading_candidates(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    source = archive(
        tmp_path / "pitch.zip",
        index("r1"),
        [
            pitch(0, term="Ｔシャツ", reading="てぃーしゃつ"),
            pitch(0, term="PＥTボトル", reading="ぺっとぼとる"),
        ],
    )
    service.import_archive(source, source_id="pitch-only")

    lookup = service.lookup_readings("Tシャツ")

    assert lookup.status == "found"
    assert [
        (item.source_id, item.entry_id, item.reading, item.origin) for item in lookup.readings
    ] == [("pitch-only", None, "てぃーしゃつ", "pitch")]
    analysis = analyze_request("{Tシャツ}", service)
    assert isinstance(analysis, RequestAnalysis)
    assert analysis.status == "found"
    assert analysis.candidates[0].facts[0].source_id == "pitch-only"
    assert service.lookup("PETボトル", "ぺっとぼとる").status == "match"
    assert service.lookup_readings("PETボトル").readings[0].reading == "ぺっとぼとる"
    assert service.lookup_readings("シャツ").status == "not_found"
    assert service.verify("pitch-only").source.id == "pitch-only"
    assert service.lookup("T" * 10_000, "よみ").status == "not_found"


def test_wrong_fullwidth_key_rejected_in_current_jmdict(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    service = DictionaryService(directory)
    article = (
        "<entry><ent_seq>55</ent_seq><k_ele><keb>Ｔシャツ</keb><ke_pri>news1</ke_pri></k_ele>"
        "<k_ele><keb>Tシャツ</keb><ke_pri>ichi1</ke_pri></k_ele>"
        "<r_ele><reb>てぃーしゃつ</reb></r_ele><sense><gloss>T-shirt</gloss></sense></entry>"
    )
    service.import_archive(jmdict_file(tmp_path / "lexical.gz", article))

    with closing(sqlite3.connect(directory / INDEX_NAME, autocommit=True)) as db:
        db.execute("UPDATE lexical_keys SET term = 'Ｔシャツ' WHERE term = 'Tシャツ'")
    with pytest.raises(DictionaryError) as failure:
        service.verify("jmdict")
    assert failure.value.kind == ErrorKind.INDEX_MISMATCH
    service.rebuild("jmdict")

    lookup = service.lookup_readings("Tシャツ")
    assert lookup.status == "found"
    assert [item.reading for item in lookup.readings] == ["てぃーしゃつ"] * 2
    assert {item.spelling_priorities for item in lookup.readings} == {("news1",), ("ichi1",)}
    assert service.verify("jmdict").source.id == "jmdict"


def test_exact_dictionary_lookup_treats_glob_metacharacters_literally(tmp_path: Path) -> None:
    service = DictionaryService(tmp_path / "data")
    terms = ("T*シャツ", "T?シャツ", "P[ET]ボトル", "語")
    source = archive(
        tmp_path / "pitch.zip",
        index("r1"),
        [pitch(0, term=term, reading="よみ") for term in terms],
    )
    service.import_archive(source, source_id="pitch-only")

    assert [service.lookup(term, "よみ").status for term in terms] == ["match"] * len(terms)
    lexical_only = jmdict_file(
        tmp_path / "lexical.xml",
        "<entry><ent_seq>1</ent_seq><k_ele><keb>字</keb></k_ele>"
        "<r_ele><reb>じ</reb></r_ele><sense><gloss>letter</gloss></sense></entry>",
    )
    service.import_archive(lexical_only)
    for metacharacter in ("*", "?", "[", "]"):
        assert service.lookup("語" + metacharacter, "よみ").status == "not_found"
        assert service.lookup_readings("語" + metacharacter).status == "not_found"
        assert service.lookup_readings("字" + metacharacter).status == "not_found"
    assert all(
        service.lookup_readings(query).status == "not_found" for query in ("語?", "[字]", "字*")
    )


def test_missing_variants_for_exact_pitch_row_report_index_mismatch(tmp_path: Path) -> None:
    directory = tmp_path / "data"
    service = DictionaryService(directory)
    source = archive(tmp_path / "pitch.zip", index("r1"), [pitch(0, term="Tシャツ")])
    service.import_archive(source, source_id="pitch-only")

    with closing(sqlite3.connect(directory / INDEX_NAME, autocommit=True)) as db:
        db.execute(
            "DELETE FROM variants WHERE entry = (SELECT id FROM entries WHERE term = 'Tシャツ')"
        )

    with pytest.raises(DictionaryError) as failure:
        service.lookup_readings("Tシャツ")
    assert failure.value.kind == ErrorKind.INDEX_MISMATCH


def test_remote_revisions_and_failed_replacement(tmp_path: Path) -> None:
    first = jmdict_file(tmp_path / "first.gz").read_bytes()
    next_revision = jmdict_file(tmp_path / "next.gz", date="2026-01-02").read_bytes()
    damaged = jmdict_file(tmp_path / "bad.gz", ARTICLE * 2, date="2026-01-03").read_bytes()

    class Transport:
        data = first

        def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None:
            assert url == DOWNLOAD
            assert limit >= len(self.data)
            operation.check()
            target.write(self.data)

    transport = Transport()
    service = DictionaryService(tmp_path / "data", _transport=transport)
    assert service.install("jmdict").installation.archive.index.revision == "2026-01-01"
    assert service.lookup("表記", "ひょうき").status == "no_dictionary"
    transport.data = next_revision
    assert service.check_updates("jmdict")[0].status == "available"
    update = service.update("jmdict")
    assert update.result is not None
    assert update.result.installation.archive.index.revision == "2026-01-02"
    assert service.check_updates("jmdict")[0].status == "current"
    transport.data = damaged
    with pytest.raises(DictionaryError) as failure:
        service.update("jmdict")
    assert failure.value.kind == ErrorKind.INVALID_ARCHIVE
    assert service.verify("jmdict") == update.result.installation
    assert service.lookup_readings("表記").readings[0].revision == "2026-01-02"
    path = jmdict_file(tmp_path / "local.xml", date="2026-01-04")
    with pytest.raises(DictionaryError) as cancelled:
        service.import_archive(
            path,
            replace_existing=True,
            operation=Operation(
                progress=lambda event: abort() if event.phase == "import" else None
            ),
        )
    assert cancelled.value.kind == ErrorKind.CANCELLED
    assert service.verify("jmdict") == update.result.installation


def test_same_date_replacement_requires_explicit_consent(tmp_path: Path) -> None:
    first = jmdict_file(tmp_path / "first.gz").read_bytes()
    replacement = jmdict_file(tmp_path / "replacement.gz", ARTICLE.replace("notation", "variant"))
    assert replacement.read_bytes() != first

    class Transport:
        data = first

        def fetch(self, url: str, target: IO[bytes], limit: int, operation: Operation) -> None:
            target.write(self.data)

    transport = Transport()
    service = DictionaryService(tmp_path / "data", _transport=transport)
    original = service.install("jmdict").installation
    transport.data = replacement.read_bytes()
    denied = service.update("jmdict")
    assert denied.result is None
    assert denied.check.error is not None
    assert denied.check.error["kind"] == ErrorKind.CONFLICT
    assert service.verify("jmdict") == original
    accepted = service.update("jmdict", replace_same_revision=True)
    assert accepted.check.error == denied.check.error
    assert accepted.result is not None
    assert accepted.result.installation.archive.sha256 != original.archive.sha256
    assert service.verify("jmdict") == accepted.result.installation


def abort() -> None:
    raise DictionaryError(ErrorKind.CANCELLED, "Прервано для проверки отката.")


def test_jmdict_checks_cancellation_between_unreported_chunks() -> None:
    entry = (
        b"<entry><ent_seq>1</ent_seq><r_ele><reb>go</reb></r_ele>"
        b"<sense><gloss>word</gloss></sense></entry>"
    )
    document = b"<JMdict>" + entry + b" " * (CHUNK * 2) + b"</JMdict>"
    archive = JMdictArchive(BytesIO(document), Operation())
    checks = 0

    def cancelled() -> bool:
        nonlocal checks
        checks += 1
        return checks > 2

    archive.operation = Operation(cancelled=cancelled)
    with pytest.raises(DictionaryError) as failure:
        archive.scan(phase=None)
    assert failure.value.kind == ErrorKind.CANCELLED


@pytest.mark.parametrize(
    ("doctype", "message"),
    [
        ('<!DOCTYPE JMdict SYSTEM "https://example.invalid/jmdict.dtd">', "внешний DTD"),
        (
            '<!DOCTYPE JMdict [<!ENTITY mark SYSTEM "https://example.invalid/entity">]>',
            "Внешние и параметрические сущности",
        ),
        ('<!DOCTYPE JMdict [<!ENTITY % mark "invalid">]>', "Внешние и параметрические сущности"),
    ],
)
def test_jmdict_rejects_external_dtd_and_nonlocal_entities(
    tmp_path: Path, doctype: str, message: str
) -> None:
    file = tmp_path / "source.xml"
    document = (
        "<JMdict><entry><ent_seq>1</ent_seq><r_ele><reb>ご</reb></r_ele>"
        "<sense><gloss>word</gloss></sense></entry></JMdict>"
    )
    service = DictionaryService(None)
    file.write_text(document, encoding="utf-8")
    assert service.verify_archive(file).statistics.records_imported == 1
    file.write_text(doctype + document, encoding="utf-8")
    with pytest.raises(DictionaryError, match=message) as failure:
        service.verify_archive(file)
    assert failure.value.kind == ErrorKind.INVALID_ARCHIVE
