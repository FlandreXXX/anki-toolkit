"""Небольшие архивы Yomitan для словарных проверок."""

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
