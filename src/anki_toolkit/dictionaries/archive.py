"""Чтение и проверка недоверенных ZIP-архивов Yomitan."""

import json
import math
import re
import stat
import struct
import unicodedata
import zlib
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import cache
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryFile
from typing import IO, Any, Literal, cast
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from jsonschema import Draft7Validator, ValidationError, validators

from anki_toolkit.core.errors import Message

from .model import (
    ArchiveIndex,
    ArchiveReport,
    DictionaryError,
    ErrorKind,
    Operation,
    Pitch,
    Progress,
    Statistics,
    Tag,
    usable_text,
)

CHUNK = 64 * 1024
MAX_ARCHIVE = 64 * 1024**2
MAX_UNPACKED = 256 * 1024**2
MAX_BANK = 8 * 1024**2
MAX_INDEX = 256 * 1024
MAX_MEMBERS = 1024
MAX_RATIO = 200
MAX_DIRECTORY = 2 * 1024**2
MAX_TAG_BYTES = 4 * 1024**2
MAX_INDEX_ROWS = 1_000_000
_LOCAL_HEADER = struct.Struct("<4s5H3I2H")
_CENTRAL_HEADER = struct.Struct("<4s24x3H12x")
_END = struct.Struct("<4s4H2IH")
_END64 = struct.Struct("<4sQ2H2I4Q")
_INDEX_NAME = "index.json"
_BAD_STREAM = "Размер, CRC или конец потока ZIP не совпадает."
_ZIP_TOO_LARGE = "Превышен допустимый размер ZIP."
_BANK = re.compile(r"(term_meta|tag|term|kanji_meta|kanji)_bank_([1-9]\d{0,8})\.json", re.ASCII)
_SCHEMAS = {
    "term_meta": "term-meta-bank-v3",
    "tag": "tag-bank-v3",
    "term": "term-bank-v3",
    "kanji_meta": "kanji-meta-bank-v3",
    "kanji": "kanji-bank-v3",
}

type Record = tuple[str, str, list[Pitch]]


def _invalid(message: str, location: str | None = None) -> DictionaryError:
    return DictionaryError(ErrorKind.INVALID_ARCHIVE, message, location)


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"дублирующийся ключ {key!r}")
        result[key] = value
    return result


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("число вне конечного диапазона")
    return number


def _reject_constant(value: str) -> Any:
    raise ValueError(f"недопустимая константа {value}")


def _check_unicode(value: Any) -> None:
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, dict):
        for key, item in value.items():
            _check_unicode(key)
            _check_unicode(item)
    elif isinstance(value, list):
        for item in value:
            _check_unicode(item)


def read_json(data: bytes, location: str) -> Any:
    try:
        result = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=_reject_constant,
            parse_float=_finite,
        )
        _check_unicode(result)
    except (ValueError, RecursionError) as error:
        # Сообщение json содержит недоверенный фрагмент; техническая причина — в цепочке.
        raise _invalid("Некорректный UTF-8 или JSON.", location) from error
    return result


@cache
def _schema(name: str) -> Any:
    return json.loads(files(__package__).joinpath("schemas", f"{name}.json").read_bytes())


@cache
def _validator(name: str) -> Any:
    schema = _schema(name)
    Draft7Validator.check_schema(schema)
    _local_references(schema)
    checker = Draft7Validator.TYPE_CHECKER.redefine(
        "integer", lambda _checker, instance: type(instance) is int
    )
    return validators.extend(
        Draft7Validator,
        {"oneOf": _one_of, "anyOf": _any_of},
        type_checker=checker,
    )(schema)


def _local_references(value: Any) -> None:
    if isinstance(value, dict):
        if "$ref" in value and not value["$ref"].startswith("#/"):
            raise RuntimeError("Встроенная схема содержит внешнюю ссылку.")
        if any(key in value for key in ("$dynamicRef", "$recursiveRef")):
            raise RuntimeError("Встроенная схема содержит динамическую ссылку.")
        for item in value.values():
            _local_references(item)
    elif isinstance(value, list):
        for item in value:
            _local_references(item)


def _plain(text: str) -> str:
    """Убрать управляющие символы из недоверенного текста: сообщение идёт в терминал."""
    return "".join(char if char.isprintable() else "?" for char in text)


def _location(error: Any) -> list[str]:
    """Путь ошибки без недоверенных ключей: схема показывает, какое звено взято из данных."""
    steps = list(error.absolute_schema_path)
    shown: list[str] = []
    taken = 0
    position = 0
    while position < len(steps) and taken < len(error.absolute_path):
        step = steps[position]
        # Номер подсхемы у ветви oneOf/anyOf/allOf или у `items`-списка не является звеном пути.
        numbered = position + 1 < len(steps) and isinstance(steps[position + 1], int)
        if step in {"properties", "items"}:
            shown.append(_plain(str(error.absolute_path[taken])))
            taken += 1
        elif step in {"additionalProperties", "patternProperties"}:
            # Ключ открытой карты задают данные, а не схема.
            shown.append("*")
            taken += 1
        position += 2 if numbered else 1
    return shown


def _validate(name: str, value: Any, location: str) -> None:
    root = _bank_error(name, value)
    if root is not None:
        error = _first_error(root)
        _detach_errors(root)
        path = "/".join(_location(error))
        # Сообщение jsonschema содержит само недоверенное значение: в диагностику идут
        # только правило, путь и технический код, а исходная причина остаётся в цепочке.
        raise _invalid(
            Message("Нарушена схема Yomitan: {rule}.", {"rule": _plain(str(error.validator))}),
            f"{location}/{path}" if path else location,
        ) from error


def _exclusive(
    validator: Any, branches: list[Any], value: Any, schema: Any
) -> Iterator[ValidationError]:
    # Для предварительной проверки не нужны циклические деревья context ↔ parent.
    if sum(_accepts(validator.evolve(schema=branch), value) for branch in branches) != 1:
        yield ValidationError("Нарушена исключительность oneOf.")


def _release(error: ValidationError) -> None:
    error.parent = None
    for child in error.context:
        _release(child)


def _accepts(validator: Any, instance: Any) -> bool:
    error = next(validator.iter_errors(instance), None)
    if error is None:
        return True
    _release(error)
    return False


def _discard(errors: list[ValidationError]) -> None:
    for error in errors:
        _release(error)


def _one_of(
    validator: Any, branches: list[Any], instance: Any, schema: Any
) -> Iterator[ValidationError]:
    subschemas = enumerate(branches)
    failures: list[ValidationError] = []
    for index, subschema in subschemas:
        errors = list(validator.descend(instance, subschema, schema_path=index))
        if not errors:
            first_valid = subschema
            break
        failures.extend(errors)
    else:
        yield ValidationError(
            f"{instance!r} is not valid under any of the given schemas",
            context=failures,
        )
        return
    # Успешная ветвь отбрасывает ошибки предыдущих: разрываем их циклы сразу, не дожидаясь GC.
    _discard(failures)
    more_valid = [
        each for _, each in subschemas if _accepts(validator.evolve(schema=each), instance)
    ]
    if more_valid:
        more_valid.append(first_valid)
        reprs = ", ".join(repr(each) for each in more_valid)
        yield ValidationError(f"{instance!r} is valid under each of {reprs}")


def _any_of(
    validator: Any, branches: list[Any], instance: Any, schema: Any
) -> Iterator[ValidationError]:
    failures: list[ValidationError] = []
    for index, subschema in enumerate(branches):
        errors = list(validator.descend(instance, subschema, schema_path=index))
        if not errors:
            _discard(failures)
            return
        failures.extend(errors)
    yield ValidationError(
        f"{instance!r} is not valid under any of the given schemas",
        context=failures,
    )


@cache
def _bank_row(name: str) -> Any:
    bank = _validator(name)
    checker = validators.extend(type(bank), {"oneOf": _exclusive})(bank.schema)
    return checker.evolve(schema=bank.schema["items"])


def _simple_pitch(row: Any) -> bool:
    # Частный случай term-meta-bank-v3. Остальные формы проверяет полная схема.
    match row:
        case [str(), "pitch", {"reading": str(), "pitches": list(pitches)} as data]:
            return len(data) == 2 and all(
                isinstance(item, dict)
                and len(item) == 1
                and type(item.get("position")) is int
                and item["position"] >= 0
                for item in pitches
            )
        case _:
            return False


def _bank_error(name: str, value: Any) -> Any:
    validator = _validator(name)
    if name not in {"term-meta-bank-v3", "term-bank-v3"} or not isinstance(value, list):
        return next(validator.iter_errors(value), None)
    check = _bank_row(name)
    for offset, row in enumerate(value):
        if name == "term-meta-bank-v3" and _simple_pitch(row):
            continue
        if not _accepts(check, row):
            # Сохраняем исходную диагностику, не проверяя повторно предыдущие записи.
            error = next(validator.iter_errors([row]))
            error.path[0] = offset
            return error
    return None


def _detach_errors(error: ValidationError) -> None:
    # jsonschema хранит детей и в context, и в args. Разрываем обратные ссылки,
    # сохраняя абсолютные пути в причине исключения и её вложенных ошибках.
    for child in error.context:
        child.path.extendleft(reversed(error.path))
        child.schema_path.extendleft(reversed(error.schema_path))
        child.parent = None
        _detach_errors(child)


def _first_error(error: ValidationError) -> ValidationError:
    if not error.context or not isinstance(error.instance, list):
        return error
    if len(error.instance) < 2 or not isinstance(error.instance[1], str):
        return error
    # Ветвь oneOf совпавшего типа не сообщает о нарушении `const`, а остальные сообщают.
    # Ветвь опознаётся именно по этому признаку, а не по номеру в закреплённой схеме:
    # при другом порядке вариантов причина отказа не станет чужой.
    rejected = {
        item.relative_schema_path[0]
        for item in error.context
        if item.validator == "const" and list(item.absolute_path)[-1:] == [1]
    }
    branches = {item.relative_schema_path[0] for item in error.context} - rejected
    branch = min(branches, default=None)
    if branch is not None:
        concrete = [
            item
            for item in error.context
            if item.relative_schema_path[0] == branch
            and not (item.validator == "const" and list(item.absolute_path)[-1:] == [1])
        ]
        if concrete:
            return max(concrete, key=lambda item: len(item.absolute_path))
    return error


@cache
def _pitch_validator() -> Any:
    bank = "term-meta-bank-v3"
    branches = _schema(bank)["items"]["oneOf"]
    fields = next(branch["items"] for branch in branches if branch["items"][1]["const"] == "pitch")
    return _validator(bank).evolve(schema=fields[2]["properties"]["pitches"]["items"])


def _valid_position(pitch: Pitch) -> bool:
    position = pitch["position"]
    return not isinstance(position, str) or re.fullmatch("[HL]+", position) is not None


def parse_stored_pitch(data: str) -> Pitch:
    if not isinstance(data, str):
        raise _invalid("Акцент в индексе должен храниться как текст.")
    value = read_json(data.encode("utf-8"), "индекс")
    error = next(_pitch_validator().iter_errors(value), None)
    if error is not None:
        _detach_errors(error)
    if error is not None or not _valid_position(value):
        raise _invalid("Некорректный акцент в индексе.")
    return cast(Pitch, value)


def parse_index(
    data: bytes, location: str = _INDEX_NAME, *, fallback_url: str | None = None
) -> ArchiveIndex:
    document = read_json(data, location)
    if fallback_url is not None and isinstance(document, dict) and "downloadUrl" not in document:
        _validate("index", {**document, "downloadUrl": fallback_url}, location)
    else:
        _validate("index", document, location)
    format_version = document.get("format", document.get("version"))
    if "format" in document and document.get("version", format_version) != format_version:
        raise _invalid("Объявления format и version расходятся.", location)
    if format_version != 3:
        raise _invalid("Поддерживается только формат Yomitan 3.", location)
    if not document["title"].strip() or not document["revision"].strip():
        raise _invalid("Название и ревизия должны быть непустыми.", location)
    updatable = document.get("isUpdatable") is True
    license_name = document.get("license")
    if license_name is not None and not isinstance(license_name, str):
        raise _invalid("Поле license должно быть строкой.", location)
    return ArchiveIndex(
        document["title"],
        document["revision"],
        3,
        document.get("author"),
        document.get("url"),
        document.get("description"),
        document.get("attribution"),
        license_name,
        updatable,
        document.get("indexUrl"),
        document.get("downloadUrl"),
    )


def archive_hash(stream: IO[bytes], operation: Operation) -> tuple[str, int]:
    stream.seek(0)
    total = 0
    digest = sha256()
    while chunk := stream.read(CHUNK):
        operation.check()
        total += len(chunk)
        if total > MAX_ARCHIVE:
            raise _invalid(_ZIP_TOO_LARGE)
        digest.update(chunk)
    return digest.hexdigest(), total


@contextmanager
def stage_file(path: Path, operation: Operation) -> Iterator[IO[bytes]]:
    try:
        with path.open("rb") as source, TemporaryFile("w+b") as staged:
            total = 0
            while chunk := source.read(CHUNK):
                total += len(chunk)
                if total > MAX_ARCHIVE:
                    raise _invalid(_ZIP_TOO_LARGE, str(path))
                staged.write(chunk)
                operation.report(Progress("validate", total, unit="bytes"))
            yield staged
    except OSError as error:
        kind = (
            ErrorKind.ARCHIVE_MISSING
            if isinstance(error, FileNotFoundError)
            else (ErrorKind.STORAGE_UNAVAILABLE)
        )
        raise DictionaryError(
            kind, "Не удалось прочитать или подготовить ZIP.", str(path)
        ) from error


def _member_name(info: ZipInfo) -> str:
    name = info.orig_filename
    parts = name.removesuffix("/").split("/")
    if (
        name != info.filename
        or len(name) > 512
        or "\\" in name
        or ":" in name
        or any(part in {"", ".", ".."} or part.rstrip(" .") != part for part in parts)
        or any(not char.isprintable() for char in name)
    ):
        raise _invalid("Неоднозначный или недопустимый путь в ZIP.", name)
    if stat.S_IFMT(info.external_attr >> 16) not in {0, stat.S_IFREG, stat.S_IFDIR}:
        raise _invalid("Ссылки и специальные файлы в ZIP запрещены.", name)
    return unicodedata.normalize("NFC", name.removesuffix("/")).casefold()


def _check_members(
    stream: IO[bytes], directory_end: int, length: int, count: int, operation: Operation
) -> None:
    stream.seek(directory_end - length)
    for _ in range(count):
        operation.check()
        if directory_end - stream.tell() < _CENTRAL_HEADER.size:
            raise _invalid("Оборван заголовок центрального каталога ZIP.")
        magic, name, extra, comment = _CENTRAL_HEADER.unpack(stream.read(_CENTRAL_HEADER.size))
        if magic != b"PK\x01\x02" or name + extra + comment > directory_end - stream.tell():
            raise _invalid("Некорректная запись центрального каталога ZIP.")
        stream.seek(name + extra + comment, 1)
    if stream.tell() != directory_end:
        raise _invalid("Число объектов в центральном каталоге ZIP не совпадает.")


def _directory_record(tail: bytes) -> tuple[int, int, int, int, int, int]:
    end = len(tail)
    while (offset := tail.rfind(b"PK\x05\x06", 0, end)) >= 0:
        if len(tail) - offset >= _END.size:
            _, disk, directory_disk, local, count, length, _, comment = _END.unpack_from(
                tail, offset
            )
            if len(tail) - offset == _END.size + comment:
                return offset, disk, directory_disk, local, count, length
        end = offset
    raise _invalid("Отсутствует корректный конец центрального каталога ZIP.")


def _check_directory(stream: IO[bytes], size: int, operation: Operation) -> tuple[int, int]:
    # Ограничиваем центральный каталог до выделения памяти под список объектов архива.
    start = max(0, size - (65535 + _END.size + 20 + _END64.size))
    stream.seek(start)
    tail = stream.read()
    offset, disk, directory_disk, local, count, length = _directory_record(tail)
    archive_end = start + offset + _END.size
    if offset >= 20 and tail[offset - 20 : offset - 16] == b"PK\x06\x07":
        zip64_position = offset - 20 - _END64.size
        if zip64_position < 0:
            raise _invalid("Повреждён заголовок ZIP64.")
        magic, _, _, _, disk, directory_disk, local, count, length, _ = _END64.unpack_from(
            tail, zip64_position
        )
        if magic != b"PK\x06\x06":
            raise _invalid("Повреждён заголовок ZIP64.")
        offset = zip64_position
    if disk or directory_disk or local != count or length > start + offset:
        raise _invalid("Некорректное размещение центрального каталога ZIP.")
    if count > MAX_MEMBERS or length > MAX_DIRECTORY:
        raise _invalid("Слишком много объектов или слишком большой центральный каталог ZIP.")
    _check_members(stream, start + offset, length, count, operation)
    return count, archive_end


class _ZipView:
    """Доступ к ZIP без необязательного комментария после проверенной записи конца."""

    def __init__(self, stream: IO[bytes], end: int) -> None:
        self.stream = stream
        self.end = end

    def read(self, size: int = -1) -> bytes:
        remaining = max(0, self.end - self.tell())
        return self.stream.read(remaining if size < 0 else min(size, remaining))

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 2:
            offset, whence = self.end + offset, 0
        return self.stream.seek(offset, whence)

    def tell(self) -> int:
        return self.stream.tell()

    def seekable(self) -> bool:
        return self.stream.seekable()


def _check_paths(seen: dict[str, bool]) -> None:
    for normalized in seen:
        parts = normalized.split("/")
        for depth in range(1, len(parts)):
            prefix = "/".join(parts[:depth])
            if seen.get(prefix) is False:
                raise _invalid("Файл ZIP пересекается с каталогом.", prefix)


class Archive:
    def __init__(self, stream: IO[bytes], zipped: ZipFile, operation: Operation) -> None:
        self.stream = stream
        self.zip = zipped
        self.operation = operation
        self.digest, self.size = archive_hash(stream, operation)
        self.unpacked = 0
        self.names: dict[str, ZipInfo] = {}
        self.banks: list[tuple[str, int, ZipInfo]] = []
        seen: dict[str, bool] = {}
        members = zipped.infolist()
        if len(members) > MAX_MEMBERS:
            raise _invalid("Слишком много объектов в ZIP.")
        if sum(info.file_size for info in members) > MAX_UNPACKED:
            raise _invalid("Превышен суммарный распакованный размер ZIP.")
        for info in members:
            operation.check()
            name = _member_name(info)
            if name in seen:
                raise _invalid("Дублирующееся имя в ZIP.", info.filename)
            seen[name] = info.is_dir()
            if info.flag_bits & 0x41:
                raise _invalid("Зашифрованные данные в ZIP не поддерживаются.", info.filename)
            if info.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                raise _invalid("Метод сжатия ZIP не поддерживается.", info.filename)
            self._register_bank(name, info)
            self.names[info.filename] = info
        _check_paths(seen)
        if _INDEX_NAME not in self.names:
            raise _invalid("Отсутствует index.json.")
        if not any(kind == "term_meta" for kind, _, _ in self.banks):
            raise _invalid("Отсутствуют банки term_meta_bank_*.json.")
        index_bytes = self._read(self.names[_INDEX_NAME], MAX_INDEX)
        self.index = parse_index(index_bytes)
        self.legacy_tags: dict[str, dict[str, Any]] = read_json(index_bytes, _INDEX_NAME).get(
            "tagMeta", {}
        )

    def _register_bank(self, name: str, info: ZipInfo) -> None:
        if not name.startswith("__macosx/") and info.filename.endswith(".json"):
            if matched := _BANK.fullmatch(info.filename):
                self.banks.append((matched[1], int(matched[2]), info))
            elif name != _INDEX_NAME and "_bank_" in name:
                raise _invalid("Неизвестный или неоднозначный банк Yomitan.", info.filename)

    def _seek_data(self, info: ZipInfo) -> None:
        self.stream.seek(info.header_offset)
        header = _LOCAL_HEADER.unpack(self.stream.read(_LOCAL_HEADER.size))
        if header[2] != info.flag_bits or header[3] != info.compress_type:
            raise _invalid("Заголовки ZIP расходятся.", info.filename)
        if not info.flag_bits & 8 and (
            header[6] != info.CRC
            or header[7] not in {info.compress_size, 0xFFFFFFFF}
            or header[8] not in {info.file_size, 0xFFFFFFFF}
        ):
            raise _invalid("Локальный и центральный размеры или CRC ZIP расходятся.", info.filename)
        self.stream.seek(header[-2] + header[-1], 1)

    def _read(self, info: ZipInfo, limit: int, *, keep: bool = True) -> bytes:
        self.operation.check()
        # ZipExtFile обрезает вывод по заявленному file_size. Проверяем поток DEFLATE сами,
        # чтобы фактический размер, конец потока и CRC проверялись независимо от заголовка.
        with self.zip.open(info):
            self._seek_data(info)
            cap = min(limit, info.compress_size * MAX_RATIO, MAX_UNPACKED - self.unpacked)
            if info.file_size > cap:
                raise _invalid("Превышен размер или коэффициент сжатия.", info.filename)
            return self._unpack(info, cap, keep)

    def _chunks(self, info: ZipInfo) -> Iterator[bytes]:
        remaining = info.compress_size
        while remaining:
            self.operation.check()
            chunk = self.stream.read(min(CHUNK, remaining))
            if not chunk:
                raise _invalid("Оборванный поток ZIP.", info.filename)
            remaining -= len(chunk)
            yield chunk

    def _unpack(self, info: ZipInfo, cap: int, keep: bool) -> bytes:
        output = bytearray()
        size = crc = 0
        for data in self._decoded_chunks(info, cap):
            size += len(data)
            crc = zlib.crc32(data, crc)
            if keep:
                output.extend(data)
        if size != info.file_size or crc != info.CRC:
            raise _invalid(_BAD_STREAM, info.filename)
        self.unpacked += size
        return bytes(output)

    def _decoded_chunks(self, info: ZipInfo, remaining: int) -> Iterator[bytes]:
        decoder = zlib.decompressobj(-15) if info.compress_type == ZIP_DEFLATED else None
        for chunk in self._chunks(info):
            try:
                data = decoder.decompress(chunk, remaining + 1) if decoder else chunk
            except zlib.error as error:
                raise _invalid("Повреждён поток DEFLATE.", info.filename) from error
            remaining -= len(data)
            if remaining < 0:
                raise _invalid("Превышен фактический распакованный объём.", info.filename)
            if decoder and (decoder.unused_data or decoder.unconsumed_tail):
                raise _invalid("Лишние данные в потоке DEFLATE.", info.filename)
            yield data
        if decoder and not decoder.eof:
            raise _invalid(_BAD_STREAM, info.filename)

    def _documents(
        self, phase: Literal["validate", "verify"] | None
    ) -> Iterator[tuple[str, ZipInfo, list[Any]]]:
        tag_bytes = 0
        bank_names = {info.filename for _, _, info in self.banks}
        total = len(self.names) - 1
        completed = 0
        if phase is not None:
            self.operation.report(Progress(phase, completed, total))
        for kind, _, info in sorted(self.banks, key=lambda bank: (bank[0], bank[1])):
            if kind == "tag":
                content = self._read(info, min(MAX_BANK, MAX_TAG_BYTES - tag_bytes))
                tag_bytes += len(content)
                document = read_json(content, info.filename)
                del content
            else:
                document = read_json(self._read(info, MAX_BANK), info.filename)
            try:
                _validate(_SCHEMAS[kind], document, info.filename)
            except RecursionError as error:
                raise _invalid("Слишком глубоко вложенный банк.", info.filename) from error
            yield kind, info, document
            del document
            completed += 1
            if phase is not None:
                self.operation.report(Progress(phase, completed, total))
        for name, info in self.names.items():
            if name == _INDEX_NAME or name in bank_names:
                continue
            self._read(info, MAX_UNPACKED, keep=False)
            completed += 1
            if phase is not None:
                self.operation.report(Progress(phase, completed, total))

    def _consume_metadata(
        self,
        document: list[Any],
        info: ZipInfo,
        skipped: Counter[str],
        consume: Callable[[Record], None] | None,
        row_limit: int | None,
    ) -> tuple[int, int]:
        records = variants = 0
        for offset, (term, datatype, data) in enumerate(document):
            self.operation.check()
            if datatype != "pitch":
                skipped[datatype] += 1
                continue
            location = f"{info.filename}/{offset}"
            reading, pitches = data["reading"], cast(list[Pitch], data["pitches"])
            if not usable_text(term) or not usable_text(reading) or not pitches:
                raise _invalid("Непригодное написание, чтение или набор акцентов.", location)
            if not all(map(_valid_position, pitches)):
                raise _invalid("Позиция должна состоять только из H и L.", location)
            records += 1
            variants += len(pitches)
            if row_limit is not None and records + variants > row_limit:
                raise _invalid("Превышено допустимое число строк поискового индекса.", location)
            if consume is not None:
                consume((term, reading, pitches))
        return records, variants

    def scan(
        self,
        consume: Callable[[Record], None] | None = None,
        *,
        row_limit: int | None = None,
        phase: Literal["validate", "verify"] | None = "validate",
    ) -> ArchiveReport:
        records = variants = 0
        skipped: Counter[str] = Counter()
        tags: list[Tag] = [
            (
                name,
                value.get("category", ""),
                value.get("order", 0),
                value.get("notes", ""),
                value.get("score", 0),
            )
            for name, value in self.legacy_tags.items()
        ]
        for kind, info, document in self._documents(phase):
            if kind == "tag":
                tags.extend(cast(Tag, tuple(row)) for row in document)
            elif kind == "term_meta":
                remaining = None if row_limit is None else row_limit - records - variants
                count, positions = self._consume_metadata(
                    document, info, skipped, consume, remaining
                )
                records += count
                variants += positions
            else:
                skipped[kind] += len(document)
            del document
        if not records:
            raise _invalid("Архив не содержит пригодных записей pitch.")
        return ArchiveReport(
            self.index,
            self.digest,
            self.size,
            self.unpacked,
            len(self.names),
            Statistics(
                records + sum(skipped.values()), records, variants, dict(skipped), len(tags)
            ),
            tuple(tags),
        )


@contextmanager
def open_archive(stream: IO[bytes], operation: Operation) -> Iterator[Archive]:
    try:
        stream.seek(0, 2)
        size = stream.tell()
        if size > MAX_ARCHIVE:
            raise _invalid(_ZIP_TOO_LARGE)
        count, archive_end = _check_directory(stream, size, operation)
        # zipfile ищет сигнатуру конца повторно и может принять за неё байты комментария.
        with ZipFile(
            stream if archive_end == size else cast("IO[bytes]", _ZipView(stream, archive_end))
        ) as zipped:
            if len(zipped.infolist()) != count:
                raise _invalid("Число объектов в центральном каталоге ZIP не совпадает.")
            yield Archive(stream, zipped, operation)
    except (BadZipFile, UnicodeError, struct.error, zlib.error, NotImplementedError) as error:
        raise _invalid("Повреждён или не поддерживается ZIP.") from error
