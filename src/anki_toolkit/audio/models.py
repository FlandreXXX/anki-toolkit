"""Каталог AivisHub и штатное хранилище движка."""

import hashlib
import json
import os
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import Any, BinaryIO
from uuid import UUID

from . import cache
from .transport import (
    CANCELLED_MESSAGE,
    CHUNK,
    MODEL_LIMIT,
    AudioError,
    Notify,
    Progress,
    canonical_endpoint,
    download,
    request,
    upload,
)

HUB = "https://hub.aivis-project.com/aivm-models/"
API = "https://api.aivis-project.com/v1/aivm-models/"
ARCHITECTURES = ("Style-Bert-VITS2", "Style-Bert-VITS2 (JP-Extra)")
AIVMX_HEADER_LIMIT = 100 * 1024**2
MODEL_INFO_TIMEOUT = 60.0
MODEL_ACTION_TIMEOUT = 600.0
Prepared = tuple[Path, dict[str, str], str]
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_METADATA_ERROR = "Некорректные метаданные модели в AivisHub"
_HTTPS = "https://"


def _meaningful(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)


def fingerprint(metadata: Mapping[str, Any]) -> str:
    """Отпечаток метаданных AivisHub, показанных пользователю до установки."""
    payload = json.dumps(metadata, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(payload).hexdigest()


def identifier(value: str) -> str:
    if value.lower().startswith(HUB.lower()):
        value = value[len(HUB) :]
    return str(UUID(value.rstrip("/")))


def _compatible_file(file: Any, uid: str) -> bool:
    if not isinstance(file, dict):
        return False
    raw_uuid = file.get("aivm_model_uuid")
    try:
        file_uid = identifier(raw_uuid) if isinstance(raw_uuid, str) else None
    except ValueError:
        file_uid = None
    return (
        file_uid == uid
        and file.get("model_type") == "AIVMX"
        and file.get("model_format") == "ONNX"
        and file.get("model_architecture") in ARCHITECTURES
    )


def _selected_file(data: Any, uid: str) -> dict[str, Any]:
    if not isinstance(data, dict) or not isinstance(data.get("model_files"), list):
        raise AudioError(
            "model", "Некорректный ответ каталога AivisHub", reason="audioCatalogInvalid"
        )
    for file in data["model_files"]:
        if _compatible_file(file, uid):
            return file
    raise AudioError("model", "В AivisHub нет совместимого AIVMX", reason="audioCatalogMissing")


def _license_fields(selected: dict[str, Any]) -> bool:
    name = selected.get("name")
    version = selected.get("version")
    license_type = selected.get("license_type")
    license_text = selected.get("license_text")
    license_url = selected.get("license_url")
    return (
        _meaningful(name)
        and _meaningful(version)
        and _meaningful(license_type)
        and (license_text is None or isinstance(license_text, str))
        and (
            license_url is None
            or (
                isinstance(license_url, str)
                and license_url.strip().startswith(_HTTPS)
                and len(license_url) <= 2048
            )
        )
    )


def _metadata(selected: dict[str, Any], uid: str) -> dict[str, Any]:
    name = selected.get("name")
    version = selected.get("version")
    license_type = selected.get("license_type")
    license_text = selected.get("license_text")
    license_url = selected.get("license_url")
    file_size = selected.get("file_size")
    checksum = selected.get("checksum")
    if not _license_fields(selected):
        raise AudioError(
            "model",
            f"{_METADATA_ERROR}: имя, версия или лицензия",
            reason="audioHubMetadata",
        )
    if type(file_size) is not int or not 0 < file_size <= MODEL_LIMIT:
        raise AudioError(
            "model",
            f"{_METADATA_ERROR}: недопустимый размер файла",
            reason="audioHubMetadata",
        )
    if not isinstance(checksum, str) or not _SHA256_HEX.fullmatch(checksum):
        raise AudioError(
            "model",
            f"{_METADATA_ERROR}: нет корректной контрольной суммы SHA-256",
            reason="audioHubMetadata",
        )
    metadata = {
        "name": name,
        "version": version,
        "license_type": license_type,
        "license_text": license_text,
        "model_architecture": selected["model_architecture"],
        "file_size": file_size,
        "checksum": checksum,
        "uuid": uid,
        "source": HUB + uid,
    }
    if license_url is not None:
        metadata["license_url"] = license_url.strip()
    return metadata


def catalog(value: str, *, cancel: Event | None = None) -> dict[str, Any]:
    uid = identifier(value)
    data = request(API + uid, public=True, operation="hub", cancel=cancel)
    return _metadata(_selected_file(data, uid), uid)


@dataclass(frozen=True)
class Model:
    uuid: str
    name: str
    version: str
    architecture: str
    license: str | None
    speakers: list[dict[str, Any]]
    loaded: bool
    update_available: bool
    latest_version: str | None
    source: str | None


def _engine_manifest(data: dict[str, Any]) -> dict[str, Any]:
    manifest_data = data["manifest"]
    if not isinstance(manifest_data, dict):
        raise TypeError
    return manifest_data


def _manifest_text(manifest_data: dict[str, Any]) -> tuple[str, str, str]:
    name = manifest_data["name"]
    version = manifest_data["version"]
    model_uuid = manifest_data["uuid"]
    if not (_meaningful(name) and _meaningful(version) and _meaningful(model_uuid)):
        raise ValueError
    return name, version, model_uuid


def _engine_architecture(
    manifest_data: dict[str, Any], data: dict[str, Any], uid: str, model_uuid: str
) -> str:
    architecture = manifest_data["model_architecture"]
    if (
        model_uuid != uid
        or manifest_data["model_format"] != "ONNX"
        or architecture not in ARCHITECTURES
        or type(data["is_loaded"]) is not bool
        or type(data["is_update_available"]) is not bool
    ):
        raise AudioError("model", "Несовместимые данные модели")
    return architecture


def _speaker_languages(manifest_speakers: list[Any]) -> dict[str, Any]:
    languages: dict[str, Any] = {}
    for entry in manifest_speakers:
        if not isinstance(entry, dict) or not isinstance(entry["uuid"], str):
            raise TypeError
        languages[entry["uuid"]] = entry.get("supported_languages")
    return languages


def _speaker_item(item: Any, languages: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(item, dict) or not isinstance(item["speaker"], dict):
        raise TypeError
    speaker = item["speaker"]
    speaker_uuid = speaker["speaker_uuid"]
    speaker_name = speaker["name"]
    styles = speaker["styles"]
    if (
        not isinstance(speaker_uuid, str)
        or not isinstance(speaker_name, str)
        or not isinstance(styles, list)
    ):
        raise TypeError
    return {
        "uuid": speaker_uuid,
        "name": speaker_name,
        "styles": styles,
        "languages": languages.get(speaker_uuid),
    }


def _speakers(manifest_data: dict[str, Any], data: dict[str, Any]) -> list[dict[str, Any]]:
    manifest_speakers = manifest_data["speakers"]
    raw_speakers = data["speakers"]
    if not isinstance(manifest_speakers, list) or not isinstance(raw_speakers, list):
        raise TypeError
    languages = _speaker_languages(manifest_speakers)
    return [_speaker_item(item, languages) for item in raw_speakers]


def _optional_text(mapping: dict[str, Any], key: str) -> str | None:
    value = mapping.get(key)
    if value is not None and not isinstance(value, str):
        raise TypeError
    return value


def _run_callback(callback: Callable[[], None] | None) -> None:
    if callback is not None:
        callback()


def model(data: dict[str, Any], uid: str) -> Model:
    try:
        manifest_data = _engine_manifest(data)
        name, version, model_uuid = _manifest_text(manifest_data)
        architecture = _engine_architecture(manifest_data, data, uid, model_uuid)
        speakers = _speakers(manifest_data, data)
        license_value = _optional_text(manifest_data, "license")
        latest_version = _optional_text(data, "latest_version")
        file_path = _optional_text(data, "file_path")
        return Model(
            uid,
            name,
            version,
            architecture,
            license_value,
            speakers,
            data["is_loaded"],
            data["is_update_available"],
            latest_version,
            file_path,
        )
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
        raise AudioError("model", "Несовместимые данные модели") from exc


def installed(endpoint: str, *, cancel: Event | None = None) -> dict[str, Model]:
    endpoint = canonical_endpoint(endpoint, cancel=cancel)
    data = request(
        endpoint + "/aivm_models",
        timeout=MODEL_INFO_TIMEOUT,
        operation="list",
        cancel=cancel,
    )
    if not isinstance(data, dict):
        raise AudioError("incompatible", "Ожидался каталог AIVMX")
    catalog = {identifier(uid): model(item, uid) for uid, item in data.items()}
    cache.observe_models(endpoint, catalog, complete=True, cancel=cancel)
    return catalog


def _varint(stream: BinaryIO) -> int:
    value = 0
    for shift in range(0, 64, 7):
        byte = stream.read(1)
        if not byte:
            raise ValueError
        value |= (byte[0] & 127) << shift
        if byte[0] < 128:
            return value
    raise ValueError


def _length_field(stream: BinaryIO, end: int) -> tuple[int, int]:
    size = _varint(stream)
    boundary = stream.tell() + size
    if boundary > end:
        raise ValueError
    return size, boundary


def _skip_fixed(stream: BinaryIO, wire: int, end: int) -> None:
    width = 8 if wire == 1 else 4
    if stream.tell() + width > end:
        raise ValueError
    stream.seek(width, 1)


def _fields(stream: BinaryIO, end: int) -> Iterator[tuple[int, int]]:
    # В ModelProto и StringStringEntryProto нужны только поля с длиной;
    # неизвестные целые и фиксированные поля пропускаются по правилам protobuf.
    # Ограничиваем и число полей, чтобы короткие записи не занимали поток надолго.
    for _ in range(65536):
        if stream.tell() == end:
            return
        number, wire = divmod(_varint(stream), 8)
        if not number or wire not in (0, 1, 2, 5) or stream.tell() > end:
            raise ValueError
        if wire == 2:
            size, boundary = _length_field(stream, end)
            yield number, size
            stream.seek(boundary)
        elif wire == 0:
            _varint(stream)
        else:
            _skip_fixed(stream, wire, end)
    raise ValueError


def _metadata_entry(stream: BinaryIO, size: int) -> dict[int, bytes]:
    entry = {}
    for key, length in _fields(stream, stream.tell() + size):
        if key not in (1, 2) or key in entry:
            raise ValueError
        entry[key] = stream.read(length)
    return entry


def _onnx_manifest(stream: BinaryIO) -> bytes:
    # Поле 14 — metadata_props. Граф и веса пропускаются без загрузки в память.
    end = os.fstat(stream.fileno()).st_size
    if end > MODEL_LIMIT:
        raise ValueError
    found = None
    for number, size in _fields(stream, end):
        if number != 14:
            continue
        if size > AIVMX_HEADER_LIMIT:
            raise ValueError
        entry = _metadata_entry(stream, size)
        if entry.get(1) == b"aivm_manifest":
            if found is not None:
                raise ValueError
            found = entry[2]
    if found is None:
        raise ValueError
    return found


def manifest(path: Path) -> dict[str, str]:
    """UUID и версия из метаданных ONNX или заголовка safetensors."""
    try:
        with path.open("rb") as stream:
            size = int.from_bytes(stream.read(8), "little")
            if 0 < size <= AIVMX_HEADER_LIMIT:
                header = json.loads(stream.read(size).decode("utf8"))
                payload = header["__metadata__"]["aivm_manifest"]
            else:
                stream.seek(0)
                payload = _onnx_manifest(stream)
        data = json.loads(payload)
        uid = identifier(data["uuid"])
        version = data["version"]
        if not _meaningful(version):
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise AudioError(
            "model", "Не удалось прочитать манифест AIVMX", reason="audioManifestInvalid"
        ) from exc
    return {"uuid": uid, "version": version}


def _catalog_source(source: str, *, cancel: Event | None = None) -> dict[str, Any] | None:
    if source.lower().startswith(HUB.lower()) or not source.lower().startswith(_HTTPS):
        return catalog(source, cancel=cancel)
    return None


def _download_source(
    url: str,
    listed: dict[str, Any] | None,
    notify: Notify,
    temp: str,
    cancel: Event | None = None,
) -> tuple[Path, dict[str, str]]:
    path = Path(temp) / "download.aivmx"
    if listed is None:
        download(url, path, notify, cancel=cancel)
    else:
        digest = listed.get("checksum")
        size = listed.get("file_size")
        if (
            not isinstance(digest, str)
            or not _SHA256_HEX.fullmatch(digest)
            or type(size) is not int
            or not 0 < size <= MODEL_LIMIT
        ):
            raise AudioError("model", _METADATA_ERROR, reason="audioHubMetadata")
        download(url, path, notify, digest=digest, size=size, cancel=cancel)
    _check_cancel(cancel)
    info = manifest(path)
    if listed and (info["uuid"] != listed["uuid"] or info["version"] != listed["version"]):
        raise AudioError(
            "model", "Манифест модели не совпадает с AivisHub", reason="audioManifestMismatch"
        )
    return path, info


@contextmanager
def prepare(
    source: str,
    notify: Notify,
    *,
    cancel: Event | None = None,
    expected: str | None = None,
) -> Iterator[Prepared]:
    _check_cancel(cancel)
    if not (source.lower().startswith(_HTTPS) or not source.lower().endswith(".aivmx")):
        path = Path(source)
        info = manifest(path)
        with TemporaryDirectory() as temp:
            snapshot = Path(temp) / "source.aivmx"
            _snapshot_local(path, snapshot, cancel)
            if manifest(snapshot) != info:
                raise AudioError("model", "Файл модели изменился при подготовке")
            _check_cancel(cancel)
            yield snapshot, info, source
        return
    listed = _catalog_source(source, cancel=cancel)
    if listed is not None:
        if expected is not None and fingerprint(listed) != expected:
            raise AudioError(
                "model",
                "Данные модели в AivisHub изменились. Проверьте её снова",
                reason="audioHubChanged",
            )
        url = API + listed["uuid"] + "/download?model_type=AIVMX"
        label = listed["source"]
    else:
        url = source
        label = source.split("?")[0]
    with TemporaryDirectory() as temp:
        path, info = _download_source(url, listed, notify, temp, cancel)
        _check_cancel(cancel)
        yield path, info, label


def _snapshot_local(path: Path, snapshot: Path, cancel: Event | None = None) -> None:
    size = 0
    with path.open("rb") as source, snapshot.open("xb") as destination:
        before = os.fstat(source.fileno())
        while chunk := source.read(CHUNK):
            _check_cancel(cancel)
            size += len(chunk)
            if size > MODEL_LIMIT:
                raise AudioError("model", "Нужен непустой файл .aivmx до 2 ГиБ")
            destination.write(chunk)
        after = os.fstat(source.fileno())
    if (
        before.st_dev,
        before.st_ino,
        before.st_size,
        before.st_mtime_ns,
        before.st_ctime_ns,
    ) != (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
        after.st_ctime_ns,
    ):
        raise AudioError("model", "Файл модели изменился при чтении")
    if not size or size != before.st_size:
        raise AudioError("model", "Нужен непустой файл .aivmx до 2 ГиБ")


def install_prepared(
    endpoint: str,
    path: Path,
    info: dict[str, str],
    label: str,
    notify: Notify,
    *,
    check_engine: Callable[[], object] | None = None,
    before_mutation: Callable[[], None] | None = None,
    after_mutation: Callable[[], None] | None = None,
    request_started: Callable[[], None] | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    endpoint = canonical_endpoint(endpoint, cancel=cancel)
    _check_cancel(cancel)
    if check_engine is not None:
        check_engine()
    _check_cancel(cancel)
    before = installed(endpoint, cancel=cancel)
    _check_cancel(cancel)
    cache.invalidate(endpoint, info["uuid"])
    _run_callback(before_mutation)
    _check_cancel(cancel)
    upload(endpoint, path, notify, cancel=cancel, on_start=request_started)
    _run_callback(after_mutation)
    cache.invalidate(endpoint, info["uuid"])
    after = installed(endpoint, cancel=cancel)
    installed_model = after.get(info["uuid"])
    if installed_model is None or installed_model.version != info["version"]:
        raise AudioError("model", "Движок не подтвердил установку модели")
    return {
        "source": label,
        "changed": [asdict(v) for k, v in after.items() if before.get(k) != v],
        "installed": list(after),
    }


def _request_model_action(
    url: str,
    action: str,
    before_mutation: Callable[[], None] | None,
    after_mutation: Callable[[], None] | None,
    cancel: Event | None = None,
    request_started: Callable[[], None] | None = None,
) -> None:
    _check_cancel(cancel)
    if action == "update":
        _run_callback(before_mutation)
        _check_cancel(cancel)
    request(
        url + "/" + action,
        "POST",
        timeout=MODEL_ACTION_TIMEOUT,
        operation=action,
        cancel=cancel,
        on_start=request_started,
    )
    if action == "update":
        _run_callback(after_mutation)


def manage(
    endpoint: str,
    action: str,
    value: str,
    notify: Notify,
    *,
    check_engine: Callable[[], object] | None = None,
    prepared: Prepared | None = None,
    before_mutation: Callable[[], None] | None = None,
    after_mutation: Callable[[], None] | None = None,
    request_started: Callable[[], None] | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    endpoint = canonical_endpoint(endpoint, cancel=cancel)
    _check_cancel(cancel)
    if action == "list":
        return {"models": [asdict(m) for m in installed(endpoint, cancel=cancel).values()]}
    if action == "add":
        if prepared is None:
            raise AudioError("model", "Модель не подготовлена к установке")
        path, info, label = prepared
        return install_prepared(
            endpoint,
            path,
            info,
            label,
            notify,
            check_engine=check_engine,
            before_mutation=before_mutation,
            after_mutation=after_mutation,
            request_started=request_started,
            cancel=cancel,
        )
    uid = identifier(value)
    url = endpoint + "/aivm_models/" + uid
    current = model(request(url, timeout=MODEL_INFO_TIMEOUT, operation="info", cancel=cancel), uid)
    cache.observe_models(endpoint, {uid: current}, complete=False, cancel=cancel)
    if action in ("info", "check"):
        return asdict(current)
    if action == "delete":
        cache.invalidate(endpoint, uid)
        _check_cancel(cancel)
        _run_callback(before_mutation)
        _check_cancel(cancel)
        request(
            url + "/uninstall",
            "DELETE",
            timeout=MODEL_INFO_TIMEOUT,
            operation="delete",
            cancel=cancel,
            on_start=request_started,
        )
        _run_callback(after_mutation)
        if uid in installed(endpoint, cancel=cancel):
            raise AudioError("model", "Удаление модели не подтверждено")
        return {"removed": uid}
    if action not in ("load", "unload", "update"):
        raise AudioError("operation", "Неизвестная операция с моделью")
    notify(Progress("Ожидание ответа движка"))
    if action == "update":
        cache.invalidate(endpoint, uid)
    _request_model_action(url, action, before_mutation, after_mutation, cancel, request_started)
    result = model(request(url, timeout=MODEL_INFO_TIMEOUT, operation="info", cancel=cancel), uid)
    cache.observe_models(endpoint, {uid: result}, complete=False, cancel=cancel)
    if (action == "update" and result.version == current.version) or (
        action != "update" and result.loaded != (action == "load")
    ):
        raise AudioError("model", "Изменение состояния модели не подтверждено")
    return asdict(result)
