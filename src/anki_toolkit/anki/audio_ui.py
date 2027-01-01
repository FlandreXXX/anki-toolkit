"""Фоновые операции озвучки из окна настроек."""

import platform
import sys
import sysconfig
from base64 import b64encode
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Event
from typing import Any
from zipfile import ZipFile

from anki_toolkit.audio import cache, models
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.core.config import Config
from anki_toolkit.core.speech import Profile
from anki_toolkit.dictionaries.model import Operation
from anki_toolkit.dictionaries.network import PublicTransport

from .card_audio import load_psutil

# Колёса psutil из uv.lock для интерпретатора Anki.
_WHEELS = {
    "darwin-x86_64": (
        "https://files.pythonhosted.org/packages/e7/36/5ee6e05c9bd427237b11b3937ad82bb8ad2752d72c6969314590dd0c2f6e/"
        "psutil-7.2.2-cp36-abi3-macosx_10_9_x86_64.whl",
        "ed0cace939114f62738d808fdcecd4c869222507e266e574799e9c0faa17d486",
        129090,
    ),
    "darwin-arm64": (
        "https://files.pythonhosted.org/packages/80/c4/f5af4c1ca8c1eeb2e92ccca14ce8effdeec651d5ab6053c589b074eda6e1/"
        "psutil-7.2.2-cp36-abi3-macosx_11_0_arm64.whl",
        "1a7b04c10f32cc88ab39cbf606e117fd74721c831c98a27dc04578deb0c16979",
        129859,
    ),
    "x86_64": (
        "https://files.pythonhosted.org/packages/b5/70/5d8df3b09e25bce090399cf48e452d25c935ab72dad19406c77f4e828045/"
        "psutil-7.2.2-cp36-abi3-manylinux2010_x86_64.manylinux_2_12_x86_64.manylinux_2_28_x86_64.whl",
        "076a2d2f923fd4821644f5ba89f059523da90dc9014e85f8e45a5774ca5bc6f9",
        155560,
    ),
    "aarch64": (
        "https://files.pythonhosted.org/packages/63/65/37648c0c158dc222aba51c089eb3bdfa238e621674dc42d48706e639204f/"
        "psutil-7.2.2-cp36-abi3-manylinux2014_aarch64.manylinux_2_17_aarch64.manylinux_2_28_aarch64.whl",
        "b0726cecd84f9474419d67252add4ac0cd9811b04d61123054b9fb6f57df6e9e",
        156997,
    ),
    "win32": (
        "https://files.pythonhosted.org/packages/b4/90/e2159492b5426be0c1fef7acba807a03511f97c5f86b3caeda6ad92351a7/"
        "psutil-7.2.2-cp37-abi3-win_amd64.whl",
        "eb7e81434c8d223ec4a219b5fc1c47d0417b12be7ea866e24fb5ad6e84b3d988",
        137737,
    ),
}


def _install_support(packages: Path, cancel: Event) -> None:
    machine = platform.machine().lower()
    target = {"linux": machine, "darwin": "darwin-" + machine, "win32": "win32"}.get(
        sys.platform, ""
    )
    if (
        target not in _WHEELS
        or sys.implementation.name != "cpython"
        or sysconfig.get_config_var("Py_GIL_DISABLED")
        or sys.maxsize <= 2**32
        or (target == "win32" and machine not in ("amd64", "x86_64"))
    ):
        raise AudioError("psutil", "Для этой платформы нет совместимого компонента psutil")
    url, digest, size = _WHEELS[target]
    operation = Operation(cancelled=cancel.is_set)
    packages.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=packages) as folder, TemporaryFile("w+b") as output:
        PublicTransport().fetch(url, output, size, operation)
        output.seek(0)
        if sha256(output.read()).hexdigest() != digest:
            raise AudioError("psutil", "Не совпала контрольная сумма psutil")
        with ZipFile(output) as wheel:
            wheel.extractall(folder)
        operation.check()
        target_dir = packages / "psutil"
        if target_dir.exists():
            raise AudioError("psutil", "Проверьте установленный psutil и перезапустите Anki")
        (Path(folder) / "psutil").rename(target_dir)


_ACTIONS = {
    "start",
    "stop",
    "restart",
    "install",
    "update-engine",
    "discover",
    "verify",
    "list",
    "hub",
    "add",
    "check",
    "load",
    "unload",
    "update",
    "delete",
}


def _preview(config: Config, args: dict[str, Any], cancel: Event) -> dict[str, Any]:
    from anki_toolkit.audio.generation import GenerationQueue, Request, stop_engines

    text, mode, draft = args.get("text"), args.get("mode"), args.get("profile")
    force = args.get("force", False)
    if (
        not isinstance(mode, str)
        or not isinstance(text, str)
        or not text.strip()
        or not isinstance(draft, dict)
    ):
        raise ValueError("Укажите профиль и текст")
    if type(force) is not bool:
        raise ValueError("Параметр force должен быть логическим")
    profile = Profile().updated(draft)
    request = Request(text, mode, profile=profile, force=force)
    engines: set[str] = set()
    try:
        with GenerationQueue(config, engines=engines, cancel=cancel) as queue:
            recording = queue.submit(request).result()
            with cache.transaction(cancel=cancel) as db:
                source = cache.lookup(db, recording.source, queue.owner)
            if source is None:
                # При очистке мог сохраниться только закреплённый результат карточки.
                recording = queue.submit(replace(request, force=True)).result()
                with cache.transaction(cancel=cancel) as db:
                    source = cache.lookup(db, recording.source, queue.owner)
                if source is None:
                    raise AudioError("cache", "Нет исходника для сравнения. Обновите пример.")

            def track(path: Path) -> dict[str, Any]:
                info, encoded = queue.processor.listenable(path, cancel=cancel)
                return asdict(info) | {"media": b64encode(encoded).decode("ascii")}

            return {"source": track(source[0]), "output": track(recording.path)}
    finally:
        if engines:
            stop_engines(config.audio, engines, cancel=cancel)


def _result(action: str, result: dict[str, Any]) -> dict[str, Any]:
    if action == "list":
        return {
            "models": [
                model | {"source_url": models.HUB + model["uuid"]} for model in result["models"]
            ]
        }
    if action == "hub":
        return {"hub": result | {"fingerprint": models.fingerprint(result)}}
    if action == "check":
        return {"model": result | {"source_url": models.HUB + result["uuid"]}}
    return {"details": result}


def run(config: Config, packages: Path, args: dict[str, Any], cancel: Event) -> dict[str, Any]:
    action = args.get("operation")
    value = args.get("value", "")
    if not isinstance(action, str) or not isinstance(value, str):
        raise ValueError("Недопустимая операция озвучки")
    if action in ("stats", "prune", "clear"):
        return {
            "cache": cache.maintain(
                config.audio.cache_mib * 1024**2,
                prune=action == "prune",
                clear=action == "clear",
                cancel=cancel,
            )
        }
    if action == "support":
        _install_support(packages, cancel)
    try:
        load_psutil(packages)
    except ImportError as exc:
        raise AudioError("psutil", "Установите psutil в user_files/audio") from exc
    from anki_toolkit.audio import service

    if action == "preview":
        return _preview(config, args, cancel)
    if action in ("status", "support"):
        return {
            "engine": service.status(config.audio, cancel=cancel),
            "missing": [tool for tool in ("ffmpeg", "ffprobe") if not which(tool)],
        }
    if action not in _ACTIONS:
        raise ValueError("Неизвестная операция озвучки")
    expected = args.get("expected") if action == "add" else None
    if expected is not None and (not isinstance(expected, str) or not expected):
        raise ValueError("Недопустимое ожидание каталога AivisHub")
    audio = replace(config.audio, executable=None) if action == "discover" else config.audio
    result = service.execute(audio, action, value, cancel=cancel, expected=expected)
    return _result(action, result)
