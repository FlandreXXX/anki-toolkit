"""Каталог AivisHub и штатное хранилище движка."""

import json
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from .transport import CHUNK, MODEL_LIMIT, AudioError, Notify, Progress, download, request, upload

HUB = "https://hub.aivis-project.com/aivm-models/"
API = "https://api.aivis-project.com/v1/aivm-models/"
ARCHITECTURES = ("Style-Bert-VITS2", "Style-Bert-VITS2 (JP-Extra)")
MODEL_INFO_TIMEOUT = 60.0
MODEL_ACTION_TIMEOUT = 600.0
Prepared = tuple[Path, dict[str, str], str]
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")
_METADATA_ERROR = "Некорректные метаданные модели в AivisHub"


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
        raise AudioError("model", "Некорректный ответ каталога AivisHub")
    for file in data["model_files"]:
        if _compatible_file(file, uid):
            return file
    raise AudioError("model", "В AivisHub нет совместимого AIVMX")


def _license_fields(selected: dict[str, Any]) -> bool:
    name = selected.get("name")
    version = selected.get("version")
    license_type = selected.get("license_type")
    license_text = selected.get("license_text")
    nonempty = isinstance(name, str) and bool(name) and isinstance(version, str) and bool(version)
    return (
        nonempty
        and isinstance(license_type, str)
        and bool(license_type)
        and (license_text is None or isinstance(license_text, str))
    )


def _metadata(selected: dict[str, Any], uid: str) -> dict[str, Any]:
    name = selected.get("name")
    version = selected.get("version")
    license_type = selected.get("license_type")
    license_text = selected.get("license_text")
    file_size = selected.get("file_size")
    checksum = selected.get("checksum")
    if not _license_fields(selected):
        raise AudioError("model", f"{_METADATA_ERROR}: имя, версия или лицензия")
    if type(file_size) is not int or not 0 < file_size <= MODEL_LIMIT:
        raise AudioError("model", f"{_METADATA_ERROR}: недопустимый размер файла")
    if not isinstance(checksum, str) or not _SHA256_HEX.fullmatch(checksum):
        raise AudioError("model", f"{_METADATA_ERROR}: нет корректной контрольной суммы SHA-256")
    return {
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


def catalog(value: str) -> dict[str, Any]:
    uid = identifier(value)
    data = request(API + uid, public=True, operation="hub")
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


def model(data: dict[str, Any], uid: str) -> Model:
    m = data["manifest"]
    if (
        m["uuid"] != uid
        or m["model_format"] != "ONNX"
        or m["model_architecture"] not in ARCHITECTURES
        or type(data["is_loaded"]) is not bool
        or type(data["is_update_available"]) is not bool
    ):
        raise AudioError("model", "Несовместимые данные модели")
    languages = {s["uuid"]: s.get("supported_languages") for s in m["speakers"]}
    speakers = []
    for item in data["speakers"]:
        s = item["speaker"]
        speakers.append(
            {
                "uuid": s["speaker_uuid"],
                "name": s["name"],
                "styles": s["styles"],
                "languages": languages.get(s["speaker_uuid"]),
            }
        )
    return Model(
        uid,
        m["name"],
        m["version"],
        m["model_architecture"],
        m.get("license"),
        speakers,
        data["is_loaded"],
        data["is_update_available"],
        data.get("latest_version"),
        data.get("file_path"),
    )


def installed(endpoint: str) -> dict[str, Model]:
    data = request(endpoint + "/aivm_models", timeout=MODEL_INFO_TIMEOUT, operation="list")
    if not isinstance(data, dict):
        raise AudioError("incompatible", "Ожидался каталог AIVMX")
    return {identifier(uid): model(item, uid) for uid, item in data.items()}


def manifest(path: Path) -> dict[str, str]:
    """UUID и версия из заголовка safetensors-файла AIVMX."""
    try:
        with path.open("rb") as stream:
            size = int.from_bytes(stream.read(8), "little")
            if not 0 < size <= 100 * 1024**2:
                raise ValueError
            header = json.loads(stream.read(size).decode("utf8"))
        data = json.loads(header["__metadata__"]["aivm_manifest"])
        uid = identifier(data["uuid"])
        version = data["version"]
        if not isinstance(version, str) or not version:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise AudioError("model", "Не удалось прочитать манифест AIVMX") from exc
    return {"uuid": uid, "version": version}


def _catalog_source(source: str) -> dict[str, Any] | None:
    if source.lower().startswith(HUB.lower()) or not source.lower().startswith("https://"):
        return catalog(source)
    return None


def _download_source(
    url: str, listed: dict[str, Any] | None, notify: Notify, temp: str
) -> tuple[Path, dict[str, str]]:
    path = Path(temp) / "download.aivmx"
    if listed is None:
        download(url, path, notify)
    else:
        digest = listed.get("checksum")
        size = listed.get("file_size")
        if (
            not isinstance(digest, str)
            or not _SHA256_HEX.fullmatch(digest)
            or type(size) is not int
            or not 0 < size <= MODEL_LIMIT
        ):
            raise AudioError("model", _METADATA_ERROR)
        download(url, path, notify, digest=digest, size=size)
    info = manifest(path)
    if listed and (info["uuid"] != listed["uuid"] or info["version"] != listed["version"]):
        raise AudioError("model", "Манифест модели не совпадает с AivisHub")
    return path, info


@contextmanager
def prepare(source: str, notify: Notify) -> Iterator[Prepared]:
    if not (source.lower().startswith("https://") or not source.lower().endswith(".aivmx")):
        path = Path(source)
        info = manifest(path)
        with TemporaryDirectory() as temp:
            snapshot = Path(temp) / "source.aivmx"
            _snapshot_local(path, snapshot)
            if manifest(snapshot) != info:
                raise AudioError("model", "Файл модели изменился при подготовке")
            yield snapshot, info, source
        return
    listed = _catalog_source(source)
    if listed is not None:
        url = API + listed["uuid"] + "/download?model_type=AIVMX"
        label = listed["source"]
    else:
        url = source
        label = source.split("?")[0]
    with TemporaryDirectory() as temp:
        path, info = _download_source(url, listed, notify, temp)
        yield path, info, label


def _snapshot_local(path: Path, snapshot: Path) -> None:
    size = 0
    with path.open("rb") as source, snapshot.open("xb") as destination:
        before = os.fstat(source.fileno())
        while chunk := source.read(CHUNK):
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


def transfer(endpoint: str, source: str, notify: Notify) -> dict[str, str]:
    with prepare(source, notify) as (path, info, label):
        upload(endpoint, path, notify)
    return info | {"source": label}


def install_prepared(
    endpoint: str,
    path: Path,
    info: dict[str, str],
    label: str,
    notify: Notify,
    *,
    check_engine: Callable[[], object] | None = None,
) -> dict[str, Any]:
    if check_engine is not None:
        check_engine()
    before = installed(endpoint)
    upload(endpoint, path, notify)
    after = installed(endpoint)
    installed_model = after.get(info["uuid"])
    if installed_model is None or installed_model.version != info["version"]:
        raise AudioError("model", "Движок не подтвердил установку модели")
    return {
        "source": label,
        "changed": [asdict(v) for k, v in after.items() if before.get(k) != v],
        "installed": list(after),
    }


def install(
    endpoint: str,
    source: str,
    notify: Notify,
    *,
    check_engine: Callable[[], object] | None = None,
) -> dict[str, Any]:
    with prepare(source, notify) as (path, info, label):
        return install_prepared(endpoint, path, info, label, notify, check_engine=check_engine)


def manage(
    endpoint: str,
    action: str,
    value: str,
    notify: Notify,
    *,
    check_engine: Callable[[], object] | None = None,
    prepared: Prepared | None = None,
) -> dict[str, Any]:
    if action == "list":
        return {"models": [asdict(m) for m in installed(endpoint).values()]}
    if action == "add":
        if prepared is not None:
            path, info, label = prepared
            return install_prepared(endpoint, path, info, label, notify, check_engine=check_engine)
        return install(endpoint, value, notify, check_engine=check_engine)
    uid = identifier(value)
    url = endpoint + "/aivm_models/" + uid
    current = model(request(url, timeout=MODEL_INFO_TIMEOUT, operation="info"), uid)
    if action in ("info", "check"):
        return asdict(current)
    if action == "delete":
        request(url + "/uninstall", "DELETE", timeout=MODEL_INFO_TIMEOUT, operation="delete")
        if uid in installed(endpoint):
            raise AudioError("model", "Удаление модели не подтверждено")
        return {"removed": uid}
    if action not in ("load", "unload", "update"):
        raise AudioError("operation", "Неизвестная операция с моделью")
    notify(Progress("Ожидание ответа движка"))
    request(url + "/" + action, "POST", timeout=MODEL_ACTION_TIMEOUT, operation=action)
    result = model(request(url, timeout=MODEL_INFO_TIMEOUT, operation="info"), uid)
    if (action == "update" and result.version == current.version) or (
        action != "update" and result.loaded != (action == "load")
    ):
        raise AudioError("model", "Изменение состояния модели не подтверждено")
    return asdict(result)
