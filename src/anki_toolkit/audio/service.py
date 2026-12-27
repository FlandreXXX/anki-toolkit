"""Операции с одним управляемым процессом на профиль пользователя."""

import json
import os
import socket
import sqlite3
import subprocess
import time
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from http.client import HTTPException
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict
from uuid import uuid4

import psutil

from anki_toolkit.core.config import AudioConfig

from . import models, runtime
from .transport import AudioError, Notify, Progress, request


class Status(TypedDict):
    state: Literal["ready", "external", "stopped", "missing"]
    version: NotRequired[str]
    endpoint: NotRequired[str]
    devices: NotRequired[dict[str, bool]]
    port: NotRequired[int]
    pid: NotRequired[int]
    device: NotRequired[str]
    threads: NotRequired[int]
    executable: NotRequired[str]
    restart_required: NotRequired[bool]


CONTROLS = ("start", "restart", "stop", "install", "update-engine", "remove")
VOICES = ("list", "add", "check", "info", "load", "unload", "update", "delete")


@dataclass(frozen=True)
class Running:
    pid: int
    created: float
    token: str
    executable: str
    port: int
    device: str
    threads: int

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def process(self) -> psutil.Process | None:
        try:
            p = psutil.Process(self.pid)
            if (
                _same_start(p, self.created)
                and Path(p.exe()) == Path(self.executable)
                and p.environ().get("ANKI_TOOLKIT_ENGINE") == self.token
                and self.token
            ):
                return p
        except psutil.NoSuchProcess:
            return None
        return None

    def listening(self, p: psutil.Process) -> bool:
        return any(
            c.status == psutil.CONN_LISTEN and c.laddr == ("127.0.0.1", self.port)
            for c in p.net_connections("tcp4")
        )

    def needs_restart(self, config: AudioConfig) -> bool:
        selected = runtime.discover(config.executable)
        return (config.port, config.device, config.threads) != (
            self.port,
            self.device,
            self.threads,
        ) or (selected is None or Path(selected).resolve() != Path(self.executable))

    def stop(self) -> None:
        if p := self.process():
            p.terminate()
            try:
                p.wait(10)
            except psutil.TimeoutExpired:
                p.kill()
                p.wait(5)
        state().unlink(missing_ok=True)


def state() -> Path:
    return runtime.root() / "process.json"


def _same_start(p: psutil.Process, created: float) -> bool:
    # На Linux create_time() зависит от btime и меняется при коррекции часов;
    # процесс там опознаётся по PID, пути и случайному маркеру окружения.
    return psutil.LINUX or p.create_time() == created


def _pending(token: str) -> psutil.Process | None:
    for p in psutil.process_iter():
        try:
            if p.environ().get("ANKI_TOOLKIT_ENGINE") == token:
                return p
        except psutil.Error:
            continue
    return None


def read(*, persist: bool = True) -> Running | None:
    if not state().exists():
        return None
    run = Running(**json.loads(state().read_text("utf8")))
    if run.pid:
        return run
    p = _pending(run.token)
    if p is None:
        if persist:
            state().unlink(missing_ok=True)
            return None
        try:
            fresh = time.time() - state().stat().st_mtime <= 5
        except OSError:
            fresh = False
        return run if fresh else None
    try:
        run = replace(run, pid=p.pid, created=p.create_time())
    except psutil.NoSuchProcess:
        if persist:
            state().unlink(missing_ok=True)
            return None
        return run
    if persist:
        runtime.save(state(), asdict(run))
    return run


def probe(endpoint: str, timeout: float) -> dict[str, Any]:
    version = request(endpoint + "/version", timeout=timeout)
    if not isinstance(version, str) or not runtime.compatible(version):
        raise AudioError("incompatible", "Ожидается AivisSpeech Engine 1.3.x от 1.3.1")
    manifest = request(endpoint + "/engine_manifest", timeout=timeout)
    devices = request(endpoint + "/supported_devices", timeout=timeout)
    if (
        not isinstance(manifest, dict)
        or manifest.get("uuid") != runtime.ENGINE_ID
        or not isinstance(devices, dict)
        or devices.get("cpu") is not True
        or any(type(devices.get(k)) is not bool for k in ("cuda", "dml"))
    ):
        raise AudioError("incompatible", "API не соответствует AivisSpeech Engine")
    return {"version": version, "devices": devices, "endpoint": endpoint}


def check_port(port: int) -> None:
    with socket.socket() as sock:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise AudioError("port_busy", "Измените audio.port или задайте audio.endpoint") from exc


def ready(run: Running, p: psutil.Process, timeout: float) -> dict[str, Any]:
    if not run.listening(p):
        raise AudioError("starting", "Процесс ещё не слушает порт")
    info = probe(run.endpoint, timeout)
    if not p.is_running() or not run.listening(p):
        raise AudioError("ownership", "Изменился владелец порта")
    with (runtime.root() / "engine.log").open("rb") as stream:
        log = stream.read(4 * 1024**2)
    if run.device == "gpu" and (
        not (info["devices"]["cuda"] or info["devices"]["dml"])
        or b"Using GPU (" not in log
        or b"Using CPU for inference" in log
    ):
        raise AudioError(
            "gpu_unavailable", "GPU не подтверждён. Проверьте драйверы или выберите cpu"
        )
    return info | {
        "state": "ready",
        "pid": run.pid,
        "executable": run.executable,
        "port": run.port,
        "device": run.device,
        "threads": run.threads,
    }


def wait(run: Running, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        p = run.process()
        if not p:
            raise AudioError("crashed", "Движок завершился. Проверьте engine.log и доступ к сети")
        try:
            return ready(run, p, min(timeout, 2))
        except AudioError as exc:
            if exc.kind not in ("starting", "unavailable"):
                raise
            if time.monotonic() >= deadline:
                raise AudioError("timeout", "Истекло ожидание API. Проверьте engine.log") from exc
        time.sleep(0.25)


def start(config: AudioConfig, notify: Notify) -> dict[str, Any]:
    check_port(config.port)
    path = runtime.discover(config.executable)
    current = runtime.active()
    managed = (
        path is not None and current is not None and path.parent.resolve() == current.resolve()
    )
    try:
        info = runtime.inspect(path, probe=True)
        result = launch(config, notify, info)
    except BaseException:
        if managed:
            runtime.finish_update(rollback=True)
        raise
    if managed:
        runtime.finish_update(rollback=False)
    return result


def launch(config: AudioConfig, notify: Notify, info: dict[str, str]) -> dict[str, Any]:
    exe = Path(info["executable"]).resolve()
    token = uuid4().hex
    notify(Progress("Ожидание API. При первом запуске движок скачивает BERT и модели"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("VV_")}
    run = Running(0, 0.0, token, str(exe), config.port, config.device, config.threads)
    runtime.save(state(), asdict(run))
    proc = None
    try:
        with (runtime.root() / "engine.log").open("wb") as log:
            proc = subprocess.Popen(
                [
                    "run",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(config.port),
                    "--use_gpu" if config.device == "gpu" else "--no-use_gpu",
                    "--cpu_num_threads",
                    str(config.threads),
                    "--output_log_utf8",
                    "--disable_sentry",
                ],
                executable=exe,
                cwd=exe.parent,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env | {"ANKI_TOOLKIT_ENGINE": token},
                creationflags=runtime.FLAGS,
                start_new_session=os.name != "nt",
            )
        run = replace(run, pid=proc.pid, created=psutil.Process(proc.pid).create_time())
        runtime.save(state(), asdict(run))
        result = wait(run, config.timeout)
        if result["version"] != info["version"]:
            raise AudioError("incompatible", "Версия API отличается от манифеста")
        return result
    except BaseException:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(10)
        state().unlink(missing_ok=True)
        raise


def local(config: AudioConfig) -> dict[str, Any]:
    try:
        path = runtime.discover(config.executable)
        return {
            "mode": "external" if config.endpoint else "managed",
            "installed": bool(path and path.is_file()),
            "state_file": state().is_file(),
        }
    except (OSError, ValueError, TypeError, AudioError):
        return {"installed": False, "state": "invalid"}


def _execute(config: AudioConfig, action: str, value: str, notify: Notify) -> dict[str, Any]:
    if action not in (*CONTROLS, *VOICES, "status", "discover", "verify", "hub"):
        raise AudioError("operation", "Неизвестная операция")
    if action == "hub":
        return models.catalog(value)
    if action in ("discover", "verify"):
        return runtime.inspect(runtime.discover(config.executable), probe=action == "verify")
    if config.endpoint:
        if action in CONTROLS:
            raise AudioError("external", "Внешним экземпляром управляет владелец")
        info = probe(config.endpoint, config.timeout) | {"state": "external"}
    else:
        info = managed(config, action, notify)
    if action in VOICES:
        if "endpoint" not in info:
            raise AudioError("stopped", "Сначала выполните audio start")
        return models.manage(info["endpoint"], action, value, notify)
    return info


def _cleanup_previous() -> None:
    previous = runtime.root() / "previous"
    if not previous.exists():
        return
    pending = runtime.pointer("previous")
    if pending:
        if runtime.owned(pending):
            runtime.remove(pending)
        elif pending.exists():
            raise AudioError("integrity", "Недействительный указатель установки")
        else:
            pending.with_suffix(runtime.CHECKSUM_SUFFIX).unlink(missing_ok=True)
    previous.unlink()


def _recover_removal() -> dict[str, Any]:
    folder = runtime.pointer("current")
    if folder is None or runtime.owned(folder) or folder.exists():
        raise AudioError("integrity", "Недействительный указатель установки")
    _cleanup_previous()
    (runtime.root() / "current").unlink()
    return {"removed": True}


def installation(action: str, notify: Notify) -> dict[str, Any]:
    if action == "install":
        return runtime.install(notify)
    try:
        folder = runtime.active()
    except AudioError as exc:
        if action == "remove" and exc.kind == "integrity":
            return _recover_removal()
        raise
    if folder is None:
        raise AudioError("missing", "Нет управляемой установки")
    if action != "remove":
        return runtime.install(notify)
    runtime.finish_update(rollback=False)
    folder = runtime.active()
    if folder:
        runtime.remove(folder)
        (runtime.root() / "current").unlink()
    return {"removed": True}


def finalize(run: Running, result: dict[str, Any]) -> None:
    if not (runtime.root() / "previous").exists():
        return
    folder = runtime.active()
    if folder is None or Path(run.executable) != (folder / runtime.RUN).resolve():
        return
    manifest = runtime.inspect(folder / runtime.RUN)
    if result.get("version") != manifest["version"]:
        run.stop()
        runtime.finish_update(rollback=True)
        raise AudioError("incompatible", "Версия API отличается от манифеста")
    runtime.finish_update(rollback=False)


def _live(
    config: AudioConfig, run: Running, process: psutil.Process, action: str
) -> dict[str, Any]:
    result = ready(run, process, min(config.timeout, 5))
    if action == "start":
        finalize(run, result)
    result["restart_required"] = run.needs_restart(config)
    return result


def _idle(config: AudioConfig, run: Running | None) -> dict[str, Any]:
    check_port(config.port)
    if run:
        raise AudioError("crashed", "Процесс завершился или запись устарела. Выполните audio start")
    path = runtime.discover(config.executable)
    if not path or not path.is_file():
        return {"state": "missing"}
    return runtime.inspect(path) | {"state": "stopped"}


def managed(config: AudioConfig, action: str, notify: Notify) -> dict[str, Any]:
    run = read(persist=action != "status")
    process = run.process() if run and run.pid else None
    if action in ("stop", "restart"):
        if run:
            run.stop()
        if action == "stop":
            return {"state": "stopped"}
        return start(config, notify)
    if action in ("install", "update-engine", "remove"):
        if process:
            raise AudioError("running", "Сначала выполните audio stop")
        return installation(action, notify)
    if run and not run.pid:
        return {"state": "starting"}
    if run and process:
        return _live(config, run, process, action)
    if action == "start":
        return start(config, notify)
    return _idle(config, run)


def status(config: AudioConfig) -> Status:
    return Status(**execute(config, "status"))


def execute(
    config: AudioConfig, action: str, value: str = "", *, notify: Notify = lambda _: None
) -> dict[str, Any]:
    try:
        folder = runtime.root()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        if (
            action in ("status", "discover", "hub")
            or (config.endpoint and action not in VOICES)
            or action not in (*CONTROLS, *VOICES, "verify")
        ):
            return _execute(config, action, value, notify)
        database = "voices.sqlite" if action in VOICES else "control.sqlite"
        with closing(sqlite3.connect(folder / database, timeout=2)) as db:
            db.execute("BEGIN IMMEDIATE")
            return _execute(config, action, value, notify)
    except sqlite3.Error as exc:
        raise AudioError("busy", "Не удалось получить блокировку управления") from exc
    except (OSError, HTTPException, psutil.Error, subprocess.SubprocessError) as exc:
        raise AudioError("runtime", f"Ошибка доступа к ресурсу ({type(exc).__name__})") from exc
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError) as exc:
        raise AudioError(
            "invalid", "Проверьте UUID, источник, манифест и формат ответа API"
        ) from exc
