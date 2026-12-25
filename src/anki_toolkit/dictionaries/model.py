"""Контракты локальной словарной подсистемы."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Literal, Required, TypedDict

if TYPE_CHECKING:
    from anki_toolkit.modules.pitch_accent.tones import ContourSemantics

SOURCE_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}")
_UNUSABLE_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]")


class ErrorKind(StrEnum):
    NOT_CONFIGURED = "not_configured"
    STORAGE_MISSING = "storage_missing"
    STORAGE_UNAVAILABLE = "storage_unavailable"
    STORAGE_CORRUPT = "storage_corrupt"
    SCHEMA_UNSUPPORTED = "schema_unsupported"
    BUSY = "busy"
    INVALID_ARCHIVE = "invalid_archive"
    ARCHIVE_MISSING = "archive_missing"
    ARCHIVE_CORRUPT = "archive_corrupt"
    METADATA_MISMATCH = "metadata_mismatch"
    INDEX_MISMATCH = "index_mismatch"
    NETWORK = "network"
    UNSAFE_URL = "unsafe_url"
    INTEGRITY = "integrity"
    CONFLICT = "conflict"
    UNKNOWN_SOURCE = "unknown_source"
    INVALID_INPUT = "invalid_input"
    CANCELLED = "cancelled"


class DictionaryError(Exception):
    def __init__(self, kind: ErrorKind, message: str, location: str | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.location = location

    def to_json(self) -> dict[str, str | None]:
        return {"kind": self.kind, "message": self.message, "location": self.location}


def usable_text(value: str) -> bool:
    return bool(value.strip()) and _UNUSABLE_TEXT.search(value) is None


@dataclass(frozen=True, slots=True)
class Progress:
    phase: Literal["download", "validate", "import", "verify", "rebuild", "scan", "fill"]
    completed: int
    total: int | None = None
    unit: Literal["bytes", "banks", "records", "notes"] = "banks"


@dataclass(frozen=True, slots=True)
class Operation:
    progress: Callable[[Progress], None] | None = None
    cancelled: Callable[[], bool] | None = None

    def check(self) -> None:
        if self.cancelled is not None and self.cancelled():
            raise DictionaryError(ErrorKind.CANCELLED, "Словарная операция отменена.")

    def report(self, event: Progress) -> None:
        self.check()
        if self.progress is not None:
            self.progress(event)
        self.check()


class Pitch(TypedDict, total=False):
    position: Required[int | str]
    tags: list[str]
    nasal: int | list[int]
    devoice: int | list[int]


type Tag = tuple[str, str, int | float, str, int | float]
type SourceFormat = Literal[3, "jmdict", "user", "ninjal", "tatoeba"]
type Capability = Literal["pitch", "readings", "meanings", "frequency"]


@dataclass(frozen=True, slots=True)
class ArchiveIndex:
    title: str
    revision: str
    format: SourceFormat
    author: str | None
    url: str | None
    description: str | None
    attribution: str | None
    license: str | None
    updatable: bool
    index_url: str | None
    download_url: str | None


@dataclass(frozen=True, slots=True)
class Statistics:
    records_read: int
    records_imported: int
    variants: int
    skipped: dict[str, int]
    tags: int


@dataclass(frozen=True, slots=True)
class ArchiveReport:
    index: ArchiveIndex
    sha256: str
    size: int
    unpacked_size: int
    members: int
    statistics: Statistics
    tag_definitions: tuple[Tag, ...]


@dataclass(frozen=True, slots=True)
class Source:
    id: str
    title: str
    origin: str | None
    license: str | None
    channel: Literal["local", "yomitan", "github_release", "edrdg"]
    index_url: str | None = None
    asset: str | None = None
    format: SourceFormat = 3
    attribution: str | None = None
    capabilities: tuple[Capability, ...] = ("pitch",)

    @property
    def capability(self) -> Capability:
        """Первая возможность в прежнем представлении источника."""
        return self.capabilities[0]


@dataclass(frozen=True, slots=True)
class Installation:
    source: Source
    archive: ArchiveReport
    publication: str | None
    imported_at: str
    priority: int
    state: Literal[
        "installed", "archive_missing", "index_missing", "index_mismatch", "index_unavailable"
    ]
    issue: ErrorKind | None = None
    origin_confirmed: bool = False


@dataclass(frozen=True, slots=True)
class ImportResult:
    status: Literal["installed", "unchanged", "rebuilt"]
    installation: Installation


@dataclass(frozen=True, slots=True)
class Match:
    term: str
    reading: str
    pitch: Pitch
    source_id: str
    revision: str
    priority: int
    record_order: int
    variant_order: int
    user_contours: "ContourSemantics | None" = None


@dataclass(frozen=True, slots=True)
class LookupResult:
    status: Literal["match", "not_found", "reading_mismatch", "no_dictionary"]
    matches: tuple[Match, ...] = ()


@dataclass(frozen=True, slots=True)
class UpdateCheck:
    source_id: str
    installed_revision: str | None
    installed_publication: str | None
    external_revision: str | None
    external_publication: str | None
    status: Literal["available", "current", "unknown", "unsupported"]
    error: dict[str, str | None] | None = None


@dataclass(frozen=True, slots=True)
class UpdateResult:
    check: UpdateCheck
    result: ImportResult | None
