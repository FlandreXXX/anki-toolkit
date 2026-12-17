"""Потоковый импорт англоязычного JMdict в XML или gzip."""

import gzip
import re
import zlib
from collections.abc import Callable
from contextlib import nullcontext
from datetime import date
from typing import IO, Literal
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

from anki_toolkit.core.errors import Message

from .archive import CHUNK, MAX_UNPACKED, archive_hash
from .lexical import Gloss, LexicalEntry, Qualifiers, Reading, Sense, Spelling, spelling_keys
from .model import (
    ArchiveIndex,
    ArchiveReport,
    DictionaryError,
    ErrorKind,
    Operation,
    Progress,
    Source,
    Statistics,
    usable_text,
)

DOWNLOAD = "https://www.edrdg.org/pub/Nihongo/JMdict_e.gz"
PROJECT = "https://www.edrdg.org/wiki/JMdict-EDICT_Dictionary_Project.html"
LICENCE = "https://www.edrdg.org/edrdg/licence.html"
ATTRIBUTION = "Словарные данные JMdict предоставлены EDRDG."
CATALOG = Source(
    "jmdict",
    "JMdict",
    PROJECT,
    LICENCE,
    "edrdg",
    DOWNLOAD,
    format="jmdict",
    attribution=ATTRIBUTION,
    capabilities=("readings", "meanings"),
)
_DATE = re.compile(r"\s*JMdict created:\s*(\d{4}-\d{2}-\d{2})\s*")
_MAX_DEPTH = 16
_MAX_ENTRY_BYTES = 1024 * 1024
_LANGUAGE = "http://www.w3.org/XML/1998/namespace lang"


def _invalid(message: str) -> DictionaryError:
    return DictionaryError(ErrorKind.INVALID_ARCHIVE, message, "JMdict")


def _required(parent: Element, key: str) -> str:
    value = parent.findtext(key, "")
    if not usable_text(value):
        raise _invalid(Message("Пустое или некорректное поле {field}.", {"field": key}))
    return value


def _values(parent: Element, key: str) -> list[str]:
    return [node.text for node in parent.findall(key) if node.text]


def _entry(element: Element) -> LexicalEntry:
    identifier = _required(element, "ent_seq")
    if not identifier.isascii() or not identifier.isdecimal():
        raise _invalid("Идентификатор статьи должен быть числовым.")
    spellings = [
        Spelling(
            text=_required(node, "keb"),
            priorities=_values(node, "ke_pri"),
            info=_values(node, "ke_inf"),
        )
        for node in element.findall("k_ele")
    ]
    readings = [
        Reading(
            text=_required(node, "reb"),
            only_kana=node.find("re_nokanji") is not None,
            spellings=_values(node, "re_restr"),
            priorities=_values(node, "re_pri"),
            info=_values(node, "re_inf"),
        )
        for node in element.findall("r_ele")
    ]
    if not readings:
        raise _invalid("В статье отсутствуют чтения.")
    names = {node["text"] for node in spellings}
    kana = {node["text"] for node in readings}
    if any(not names.issuperset(node["spellings"]) for node in readings):
        raise _invalid("Ограничение чтения ссылается на отсутствующее написание.")
    senses: list[Sense] = []
    for node in element.findall("sense"):
        stagk, stagr = _values(node, "stagk"), _values(node, "stagr")
        if not names.issuperset(stagk) or not kana.issuperset(stagr):
            raise _invalid("Ограничение значения ссылается на отсутствующую форму.")
        glosses: list[Gloss] = []
        for gloss in node.findall("gloss"):
            language = gloss.attrib.get(_LANGUAGE, "eng")
            if language in ("eng", "jpn") and gloss.text:
                glosses.append(Gloss(text=gloss.text, language=language, type=gloss.get("g_type")))
        senses.append(
            Sense(
                spellings=stagk,
                readings=stagr,
                misc=_values(node, "misc"),
                dialect=_values(node, "dial"),
                pos=_values(node, "pos"),
                glosses=glosses,
                qualifiers=Qualifiers(
                    fields=_values(node, "field"),
                    notes=_values(node, "s_inf"),
                    references=_values(node, "xref"),
                    antonyms=_values(node, "ant"),
                ),
            )
        )
    return LexicalEntry(id=identifier, spellings=spellings, readings=readings, senses=senses)


class JMdictArchive:
    def __init__(self, stream: IO[bytes], operation: Operation) -> None:
        self.stream = stream
        self.operation = operation
        self.digest, self.size = archive_hash(stream, operation)
        stream.seek(0)
        self.compressed = stream.read(2) == b"\x1f\x8b"
        stream.seek(0)
        # Метаданные выпуска находятся перед корневым элементом.
        with (
            gzip.GzipFile(fileobj=stream, mode="rb") if self.compressed else nullcontext(stream)
        ) as document:
            try:
                header = document.read(128 * 1024)
                marker = re.search(rb"<!--(\s*JMdict created:.*?)-->", header, re.DOTALL)
                stamp = _DATE.fullmatch(marker[1].decode("ascii")) if marker else None
                revision = date.fromisoformat(stamp[1]).isoformat() if stamp else self.digest
            except (OSError, EOFError, ValueError, zlib.error) as error:
                raise _invalid("Не удалось прочитать заголовок выпуска.") from error
        self.index = ArchiveIndex(
            "JMdict",
            revision,
            "jmdict",
            "EDRDG",
            PROJECT,
            None,
            ATTRIBUTION,
            LICENCE,
            True,
            DOWNLOAD,
            DOWNLOAD,
        )

    def scan(
        self,
        consume: Callable[[LexicalEntry], None] | None = None,
        *,
        row_limit: int | None = None,
        phase: Literal["validate", "verify"] | None = "validate",
    ) -> ArchiveReport:
        self.stream.seek(0)
        size = 0
        if phase is not None:
            self.operation.report(Progress(phase, 0, unit="bytes"))
        parser = _JMdictParser(self.operation, consume, row_limit)
        try:
            with (
                gzip.GzipFile(fileobj=self.stream, mode="rb")
                if self.compressed
                else nullcontext(self.stream)
            ) as document:
                while chunk := document.read(CHUNK):
                    self.operation.check()
                    size += len(chunk)
                    if size > MAX_UNPACKED:
                        raise _invalid("Превышен допустимый размер распакованного XML.")
                    if phase is not None:
                        self.operation.report(Progress(phase, size, unit="bytes"))
                    parser.xml.Parse(chunk)
                parser.xml.Parse(b"", True)
                count = len(parser.ids)
        except (expat.ExpatError, OSError, EOFError, zlib.error) as error:
            raise _invalid("Повреждён документ XML или gzip.") from error
        finally:
            # Обработчики Expat ссылаются на parser, а traceback может пережить разбор.
            del parser.xml
            parser.builder = None
            parser.ids.clear()
        if not count:
            raise _invalid("Документ не содержит словарных статей.")
        return ArchiveReport(
            self.index, self.digest, self.size, size, 1, Statistics(count, count, 0, {}, 0), ()
        )


class _JMdictParser:
    def __init__(
        self,
        operation: Operation,
        consume: Callable[[LexicalEntry], None] | None,
        limit: int | None,
    ) -> None:
        self.operation = operation
        self.consume = consume
        self.limit = limit
        self.ids: set[str] = set()
        self.depth = self.rows = self.entry_start = 0
        self.builder: TreeBuilder | None = None
        parser = expat.ParserCreate(namespace_separator=" ")
        parser.StartElementHandler = self.start
        parser.EndElementHandler = self.end
        parser.CharacterDataHandler = self.data
        parser.StartDoctypeDeclHandler = self.doctype
        parser.EntityDeclHandler = self.entity
        parser.ExternalEntityRefHandler = lambda *_: 0
        parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
        # Не раскрываем сущности. Структурные метки JMdict храним по их кодам.
        parser.DefaultHandler = lambda _: None
        parser.SkippedEntityHandler = self.reference
        self.xml = parser

    @staticmethod
    def doctype(name: str, system: str | None, public: str | None, internal: int) -> None:
        if name != "JMdict" or system is not None or public is not None:
            raise _invalid("Недопустимый внешний DTD.")

    @staticmethod
    def entity(
        name: str,
        parameter: int,
        value: str | None,
        base: str | None,
        system: str | None,
        public: str | None,
        notation: str | None,
    ) -> None:
        if (
            parameter
            or value is None
            or any(item is not None for item in (system, public, notation))
        ):
            raise _invalid("Внешние и параметрические сущности запрещены.")

    def start(self, name: str, attrs: dict[str, str]) -> None:
        self.depth += 1
        if self.depth == 1 and name != "JMdict":
            raise _invalid("Ожидался корневой элемент JMdict.")
        if self.depth == 2:
            if name != "entry":
                raise _invalid("Ожидался элемент entry.")
            self.builder = TreeBuilder()
            self.entry_start = self.xml.CurrentByteIndex
        if self.depth > _MAX_DEPTH:
            raise _invalid("Слишком глубоко вложенный XML.")
        if self.builder is not None:
            self.check_entry_size()
            self.builder.start(name, attrs)

    def check_entry_size(self) -> None:
        if self.xml.CurrentByteIndex - self.entry_start > _MAX_ENTRY_BYTES:
            raise _invalid("Слишком большая словарная статья.")

    def data(self, value: str) -> None:
        if self.builder is not None:
            self.check_entry_size()
            self.builder.data(value)

    def reference(self, name: str, parameter: int) -> None:
        if parameter:
            raise _invalid("Параметрические сущности запрещены.")
        self.data(name)

    def end(self, name: str) -> None:
        if self.builder is not None:
            self.check_entry_size()
            self.builder.end(name)
            if self.depth == 2:
                self.operation.check()
                record = _entry(self.builder.close())
                self.builder = None
                if record["id"] in self.ids:
                    raise _invalid("Повторный идентификатор статьи.")
                self.ids.add(record["id"])
                self.rows += 1 + len(spelling_keys(record))
                if self.limit is not None and self.rows > self.limit:
                    raise _invalid("Превышено допустимое число строк поискового индекса.")
                if self.consume is not None:
                    self.consume(record)
        self.depth -= 1
