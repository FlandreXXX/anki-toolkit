"""Небольшие архивы Yomitan и статьи JMdict для словарных проверок."""

import gzip
import json
from pathlib import Path
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

INDEX_URL = "https://dictionary.example/index.json"
DOWNLOAD_URL = "https://dictionary.example/pitch.zip"


def index(revision: str, *, remote: bool = False, title: str = "Словарь") -> dict[str, Any]:
    result: dict[str, Any] = {"title": title, "revision": revision, "format": 3}
    if remote:
        result.update(isUpdatable=True, indexUrl=INDEX_URL, downloadUrl=DOWNLOAD_URL)
    return result


def pitch(
    position: Any = 0, *, term: str = "文句", reading: str = "もんく", **extras: Any
) -> list[Any]:
    return [term, "pitch", {"reading": reading, "pitches": [{"position": position, **extras}]}]


def archive(path: Path, header: Any, rows: Any, **members: Any) -> Path:
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as zipped:
        for name, value in {"index.json": header, "term_meta_bank_1.json": rows, **members}.items():
            zipped.writestr(
                name,
                value
                if isinstance(value, bytes)
                else json.dumps(value, ensure_ascii=False).encode("utf-8"),
            )
    return path


_HEADER = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE JMdict [<!ENTITY arch "archaic"><!ENTITY oK "outdated kanji">]>
<!-- JMdict created: {revision} -->"""
ARTICLE = """<entry><ent_seq>12</ent_seq>
<k_ele><keb>表記</keb><ke_pri>news1</ke_pri></k_ele>
<k_ele><keb>標記</keb><ke_inf>&oK;</ke_inf></k_ele>
<r_ele><reb>ひょうき</reb><re_pri>ichi1</re_pri></r_ele>
<r_ele><reb>しるし</reb><re_restr>標記</re_restr></r_ele>
<r_ele><reb>ひょう</reb><re_nokanji/></r_ele>
<sense><stagr>ひょうき</stagr><gloss>notation</gloss></sense>
<sense><stagk>標記</stagk><stagr>しるし</stagr><misc>&arch;</misc><dial>ksb</dial>
<gloss xml:lang="jpn">しるし</gloss><gloss xml:lang="rus">лишнее</gloss></sense>
<sense><stagr>ひょう</stagr><gloss>sign</gloss></sense></entry>"""


def jmdict_file(path: Path, article: str = ARTICLE, *, date: str = "2026-01-01") -> Path:
    data = (_HEADER.format(revision=date) + f"<JMdict>{article}</JMdict>").encode()
    path.write_bytes(gzip.compress(data) if path.suffix == ".gz" else data)
    return path


READING_ARTICLES = """<entry><ent_seq>30</ent_seq><k_ele><keb>工場</keb></k_ele>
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
