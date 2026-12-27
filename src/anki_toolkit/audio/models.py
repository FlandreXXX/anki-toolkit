"""Каталог AivisHub и штатное хранилище движка."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import UUID

from .transport import AudioError, Notify, Progress, download, request, upload

HUB = "https://hub.aivis-project.com/aivm-models/"
API = "https://api.aivis-project.com/v1/aivm-models/"
ARCHITECTURES = ("Style-Bert-VITS2", "Style-Bert-VITS2 (JP-Extra)")


def identifier(value: str) -> str:
    if value.lower().startswith(HUB.lower()):
        value = value[len(HUB) :]
    return str(UUID(value.rstrip("/")))


def catalog(value: str) -> dict[str, Any]:
    uid = identifier(value)
    data = request(API + uid, public=True)
    for file in data["model_files"]:
        if (
            file["aivm_model_uuid"] == uid
            and file["model_type"] == "AIVMX"
            and file["model_format"] == "ONNX"
            and file["model_architecture"] in ARCHITECTURES
        ):
            return {
                k: file[k]
                for k in (
                    "name",
                    "version",
                    "license_type",
                    "license_text",
                    "model_architecture",
                    "file_size",
                    "checksum",
                )
            } | {"uuid": uid, "source": HUB + uid}
    raise AudioError("model", "В AivisHub нет совместимого AIVMX")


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
    data = request(endpoint + "/aivm_models", timeout=60)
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
    download(
        url,
        path,
        notify,
        digest=listed["checksum"] if listed else None,
        size=listed["file_size"] if listed else None,
    )
    info = manifest(path)
    if listed and (info["uuid"] != listed["uuid"] or info["version"] != listed["version"]):
        raise AudioError("model", "Манифест модели не совпадает с AivisHub")
    return path, info


def transfer(endpoint: str, source: str, notify: Notify) -> dict[str, str]:
    if not (source.lower().startswith("https://") or not source.lower().endswith(".aivmx")):
        path = Path(source)
        info = manifest(path)
        upload(endpoint, path, notify)
        return info | {"source": source}
    listed = _catalog_source(source)
    url = API + listed["uuid"] + "/download?model_type=AIVMX" if listed else source
    with TemporaryDirectory() as temp:
        path, info = _download_source(url, listed, notify, temp)
        upload(endpoint, path, notify)
    return info | {"source": listed["source"] if listed else source.split("?")[0]}


def install(endpoint: str, source: str, notify: Notify) -> dict[str, Any]:
    before = installed(endpoint)
    info = transfer(endpoint, source, notify)
    after = installed(endpoint)
    installed_model = after.get(info["uuid"])
    if installed_model is None or installed_model.version != info["version"]:
        raise AudioError("model", "Движок не подтвердил установку модели")
    return {
        "source": info["source"],
        "changed": [asdict(v) for k, v in after.items() if before.get(k) != v],
        "installed": list(after),
    }


def manage(endpoint: str, action: str, value: str, notify: Notify) -> dict[str, Any]:
    if action == "list":
        return {"models": [asdict(m) for m in installed(endpoint).values()]}
    if action == "add":
        return install(endpoint, value, notify)
    uid = identifier(value)
    url = endpoint + "/aivm_models/" + uid
    current = model(request(url), uid)
    if action in ("info", "check"):
        return asdict(current)
    if action == "delete":
        request(url + "/uninstall", "DELETE", timeout=60)
        if uid in installed(endpoint):
            raise AudioError("model", "Удаление модели не подтверждено")
        return {"removed": uid}
    if action not in ("load", "unload", "update"):
        raise AudioError("operation", "Неизвестная операция с моделью")
    notify(Progress("Ожидание ответа движка"))
    request(url + "/" + action, "POST", timeout=600)
    result = model(request(url), uid)
    if (action == "update" and result.version == current.version) or (
        action != "update" and result.loaded != (action == "load")
    ):
        raise AudioError("model", "Изменение состояния модели не подтверждено")
    return asdict(result)
