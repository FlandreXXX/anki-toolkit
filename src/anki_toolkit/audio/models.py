"""Каталог AivisHub и штатное хранилище движка."""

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
    return str(UUID(value.removeprefix(HUB).rstrip("/")))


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


def transfer(endpoint: str, source: str, notify: Notify) -> dict[str, Any] | None:
    info = None
    if source.startswith("https://") or not source.lower().endswith(".aivmx"):
        if source.startswith(HUB) or not source.startswith("https://"):
            info = catalog(source)
            url = API + info["uuid"] + "/download?model_type=AIVMX"
        else:
            url = source
        with TemporaryDirectory() as temp:
            path = Path(temp) / "download.aivmx"
            download(
                url,
                path,
                notify,
                digest=info["checksum"] if info else None,
                size=info["file_size"] if info else None,
            )
            upload(endpoint, path, notify)
    else:
        upload(endpoint, Path(source), notify)
    return info


def install(endpoint: str, source: str, notify: Notify) -> dict[str, Any]:
    before = installed(endpoint)
    info = transfer(endpoint, source, notify)
    after = installed(endpoint)
    if not after:
        raise AudioError("model", "Движок не подтвердил установку")
    if info and (info["uuid"] not in after or after[info["uuid"]].version != info["version"]):
        raise AudioError("model", "Движок не подтвердил версию модели AivisHub")
    return {
        "source": info["source"] if info else source.split("?")[0],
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
