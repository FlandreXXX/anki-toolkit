"""Операции с одним управляемым процессом на профиль пользователя."""

import errno
import hashlib
import json
import math
import os
import re
import socket
import sqlite3
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import asdict, dataclass, field, replace
from http.client import HTTPException
from pathlib import Path
from threading import Event
from typing import Any, Literal, NoReturn, TypedDict, cast
from uuid import UUID, uuid4

import psutil

from anki_toolkit.core.config import AudioConfig

from . import cache, models, runtime
from .transport import (
    CANCELLED_MESSAGE,
    CHUNK,
    HTTP_SCHEME,
    LOOPBACK_HOST,
    MODEL_LIMIT,
    UNREACHABLE,
    AudioError,
    Notify,
    Progress,
    canonical_endpoint,
    request,
)
from .transport import endpoint_peer as _endpoint_peer
from .transport import pinned_endpoint as _pinned_endpoint

LOCK_TIMEOUT = 2.0
PENDING_GRACE = 5.0
POLL_INTERVAL = 0.25
LOG_FILE = "engine.log"
GPU_CACHE_FILE = "gpu-cache.json"
CONTROL_DB = "control.sqlite"
VOICES_DB = "voices.sqlite"
MODEL_JOURNAL_FILE = "pending-models.json"
PORT_RESERVATION_PREFIX = "reserved-"
ATTEMPT_TIMEOUT = 2.0
LIVE_TIMEOUT = 5.0
STOP_GRACE = 10.0
KILL_GRACE = 5.0
JOURNAL_TIMEOUT = 2.0
FILE_CONFIRM_TIMEOUT = 60.0
GPU_LOG_CHUNK = 64 * 1024
GPU_MARKER = b"Using GPU ("
CPU_MARKER = b"Using CPU for inference"
LOG_WINDOW = max(len(GPU_MARKER), len(CPU_MARKER))
GPU_UNAVAILABLE_MESSAGE = "GPU не подтверждён. Проверьте драйверы или выберите cpu"
BUSY_MESSAGE = "Движок занят операцией с моделью или процессом. Дождитесь её завершения и повторите"
PENDING_MESSAGE = (
    "Не подтверждено завершение предыдущей операции с моделью. "
    "Проверьте audio pending; дождитесь окончания записи и повторите команду. "
    "Если движок уже не пишет, "
    "завершите его средствами ОС и повторите audio stop или audio recover. "
    "Автоматически по времени защита не снимается"
)
RESERVED_MESSAGE = "Порт зарезервирован внешней операцией с моделью. Повторите позже"
JOURNAL_CORRUPT_MESSAGE = "Повреждён журнал незавершённых операций с моделями"
MODELS_CATALOG_ERROR = "Ожидался каталог AIVMX"
WAIT_TIMEOUT_MESSAGE = "Истекло ожидание API. Проверьте engine.log"
UNSENT_ERRNOS = frozenset(
    {errno.ECONNREFUSED, errno.EHOSTUNREACH, errno.ENETUNREACH, errno.EADDRNOTAVAIL}
)
BEGIN_IMMEDIATE = "BEGIN IMMEDIATE"


class ReadyStatus(TypedDict):
    state: Literal["ready"]
    version: str
    devices: dict[str, bool]
    endpoint: str
    pid: int
    executable: str
    port: int
    device: str
    threads: int
    restart_required: bool


class ExternalStatus(TypedDict):
    state: Literal["external"]
    version: str
    devices: dict[str, bool]
    endpoint: str


class StoppedStatus(TypedDict):
    state: Literal["stopped"]
    executable: str
    version: str
    installation: Literal["managed", "existing"]


class MissingStatus(TypedDict):
    state: Literal["missing"]


class StartingStatus(TypedDict):
    state: Literal["starting"]


class UnresponsiveStatus(TypedDict):
    state: Literal["unresponsive"]


type Status = (
    ReadyStatus
    | ExternalStatus
    | StoppedStatus
    | MissingStatus
    | StartingStatus
    | UnresponsiveStatus
)

CONTROLS = ("start", "restart", "stop", "install", "update-engine", "remove")
VOICES = ("list", "add", "check", "info", "load", "unload", "update", "delete")
DANGEROUS_VOICES = frozenset({"add", "update", "delete"})
READ_ONLY_VOICES = frozenset({"list", "info", "check"})


@dataclass(frozen=True)
class Running:
    pid: int
    created: float
    token: str
    executable: str
    port: int
    device: str
    threads: int
    log_dev: int | None = None
    log_ino: int | None = None

    @property
    def endpoint(self) -> str:
        return f"{HTTP_SCHEME}://{LOOPBACK_HOST}:{self.port}"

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
            c.status == psutil.CONN_LISTEN and c.laddr == (LOOPBACK_HOST, self.port)
            for c in p.net_connections("tcp4")
        )

    def needs_restart(self, config: AudioConfig) -> bool:
        selected = runtime.discover(config.executable)
        return (config.port, config.device, config.threads) != (
            self.port,
            self.device,
            self.threads,
        ) or (selected is None or Path(selected).resolve() != Path(self.executable))

    def stop(self, timeout: float | None = None) -> None:
        if p := self.process():
            p.terminate()
            deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)

            def wait(limit: float) -> None:
                left = (
                    limit if deadline is None else min(limit, max(0.0, deadline - time.monotonic()))
                )
                p.wait(left)

            try:
                wait(STOP_GRACE)
            except psutil.TimeoutExpired:
                p.kill()
                try:
                    wait(KILL_GRACE)
                except psutil.TimeoutExpired:
                    if timeout is not None:
                        raise AudioError("busy", "Движок ещё завершает работу") from None
                    raise
        state().unlink(missing_ok=True)


@dataclass(frozen=True)
class ModelOperation:
    action: str
    uuid: str
    endpoint: str
    run: Running
    baseline: str | None = None
    expected: str | None = None
    size: int | None = None
    digest: str | None = None
    baseline_stat: tuple[int, ...] | None = None
    operation_id: str = field(default_factory=lambda: str(uuid4()))


type SnapshotConfirmation = tuple[int, str]


def state() -> Path:
    return runtime.root() / "process.json"


def _same_start(p: psutil.Process, created: float) -> bool:
    # На Linux create_time() зависит от btime и меняется при коррекции часов;
    # процесс там опознаётся по PID, пути и случайному маркеру окружения.
    return psutil.LINUX or p.create_time() == created


def _pending(run: Running) -> psutil.Process | None:
    for p in psutil.process_iter():
        try:
            if (
                run.token
                and p.environ().get("ANKI_TOOLKIT_ENGINE") == run.token
                and Path(p.exe()) == Path(run.executable)
            ):
                return p
        except psutil.Error:
            continue
    return None


def _load() -> Running | None:
    try:
        text = state().read_text("utf8")
    except FileNotFoundError:
        return None
    return Running(**json.loads(text))


def _with_log_identity(run: Running) -> Running:
    if run.log_dev is not None and run.log_ino is not None:
        return run
    try:
        info = (runtime.root() / LOG_FILE).stat()
    except OSError:
        return run
    return Running(
        run.pid,
        run.created,
        run.token,
        run.executable,
        run.port,
        run.device,
        run.threads,
        log_dev=run.log_dev if run.log_dev is not None else info.st_dev,
        log_ino=run.log_ino if run.log_ino is not None else info.st_ino,
    )


def _spawned(run: Running, p: psutil.Process) -> Running:
    return Running(
        p.pid,
        p.create_time(),
        run.token,
        run.executable,
        run.port,
        run.device,
        run.threads,
        run.log_dev,
        run.log_ino,
    )


def _snapshot() -> Running | None:
    """Только чтение записи о процессе: без восстановления и очистки файла."""
    run = _load()
    if run is None:
        return None
    if run.pid:
        return _with_log_identity(run)
    p = _pending(run)
    if p is None:
        try:
            fresh = time.time() - state().stat().st_mtime <= PENDING_GRACE
        except OSError:
            fresh = False
        return run if fresh else None
    try:
        recovered = _spawned(run, p)
    except psutil.NoSuchProcess:
        return run
    return _with_log_identity(recovered)


def _owned_state() -> Running | None:
    """Восстановить или очистить запись под блокировкой control.sqlite."""
    run = _load()
    if run is None:
        return None
    if run.pid:
        return _with_log_identity(run)
    p = _pending(run)
    if p is None:
        state().unlink(missing_ok=True)
        return None
    try:
        run = _spawned(run, p)
    except psutil.NoSuchProcess:
        state().unlink(missing_ok=True)
        return None
    run = _with_log_identity(run)
    runtime.save(state(), asdict(run))
    return run


def read(*, persist: bool = True) -> Running | None:
    if not persist:
        return _snapshot()
    with _lock(CONTROL_DB):
        return _owned_state()


def _wait_retry(cancel: Event | None) -> None:
    if cancel is not None:
        cancel.wait(0.05)
    else:
        time.sleep(0.05)


class _DeadlineEvent(Event):
    """Отмена по сроку вместе с внешней отменой."""

    def __init__(self, deadline: float, cancel: Event | None) -> None:
        super().__init__()
        self.deadline = deadline
        self.cancel = cancel

    def is_set(self) -> bool:
        return time.monotonic() >= self.deadline or (
            self.cancel is not None and self.cancel.is_set()
        )

    def wait(self, timeout: float | None = None) -> bool:
        limit = 0.05 if timeout is None else timeout
        started = time.monotonic()
        end = started + max(0.0, min(limit, self.deadline - started))
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return self.is_set()
            if super().wait(remaining):
                return True


def _raise_audio_error(exc: AudioError, deadline: float | None, cancel: Event | None) -> NoReturn:
    if deadline is not None and exc.kind == "closed" and (cancel is None or not cancel.is_set()):
        raise AudioError("busy", "Операция не уложилась в отведённый срок") from exc
    raise exc


def _check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)


def _should_retry(exc: sqlite3.OperationalError, deadline: float) -> bool:
    text = str(exc).lower()
    return ("locked" in text or "busy" in text) and time.monotonic() < deadline


def _begin_lock(
    folder: Path, database: str, deadline: float, cancel: Event | None
) -> sqlite3.Connection:
    while True:
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        db = sqlite3.connect(folder / database, timeout=0.05)
        try:
            db.execute(BEGIN_IMMEDIATE)
            return db
        except sqlite3.OperationalError as exc:
            db.close()
            if not _should_retry(exc, deadline):
                raise
            _wait_retry(cancel)
        except BaseException:
            db.close()
            raise


@contextmanager
def _lock(database: str, cancel: Event | None = None) -> Iterator[sqlite3.Connection]:
    folder = runtime.root()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    deadline = time.monotonic() + LOCK_TIMEOUT
    db = _begin_lock(folder, database, deadline, cancel)
    try:
        yield db
    finally:
        with suppress(sqlite3.Error):
            db.rollback()
        with suppress(sqlite3.Error):
            db.close()


def _journal_path() -> Path:
    return runtime.root() / MODEL_JOURNAL_FILE


def _uuid_text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError
    if str(UUID(value)) != value:
        raise ValueError
    return value


def _version_text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TypeError
    return value


def _optional_version(value: object) -> str | None:
    return None if value is None else _version_text(value)


def _snapshot_pair(size: object, digest: object) -> tuple[int, str]:
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MODEL_LIMIT:
        raise TypeError
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise TypeError
    return size, digest


def _baseline_stat(value: object) -> tuple[int, ...] | None:
    if value is None:
        return None
    if (
        not isinstance(value, (list, tuple))
        or len(value) != 5
        or any(type(item) is not int for item in value)
    ):
        raise TypeError
    return tuple(int(item) for item in value)


def _journal_run(run_data: object) -> Running:
    if not isinstance(run_data, dict):
        raise TypeError
    run = Running(**run_data)
    if (
        type(run.pid) is not int
        or run.pid < 0
        or not isinstance(run.created, (int, float))
        or isinstance(run.created, bool)
        or not math.isfinite(run.created)
        or not isinstance(run.token, str)
        or not run.token
        or not isinstance(run.executable, str)
        or not run.executable
        or type(run.port) is not int
        or not 0 < run.port <= 65535
        or not isinstance(run.device, str)
        or run.device not in ("cpu", "gpu")
        or type(run.threads) is not int
        or not 0 <= run.threads <= 1024
        or (run.log_dev is not None and (type(run.log_dev) is not int or run.log_dev < 0))
        or (run.log_ino is not None and (type(run.log_ino) is not int or run.log_ino < 0))
    ):
        raise TypeError
    return run


def _journal_text(
    item: dict[str, Any],
) -> tuple[str, str, str, str | None, str | None, str]:
    if set(item) != set(ModelOperation.__dataclass_fields__):
        raise TypeError
    action = item.get("action")
    if not isinstance(action, str) or action not in DANGEROUS_VOICES:
        raise TypeError
    uid = _uuid_text(item.get("uuid"))
    operation_id = _uuid_text(item.get("operation_id"))
    endpoint = item.get("endpoint")
    if not isinstance(endpoint, str):
        raise TypeError
    baseline_raw = item.get("baseline")
    expected_raw = item.get("expected")
    if action == "add":
        return (
            action,
            uid,
            endpoint,
            _optional_version(baseline_raw),
            _version_text(expected_raw),
            operation_id,
        )
    if expected_raw is not None:
        raise TypeError
    if action == "update":
        baseline, expected = _version_text(baseline_raw), None
    else:
        if baseline_raw is not None:
            raise TypeError
        baseline = expected = None
    return action, uid, endpoint, baseline, expected, operation_id


def _journal_snapshot(
    item: dict[str, Any], action: str, baseline: str | None, expected: str | None
) -> tuple[int | None, str | None, tuple[int, ...] | None]:
    size_raw = item.get("size")
    digest_raw = item.get("digest")
    stat_raw = item.get("baseline_stat")
    overwrite = action == "add" and baseline == expected
    if not overwrite:
        if size_raw is not None or digest_raw is not None or stat_raw is not None:
            raise TypeError
        return None, None, None
    size, digest = _snapshot_pair(size_raw, digest_raw)
    baseline_stat = _baseline_stat(stat_raw)
    if baseline_stat is None:
        raise TypeError
    return size, digest, baseline_stat


def _journal_entry(item: object) -> ModelOperation:
    if not isinstance(item, dict):
        raise TypeError
    action, uid, endpoint, baseline, expected, operation_id = _journal_text(item)
    size, digest, baseline_stat = _journal_snapshot(item, action, baseline, expected)
    run = _journal_run(item.get("run"))
    if endpoint != run.endpoint:
        raise TypeError
    return ModelOperation(
        action,
        uid,
        endpoint,
        run,
        baseline,
        expected,
        size,
        digest,
        baseline_stat,
        operation_id,
    )


def _journal_entries(data: object) -> list[ModelOperation]:
    if not isinstance(data, list):
        raise TypeError
    entries = [_journal_entry(item) for item in data]
    if len({entry.operation_id for entry in entries}) != len(entries):
        raise ValueError
    return entries


def _journal_read() -> list[ModelOperation]:
    try:
        text = _journal_path().read_text("utf8")
        return _journal_entries(json.loads(text))
    except FileNotFoundError:
        return []
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise AudioError("integrity", JOURNAL_CORRUPT_MESSAGE) from exc


def _journal_save(entries: list[ModelOperation]) -> None:
    path = _journal_path()
    if not entries:
        path.unlink(missing_ok=True)
        return
    runtime.save(path, [asdict(entry) for entry in entries])


def _journal_forget(entry: ModelOperation) -> None:
    entries = _journal_read()
    remaining = [
        item for item in entries if item.operation_id != entry.operation_id or item != entry
    ]
    if len(remaining) != len(entries):
        _journal_save(remaining)


def _entry_alive(entry: ModelOperation) -> bool:
    process = entry.run.process()
    if process is not None and process.is_running():
        return True
    return _pending(entry.run) is not None


def _model_state(
    endpoint: str,
    timeout: float = JOURNAL_TIMEOUT,
    cancel: Event | None = None,
) -> dict[str, str]:
    data = request(endpoint + "/aivm_models", timeout=timeout, operation="list", cancel=cancel)
    if not isinstance(data, dict):
        raise AudioError("incompatible", MODELS_CATALOG_ERROR)
    versions: dict[str, str] = {}
    for raw_uid, item in data.items():
        if not isinstance(raw_uid, str) or not isinstance(item, dict):
            raise AudioError("incompatible", MODELS_CATALOG_ERROR)
        manifest = item.get("manifest")
        version = manifest.get("version") if isinstance(manifest, dict) else None
        if not isinstance(version, str) or not version:
            raise AudioError("incompatible", MODELS_CATALOG_ERROR)
        try:
            uid = models.identifier(raw_uid)
        except ValueError as exc:
            raise AudioError("incompatible", MODELS_CATALOG_ERROR) from exc
        versions[uid] = version
    return versions


def _skip_file_confirmation(entry: ModelOperation, allow_file: bool) -> bool:
    return not allow_file and entry.action == "add" and entry.baseline == entry.expected


def _same_version_confirmed(entry: ModelOperation, cancel: Event | None = None) -> bool:
    if entry.size is None or entry.digest is None or entry.baseline_stat is None:
        return False
    file_path = _installed_file_path(entry, cancel)
    return file_path is not None and _file_matches(
        file_path, entry.size, entry.digest, entry.baseline_stat, cancel=cancel
    )


def _model_confirmed(
    entry: ModelOperation,
    *,
    allow_file: bool = True,
    cancel: Event | None = None,
) -> bool:
    if _skip_file_confirmation(entry, allow_file):
        return False
    versions = _model_state(entry.endpoint, cancel=cancel)
    current = versions.get(entry.uuid)
    if entry.action == "add":
        if entry.expected is None or current != entry.expected:
            return False
        if entry.baseline != entry.expected:
            return True
        # Перезапись той же версии нельзя подтвердить по совпадению версии:
        # API может отдавать старую метаинформацию до завершения записи.
        return _same_version_confirmed(entry, cancel)
    if entry.action == "update":
        return entry.baseline is not None and current is not None and current != entry.baseline
    if entry.action == "delete":
        return entry.uuid not in versions
    return False


def _path_from_api(raw: object) -> Path | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        path = Path(raw)
        return path if path.is_absolute() else None
    except (OSError, ValueError):
        return None


def _installed_model_file_path(
    endpoint: str,
    uid: str,
    expected: str | None,
    cancel: Event | None = None,
) -> Path | None:
    data = request(
        endpoint + "/aivm_models/" + uid,
        timeout=JOURNAL_TIMEOUT,
        operation="info",
        cancel=cancel,
    )
    if not isinstance(data, dict):
        return None
    manifest = data.get("manifest")
    if (
        not isinstance(manifest, dict)
        or manifest.get("uuid") != uid
        or (expected is not None and manifest.get("version") != expected)
    ):
        return None
    return _path_from_api(data.get("file_path"))


def _installed_file_path(entry: ModelOperation, cancel: Event | None = None) -> Path | None:
    return _installed_model_file_path(entry.endpoint, entry.uuid, entry.expected, cancel)


def _file_signature(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _installed_baseline_stat(
    endpoint: str, uid: str, expected: str, cancel: Event | None = None
) -> tuple[int, ...] | None:
    try:
        path = _installed_model_file_path(endpoint, uid, expected, cancel=cancel)
    except AudioError as exc:
        if exc.kind == "closed":
            raise
        return None
    if path is None:
        return None
    try:
        return _file_signature(path.stat())
    except (OSError, ValueError):
        return None


def _required_baseline_stat(
    endpoint: str, uid: str, expected: str, cancel: Event | None = None
) -> tuple[int, ...]:
    stat = _installed_baseline_stat(endpoint, uid, expected, cancel=cancel)
    if stat is None:
        raise AudioError(
            "model",
            "Не удалось зафиксировать исходный файл установленной модели; "
            "перезапись той же версии отменена",
        )
    return stat


def _snapshot_stream_digest(
    stream: Any, size: int, deadline: float, cancel: Event | None = None
) -> str | None:
    actual = hashlib.sha256()
    count = 0
    while count < size:
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        if time.monotonic() >= deadline:
            return None
        chunk = stream.read(min(CHUNK, size - count))
        if not chunk:
            return None
        actual.update(chunk)
        count += len(chunk)
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)
    if time.monotonic() >= deadline:
        return None
    return actual.hexdigest()


def _matching_signature(
    before: os.stat_result, after: os.stat_result, baseline_stat: tuple[int, ...]
) -> bool:
    before_sig = _file_signature(before)
    after_sig = _file_signature(after)
    return before_sig != baseline_stat and after_sig == before_sig and after_sig != baseline_stat


def _file_matches(
    path: Path,
    size: int,
    digest: str,
    baseline_stat: tuple[int, ...],
    *,
    timeout: float | None = None,
    cancel: Event | None = None,
) -> bool:
    try:
        budget = FILE_CONFIRM_TIMEOUT if timeout is None else timeout
        deadline = time.monotonic() + max(0.0, budget)
        if time.monotonic() >= deadline:
            return False
        if not path.is_absolute() or not path.is_file():
            return False
        before = path.stat()
        if before.st_size != size or _file_signature(before) == baseline_stat:
            return False
        with path.open("rb") as stream:
            actual = _snapshot_stream_digest(stream, size, deadline, cancel)
        if actual is None:
            return False
        after = path.stat()
        if after.st_size != size or not _matching_signature(before, after, baseline_stat):
            return False
        return actual == digest
    except (OSError, ValueError):
        return False


def _snapshot_confirmation(path: Path, cancel: Event | None = None) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK):
            if cancel is not None and cancel.is_set():
                raise AudioError("closed", CANCELLED_MESSAGE)
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def _confirmed_pending(
    entry: ModelOperation,
    *,
    allow_file: bool = True,
    cancel: Event | None = None,
) -> bool:
    try:
        return _model_confirmed(entry, allow_file=allow_file, cancel=cancel)
    except AudioError as exc:
        if exc.kind == "closed":
            raise
        return False


def _server_responded(exc: Exception) -> bool:
    return isinstance(exc, AudioError) and exc.kind == "http"


def _request_not_sent(exc: Exception) -> bool:
    if not isinstance(exc, AudioError) or exc.kind != "unavailable":
        return False
    cause = exc.__cause__
    while cause is not None:
        if isinstance(cause, (ConnectionRefusedError, socket.gaierror)):
            return True
        if isinstance(cause, OSError) and cause.errno in UNSENT_ERRNOS:
            return True
        reason = getattr(cause, "reason", None)
        cause = reason if isinstance(reason, BaseException) else cause.__cause__
    return False


def _preflight_pending(cancel: Event | None = None) -> None:
    entries = _journal_read()
    if not entries:
        return
    confirmed = {
        entry.operation_id: entry
        for entry in entries
        if _entry_alive(entry) and _confirmed_pending(entry, cancel=cancel)
    }
    if not confirmed:
        return
    with _lock(CONTROL_DB, cancel):
        remaining = _journal_read()
        kept = [entry for entry in remaining if confirmed.get(entry.operation_id) != entry]
        if len(kept) != len(remaining):
            _journal_save(kept)


def _settle_pending(
    *, allow_file: bool = True, cancel: Event | None = None
) -> list[ModelOperation]:
    entries = _journal_read()
    if not entries:
        return []
    kept: list[ModelOperation] = []
    changed = False
    for entry in entries:
        if not _entry_alive(entry):
            changed = True
            continue
        if _confirmed_pending(entry, allow_file=allow_file, cancel=cancel):
            changed = True
            continue
        kept.append(entry)
    if changed:
        _journal_save(kept)
    return kept


def _ensure_no_pending(cancel: Event | None = None) -> None:
    if _settle_pending(allow_file=False, cancel=cancel):
        raise AudioError("busy", PENDING_MESSAGE, reason="audioPendingModel")


def _pending_diagnostic(entry: ModelOperation) -> dict[str, Any]:
    alive = _entry_alive(entry)
    return {
        "operation_id": entry.operation_id,
        "action": entry.action,
        "uuid": entry.uuid,
        "endpoint": entry.endpoint,
        "pid": entry.run.pid,
        "process_alive": alive,
        "completion_confirmed": alive and _confirmed_pending(entry),
    }


def _pending_report() -> dict[str, Any]:
    return {
        "journal": str(_journal_path()),
        "operations": [_pending_diagnostic(entry) for entry in _journal_read()],
    }


def _recover_pending() -> dict[str, Any]:
    recoverable = {
        entry.operation_id: entry
        for entry in _journal_read()
        if not _entry_alive(entry) or _confirmed_pending(entry)
    }
    recovered: list[str] = []
    if recoverable:
        with _lock(CONTROL_DB):
            kept: list[ModelOperation] = []
            for entry in _journal_read():
                if recoverable.get(entry.operation_id) == entry:
                    recovered.append(entry.operation_id)
                else:
                    kept.append(entry)
            if recovered:
                _journal_save(kept)
    return {"recovered": recovered, **_pending_report()}


def _finish_pending(
    entry: ModelOperation,
    error: Exception | None = None,
    *,
    completed: bool = False,
    responded: bool = False,
    request_started: bool = True,
) -> None:
    if (
        not request_started
        or completed
        or responded
        or (error is not None and _server_responded(error))
        or (error is not None and _request_not_sent(error))
        or _confirmed_pending(entry, allow_file=False)
    ):
        _journal_forget(entry)


def _guarded_add(
    run: Running,
    value: str,
    notify: Notify,
    endpoint: str,
    prepared: models.Prepared | None,
    check: Callable[[], object],
    timeout: float,
    confirmation: SnapshotConfirmation | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    if prepared is None:
        raise AudioError("model", "Модель не подготовлена к установке")
    _, info, _ = prepared
    uid = models.identifier(info["uuid"])
    expected = info["version"]
    baseline: str | None = None
    entry: ModelOperation | None = None
    responded = False
    request_started = False

    def check_engine() -> object:
        nonlocal baseline
        result = check()
        baseline = _model_state(endpoint, timeout=timeout, cancel=cancel).get(uid)
        return result

    def before_mutation() -> None:
        nonlocal entry
        _check_cancel(cancel)
        size: int | None = None
        digest: str | None = None
        baseline_stat: tuple[int, ...] | None = None
        if baseline == expected:
            if confirmation is None:
                raise AudioError("model", "Не подготовлено подтверждение снимка модели")
            size, digest = confirmation
            baseline_stat = _required_baseline_stat(endpoint, uid, expected, cancel=cancel)
        created = ModelOperation(
            "add",
            uid,
            endpoint,
            run,
            baseline=baseline,
            expected=expected,
            size=size,
            digest=digest,
            baseline_stat=baseline_stat,
        )
        _journal_save([*_journal_read(), created])
        entry = created

    def after_mutation() -> None:
        nonlocal responded
        responded = True

    def mark_request_started() -> None:
        nonlocal request_started
        request_started = True

    try:
        result = models.manage(
            endpoint,
            "add",
            value,
            notify,
            check_engine=check_engine,
            prepared=prepared,
            before_mutation=before_mutation,
            after_mutation=after_mutation,
            request_started=mark_request_started,
            cancel=cancel,
        )
    except Exception as exc:
        if entry is not None:
            _finish_pending(entry, exc, responded=responded, request_started=request_started)
        raise
    if entry is not None:
        _finish_pending(entry, completed=True)
    return result


def _guarded_mutation(
    run: Running,
    action: str,
    value: str,
    notify: Notify,
    endpoint: str,
    cancel: Event | None = None,
) -> dict[str, Any]:
    uid = models.identifier(value)
    baseline: str | None = None
    if action == "update":
        current = models.manage(endpoint, "info", uid, notify, cancel=cancel)
        baseline = current["version"]
    entry: ModelOperation | None = None
    responded = False
    request_started = False

    def before_mutation() -> None:
        nonlocal entry
        _check_cancel(cancel)
        created = ModelOperation(action, uid, endpoint, run, baseline=baseline)
        _journal_save([*_journal_read(), created])
        entry = created

    def after_mutation() -> None:
        nonlocal responded
        responded = True

    def mark_request_started() -> None:
        nonlocal request_started
        request_started = True

    try:
        result = models.manage(
            endpoint,
            action,
            value,
            notify,
            before_mutation=before_mutation,
            after_mutation=after_mutation,
            request_started=mark_request_started,
            cancel=cancel,
        )
    except Exception as exc:
        if entry is not None:
            _finish_pending(entry, exc, responded=responded, request_started=request_started)
        raise
    if entry is not None:
        _finish_pending(entry, completed=True)
    return result


def _check_deadline(deadline: float, cancel: Event | None = None) -> None:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)
    if time.monotonic() >= deadline:
        raise AudioError("unavailable", UNREACHABLE)


def probe(
    endpoint: str,
    timeout: float,
    *,
    deadline: float | None = None,
    configured: str | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    overall = deadline if deadline is not None else time.monotonic() + timeout
    attempt = min(overall, time.monotonic() + timeout)
    configured = configured or endpoint
    endpoint = canonical_endpoint(endpoint, cancel=cancel, deadline=attempt)

    def remaining() -> float:
        _check_deadline(attempt, cancel)
        return max(0.001, attempt - time.monotonic())

    version = request(endpoint + "/version", timeout=remaining(), operation="probe", cancel=cancel)
    _check_deadline(attempt, cancel)
    if not isinstance(version, str) or not runtime.compatible(version):
        raise AudioError("incompatible", f"Ожидается {runtime.ENGINE_REQUIREMENT}")
    manifest = request(
        endpoint + "/engine_manifest",
        timeout=remaining(),
        operation="probe",
        cancel=cancel,
    )
    _check_deadline(attempt, cancel)
    devices = request(
        endpoint + "/supported_devices",
        timeout=remaining(),
        operation="probe",
        cancel=cancel,
    )
    _check_deadline(attempt, cancel)
    if (
        not isinstance(manifest, dict)
        or manifest.get("uuid") != runtime.ENGINE_ID
        or not isinstance(devices, dict)
        or devices.get("cpu") is not True
        or any(type(devices.get(k)) is not bool for k in ("cuda", "dml"))
    ):
        raise AudioError("incompatible", "API не соответствует AivisSpeech Engine")
    cache.observe_engine(endpoint, version, configured=configured, timeout=0, cancel=cancel)
    return {"version": version, "devices": devices, "endpoint": endpoint}


def check_port(port: int) -> None:
    with socket.socket() as sock:
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((LOOPBACK_HOST, port))
        except OSError as exc:
            raise AudioError(
                "port_busy", "Измените порт или укажите адрес внешнего сервера"
            ) from exc


def _log_identity_matches(run: Running, info: os.stat_result) -> bool:
    if run.log_dev is None or run.log_ino is None:
        return False
    return info.st_dev == run.log_dev and info.st_ino == run.log_ino


def _gpu_cache_valid(run: Running, data: object) -> tuple[int, str, int, int] | None:
    if not isinstance(data, dict) or run.log_dev is None or run.log_ino is None:
        return None
    expected = (run.token, run.pid, run.created, run.log_dev, run.log_ino)
    actual = tuple(data.get(key) for key in ("token", "pid", "created", "log_dev", "log_ino"))
    offset = data.get("offset")
    digest = data.get("digest")
    size = data.get("size")
    mtime_ns = data.get("mtime_ns")
    if actual != expected or data.get("gpu") is not True:
        return None
    if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        return None
    if type(size) is not int or type(mtime_ns) is not int:
        return None
    if type(offset) is not int or offset < 0:
        return None
    return offset, digest, size, mtime_ns


def _gpu_cache_read(run: Running) -> tuple[int, str, int, int] | None:
    try:
        data = json.loads((runtime.root() / GPU_CACHE_FILE).read_text("utf8"))
    except (OSError, ValueError, TypeError):
        return None
    return _gpu_cache_valid(run, data)


def _save_gpu_cache(run: Running, offset: int, digest: str, info: os.stat_result) -> None:
    runtime.save(
        runtime.root() / GPU_CACHE_FILE,
        {
            "token": run.token,
            "pid": run.pid,
            "created": run.created,
            "log_dev": run.log_dev,
            "log_ino": run.log_ino,
            "size": info.st_size,
            "mtime_ns": info.st_mtime_ns,
            "offset": offset,
            "digest": digest,
            "gpu": True,
        },
    )


def _hash_prefix(
    stream: Any,
    base: int,
    expected_digest: str,
    full_hash: Any,
    deadline: float,
    cancel: Event | None = None,
) -> bytes | None:
    prefix_hash = hashlib.sha256()
    remaining = base
    tail = b""
    while remaining > 0:
        _check_deadline(deadline, cancel)
        chunk = stream.read(min(GPU_LOG_CHUNK, remaining))
        if not chunk:
            return None
        prefix_hash.update(chunk)
        full_hash.update(chunk)
        remaining -= len(chunk)
        tail = (tail + chunk)[-LOG_WINDOW:]
    return tail if prefix_hash.hexdigest() == expected_digest else None


def _scan_tail(
    stream: Any,
    deadline: float,
    carry: bytes,
    gpu: bool,
    offset: int,
    full_hash: Any,
    cancel: Event | None = None,
) -> tuple[Literal["gpu", "cpu", "unknown"], int, str]:
    while True:
        _check_deadline(deadline, cancel)
        chunk = stream.read(GPU_LOG_CHUNK)
        if not chunk:
            break
        full_hash.update(chunk)
        offset += len(chunk)
        data = carry + chunk
        gpu = gpu or GPU_MARKER in data
        if CPU_MARKER in data:
            return "cpu", offset, ""
        carry = data[-LOG_WINDOW:]
    return ("gpu" if gpu else "unknown"), offset, full_hash.hexdigest()


def _scan_gpu_log(
    path: Path,
    base: int,
    cached_digest: str | None,
    deadline: float,
    cancel: Event | None = None,
) -> tuple[Literal["gpu", "cpu", "unknown", "mismatch"], int, str]:
    full_hash = hashlib.sha256()
    with path.open("rb") as stream:
        if not base:
            return _scan_tail(stream, deadline, b"", False, 0, full_hash, cancel)
        if cached_digest is None:
            return "mismatch", 0, ""
        tail = _hash_prefix(stream, base, cached_digest, full_hash, deadline, cancel)
        if tail is None:
            return "mismatch", 0, ""
        return _scan_tail(stream, deadline, tail, True, base, full_hash, cancel)


def _scan_with_fallback(
    path: Path,
    base: int,
    digest: str | None,
    deadline: float,
    cancel: Event | None = None,
) -> tuple[Literal["gpu", "cpu", "unknown"], int, str] | None:
    try:
        state, offset, full_digest = _scan_gpu_log(path, base, digest, deadline, cancel)
        if state == "mismatch":
            state, offset, full_digest = _scan_gpu_log(path, 0, None, deadline, cancel)
        if state == "mismatch":
            return None
    except OSError:
        return None
    return state, offset, full_digest


def _gpu_log_ready(
    run: Running,
    path: Path,
    deadline: float,
    *,
    persist: bool,
    cancel: Event | None = None,
) -> bool:
    try:
        info = path.stat()
    except OSError:
        return False
    if not _log_identity_matches(run, info):
        return False
    cache = _gpu_cache_read(run)
    if cache is not None:
        base, digest, size, mtime_ns = cache
        if size == info.st_size and mtime_ns == info.st_mtime_ns:
            _check_deadline(deadline, cancel)
            return True
    else:
        base, digest = 0, None
    scanned = _scan_with_fallback(path, base, digest, deadline, cancel)
    if scanned is None:
        return False
    state, offset, full_digest = scanned
    _check_deadline(deadline, cancel)
    if state != "gpu":
        return False
    if persist:
        with suppress(OSError):
            _save_gpu_cache(run, offset, full_digest, info)
    return True


def ready(
    run: Running,
    p: psutil.Process,
    timeout: float,
    *,
    deadline: float | None = None,
    persist_gpu: bool = True,
    cancel: Event | None = None,
) -> dict[str, Any]:
    if deadline is None:
        deadline = time.monotonic() + timeout
    if not run.listening(p):
        raise AudioError("starting", "Процесс ещё не слушает порт")
    info = probe(run.endpoint, timeout, deadline=deadline, cancel=cancel)
    if not p.is_running() or not run.listening(p):
        raise AudioError("ownership", "Изменился владелец порта")
    if run.device == "gpu":
        if not (info["devices"]["cuda"] or info["devices"]["dml"]):
            raise AudioError("gpu_unavailable", GPU_UNAVAILABLE_MESSAGE)
        if not _gpu_log_ready(
            run,
            runtime.root() / LOG_FILE,
            deadline,
            persist=persist_gpu,
            cancel=cancel,
        ):
            raise AudioError("gpu_unavailable", GPU_UNAVAILABLE_MESSAGE)
    _check_deadline(deadline, cancel)
    return info | {
        "state": "ready",
        "pid": run.pid,
        "executable": run.executable,
        "port": run.port,
        "device": run.device,
        "threads": run.threads,
    }


def _ready_once(
    run: Running,
    process: psutil.Process,
    deadline: float,
    cancel: Event | None,
) -> dict[str, Any] | None:
    remaining = deadline - time.monotonic()
    try:
        result = ready(
            run,
            process,
            min(ATTEMPT_TIMEOUT, remaining),
            deadline=deadline,
            persist_gpu=True,
            cancel=cancel,
        )
    except AudioError as exc:
        if exc.kind not in ("starting", "unavailable"):
            raise
        return None
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)
    return result


def _wait_poll(cancel: Event | None, pause: float) -> None:
    if cancel is None:
        time.sleep(pause)
        return
    if cancel.wait(pause):
        raise AudioError("closed", CANCELLED_MESSAGE)


def wait(run: Running, timeout: int | float, cancel: Event | None = None) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        p = run.process()
        if not p:
            raise AudioError("crashed", "Движок завершился. Проверьте engine.log и доступ к сети")
        result = _ready_once(run, p, deadline, cancel)
        if result is not None:
            return result
        _wait_poll(cancel, max(0.0, min(POLL_INTERVAL, deadline - time.monotonic())))
    raise AudioError("timeout", WAIT_TIMEOUT_MESSAGE)


def start(config: AudioConfig, notify: Notify, cancel: Event | None = None) -> dict[str, Any]:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)
    if _port_reserved(config.port):
        raise AudioError("busy", RESERVED_MESSAGE)
    check_port(config.port)
    path = runtime.discover(config.executable)
    current = runtime.active()
    managed = (
        path is not None and current is not None and path.parent.resolve() == current.resolve()
    )
    try:
        info = runtime.inspect(path, probe=True, cancel=cancel)
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        result = launch(config, notify, info, cancel)
    except BaseException:
        if managed:
            runtime.finish_update(rollback=True)
        raise
    if managed:
        runtime.finish_update(rollback=False)
    return result


def launch(
    config: AudioConfig,
    notify: Notify,
    info: dict[str, str],
    cancel: Event | None = None,
) -> dict[str, Any]:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)
    exe = Path(info["executable"]).resolve()
    token = uuid4().hex
    notify(Progress("Ожидание API. При первом запуске движок скачивает BERT и модели"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("VV_")}
    run = Running(0, 0.0, token, str(exe), config.port, config.device, config.threads)
    runtime.save(state(), asdict(run))
    proc = None
    try:
        with (runtime.root() / LOG_FILE).open("wb") as log:
            log_stat = os.fstat(log.fileno())
            proc = subprocess.Popen(
                [
                    "run",
                    "--host",
                    LOOPBACK_HOST,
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
        run = replace(
            run,
            pid=proc.pid,
            created=psutil.Process(proc.pid).create_time(),
            log_dev=log_stat.st_dev,
            log_ino=log_stat.st_ino,
        )
        runtime.save(state(), asdict(run))
        result = wait(run, config.timeout, cancel)
        if result["version"] != info["version"]:
            raise AudioError("incompatible", "Версия API отличается от манифеста")
        return result
    except BaseException:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait(KILL_GRACE)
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


def _managed_status(config: AudioConfig, cancel: Event | None = None) -> dict[str, Any]:
    run = _snapshot()
    process = run.process() if run and run.pid else None
    if run and not run.pid:
        return {"state": "starting"}
    if run and process:
        try:
            return _live(config, run, process, "status", cancel)
        except AudioError as exc:
            if cancel is not None and cancel.is_set():
                raise
            if exc.kind in ("starting", "unavailable"):
                return {"state": "unresponsive"}
            raise
    return _idle(config, run)


def _target_is_own(peer: tuple[str, int] | None, run: Running | None) -> bool:
    if peer is None or run is None:
        return False
    host, port = peer
    if host != LOOPBACK_HOST or port != run.port:
        return False
    if not run.pid:
        return True
    process = run.process()
    return process is not None and bool(process.is_running())


def _endpoint_is_own(endpoint: str, run: Running | None) -> bool:
    return _target_is_own(_endpoint_peer(endpoint), run)


def _reservation_path(port: int) -> Path:
    return runtime.root() / f"{PORT_RESERVATION_PREFIX}{port}.sqlite"


def _reserve_port(port: int) -> sqlite3.Connection:
    folder = runtime.root()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(_reservation_path(port), timeout=0)
    try:
        db.execute(BEGIN_IMMEDIATE)
    except BaseException:
        db.close()
        raise
    return db


def _release_port(db: sqlite3.Connection) -> None:
    with suppress(sqlite3.Error):
        db.rollback()
    with suppress(sqlite3.Error):
        db.close()


def _port_reserved(port: int) -> bool:
    path = _reservation_path(port)
    if not path.exists():
        return False
    try:
        with closing(sqlite3.connect(path, timeout=0)) as db:
            try:
                db.execute(BEGIN_IMMEDIATE)
            except sqlite3.OperationalError:
                return True
            db.rollback()
    except sqlite3.Error:
        return True
    return False


def _run_voice(
    config: AudioConfig,
    action: str,
    value: str,
    notify: Notify,
    endpoint: str,
    prepared: models.Prepared | None = None,
    configured: str | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    configured = configured or endpoint
    endpoint = canonical_endpoint(endpoint, cancel=cancel)

    def check_engine() -> dict[str, Any]:
        if configured == endpoint:
            return probe(endpoint, config.timeout, cancel=cancel)
        return probe(endpoint, config.timeout, configured=configured, cancel=cancel)

    if action == "add":
        return models.manage(
            endpoint,
            action,
            value,
            notify,
            check_engine=check_engine,
            prepared=prepared,
            cancel=cancel,
        )
    check_engine()
    return models.manage(endpoint, action, value, notify, cancel=cancel)


def _own_voice(
    config: AudioConfig,
    run: Running,
    action: str,
    value: str,
    notify: Notify,
    endpoint: str,
    prepared: models.Prepared | None,
    confirmation: SnapshotConfirmation | None = None,
    configured: str | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    configured = configured or endpoint

    def check_engine() -> dict[str, Any]:
        if configured == endpoint:
            return probe(endpoint, config.timeout, cancel=cancel)
        return probe(endpoint, config.timeout, configured=configured, cancel=cancel)

    if action == "add":
        return _guarded_add(
            run,
            value,
            notify,
            endpoint,
            prepared,
            check_engine,
            config.timeout,
            confirmation,
            cancel,
        )
    check_engine()
    return _guarded_mutation(run, action, value, notify, endpoint, cancel)


def _managed_voice(
    config: AudioConfig,
    action: str,
    value: str,
    notify: Notify,
    *,
    protected: bool,
    prepared: models.Prepared | None = None,
    confirmation: SnapshotConfirmation | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    run = _owned_state() if protected else _snapshot()
    if protected:
        _ensure_no_pending(cancel)
    process = run.process() if run and run.pid else None
    if run and not run.pid:
        info: dict[str, Any] = {"state": "starting"}
    elif run and process:
        if protected:
            if action == "add":
                return _guarded_add(
                    run,
                    value,
                    notify,
                    run.endpoint,
                    prepared,
                    lambda: _live(config, run, process, action, cancel=cancel),
                    config.timeout,
                    confirmation,
                    cancel,
                )
            _live(config, run, process, action, cancel=cancel)
            return _guarded_mutation(run, action, value, notify, run.endpoint, cancel)
        info = _live(config, run, process, action, cancel=cancel)
    else:
        info = _idle(config, run)
    if "endpoint" not in info:
        raise AudioError("stopped", "Запустите движок повторно")
    return models.manage(info["endpoint"], action, value, notify, prepared=prepared, cancel=cancel)


def _dispatch_endpoint_voice(
    config: AudioConfig,
    endpoint: str,
    action: str,
    value: str,
    notify: Notify,
    prepared: models.Prepared | None,
    confirmation: SnapshotConfirmation | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    reserved: sqlite3.Connection | None = None
    with _lock(CONTROL_DB, cancel):
        _check_cancel(cancel)
        run = _owned_state()
        peer = _endpoint_peer(endpoint, cancel=cancel)
        target = _pinned_endpoint(endpoint, peer)
        if run is not None and _target_is_own(peer, run):
            _ensure_no_pending(cancel)
            return _own_voice(
                config,
                run,
                action,
                value,
                notify,
                target,
                prepared,
                confirmation,
                configured=endpoint,
                cancel=cancel,
            )
        if peer is not None and peer[0] == LOOPBACK_HOST:
            reserved = _reserve_port(peer[1])
    try:
        return _run_voice(
            config, action, value, notify, target, prepared, configured=endpoint, cancel=cancel
        )
    finally:
        if reserved is not None:
            _release_port(reserved)


def _dispatch_voice(
    config: AudioConfig,
    action: str,
    value: str,
    notify: Notify,
    prepared: models.Prepared | None,
    confirmation: SnapshotConfirmation | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    if action in DANGEROUS_VOICES:
        if config.endpoint:
            return _dispatch_endpoint_voice(
                config,
                config.endpoint,
                action,
                value,
                notify,
                prepared,
                confirmation,
                cancel,
            )
        with _lock(CONTROL_DB, cancel):
            _check_cancel(cancel)
            return _managed_voice(
                config,
                action,
                value,
                notify,
                protected=True,
                prepared=prepared,
                confirmation=confirmation,
                cancel=cancel,
            )
    if config.endpoint:
        return _run_voice(config, action, value, notify, config.endpoint, prepared, cancel=cancel)
    return _managed_voice(
        config,
        action,
        value,
        notify,
        protected=False,
        prepared=prepared,
        confirmation=confirmation,
        cancel=cancel,
    )


def _voices_locked(
    config: AudioConfig,
    action: str,
    value: str,
    notify: Notify,
    prepared: models.Prepared | None,
    confirmation: SnapshotConfirmation | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    if action in READ_ONLY_VOICES:
        return _dispatch_voice(config, action, value, notify, prepared, confirmation, cancel)
    if action in DANGEROUS_VOICES:
        endpoint = config.endpoint
        if endpoint is None or _target_is_own(_endpoint_peer(endpoint, cancel=cancel), _snapshot()):
            _preflight_pending(cancel)
    with _lock(VOICES_DB, cancel):
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        return _dispatch_voice(config, action, value, notify, prepared, confirmation, cancel)


def _voices(
    config: AudioConfig,
    action: str,
    value: str,
    notify: Notify,
    cancel: Event | None = None,
    expected: str | None = None,
) -> dict[str, Any]:
    if cancel is not None and cancel.is_set():
        raise AudioError("closed", CANCELLED_MESSAGE)
    if action == "add":
        with models.prepare(value, notify, cancel=cancel, expected=expected) as prepared:
            if cancel is not None and cancel.is_set():
                raise AudioError("closed", CANCELLED_MESSAGE)
            confirmation = _snapshot_confirmation(prepared[0], cancel)
            if cancel is not None and cancel.is_set():
                raise AudioError("closed", CANCELLED_MESSAGE)
            return _voices_locked(config, action, value, notify, prepared, confirmation, cancel)
    return _voices_locked(config, action, value, notify, None, None, cancel)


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
    config: AudioConfig,
    run: Running,
    process: psutil.Process,
    action: str,
    cancel: Event | None = None,
) -> dict[str, Any]:
    result = ready(
        run,
        process,
        min(config.timeout, LIVE_TIMEOUT),
        cancel=cancel,
    )
    if action == "start":
        finalize(run, result)
    result["restart_required"] = run.needs_restart(config)
    return result


def _idle(config: AudioConfig, run: Running | None) -> dict[str, Any]:
    check_port(config.port)
    if run:
        raise AudioError(
            "crashed", "Процесс завершился или запись устарела. Запустите движок повторно"
        )
    path = runtime.discover(config.executable)
    if not path or not path.is_file():
        return {"state": "missing"}
    return runtime.inspect(path) | {"state": "stopped"}


def _stop_or_restart(
    config: AudioConfig,
    action: str,
    notify: Notify,
    run: Running | None,
    timeout: float | None = None,
) -> dict[str, Any]:
    if action == "restart" and _port_reserved(config.port):
        raise AudioError("busy", RESERVED_MESSAGE)
    if run:
        run.stop(timeout)
    if action == "stop":
        return {"state": "stopped"}
    return start(config, notify)


def _live_or_start(
    config: AudioConfig,
    action: str,
    notify: Notify,
    run: Running | None,
    process: psutil.Process | None,
    engines: set[str] | None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    if run and not run.pid:
        return {"state": "starting"}
    if run and process:
        return _live(config, run, process, action, cancel)
    if action == "start":
        result = start(config, notify, cancel)
        if engines is not None and (launched := _owned_state()):
            engines.add(launched.token)
        return result
    return _idle(config, run)


def _managed_action(
    config: AudioConfig,
    action: str,
    notify: Notify,
    engines: set[str] | None,
    cancel: Event | None = None,
    deadline: float | None = None,
) -> dict[str, Any]:
    run = _owned_state()
    if action == "stop" and engines is not None and (not run or run.token not in engines):
        return {"state": "unowned"}
    _ensure_no_pending(cancel)
    process = run.process() if run and run.pid else None
    if action in ("stop", "restart"):
        timeout = None if deadline is None else max(0.0, deadline - time.monotonic())
        return _stop_or_restart(config, action, notify, run, timeout)
    if action in ("install", "update-engine", "remove"):
        if process:
            raise AudioError("running", "Сначала остановите движок")
        return installation(action, notify)
    return _live_or_start(config, action, notify, run, process, engines, cancel)


def _execute_unlocked(
    config: AudioConfig,
    action: str,
    value: str,
    cancel: Event | None = None,
) -> dict[str, Any]:
    if action == "hub":
        return models.catalog(value, cancel=cancel)
    if action in ("discover", "verify"):
        return runtime.inspect(
            runtime.discover(config.executable),
            probe=action == "verify",
            cancel=cancel,
        )
    if action == "pending":
        return _pending_report()
    if action == "status":
        if config.endpoint:
            return probe(config.endpoint, config.timeout, cancel=cancel) | {"state": "external"}
        return _managed_status(config, cancel)
    raise AudioError("operation", "Неизвестная операция")


def _status_value(data: Any) -> Status:
    def is_text(value: Any) -> bool:
        return isinstance(value, str)

    def is_bool(value: Any) -> bool:
        return type(value) is bool

    def is_int(value: Any) -> bool:
        return type(value) is int

    def is_devices(value: Any) -> bool:
        return isinstance(value, dict) and all(
            isinstance(key, str) and type(item) is bool for key, item in value.items()
        )

    def is_installation(value: Any) -> bool:
        return value in ("managed", "existing")

    def is_device(value: Any) -> bool:
        return value in ("cpu", "gpu")

    schemas: dict[str, dict[str, Callable[[Any], bool]]] = {
        "missing": {"state": is_text},
        "starting": {"state": is_text},
        "unresponsive": {"state": is_text},
        "external": {
            "state": is_text,
            "version": is_text,
            "devices": is_devices,
            "endpoint": is_text,
        },
        "stopped": {
            "state": is_text,
            "executable": is_text,
            "version": is_text,
            "installation": is_installation,
        },
        "ready": {
            "state": is_text,
            "version": is_text,
            "devices": is_devices,
            "endpoint": is_text,
            "pid": is_int,
            "executable": is_text,
            "port": is_int,
            "device": is_device,
            "threads": is_int,
            "restart_required": is_bool,
        },
    }
    state_name = data.get("state") if isinstance(data, dict) else None
    if not isinstance(state_name, str) or state_name not in schemas:
        raise AudioError("invalid", "Некорректный ответ о состоянии движка")
    schema = schemas[state_name]
    if set(data) != set(schema) or not all(schema[key](data[key]) for key in schema):
        raise AudioError("invalid", "Некорректный ответ о состоянии движка")
    return cast(Status, data)


def status(config: AudioConfig, *, cancel: Event | None = None) -> Status:
    return _status_value(execute(config, "status", cancel=cancel))


def execute(
    config: AudioConfig,
    action: str,
    value: str = "",
    *,
    notify: Notify = lambda _: None,
    engines: set[str] | None = None,
    cancel: Event | None = None,
    timeout: float | None = None,
    expected: str | None = None,
) -> dict[str, Any]:
    deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
    effective_cancel = _DeadlineEvent(deadline, cancel) if deadline is not None else cancel
    try:
        folder = runtime.root()
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        if action not in (
            *CONTROLS,
            *VOICES,
            "status",
            "discover",
            "verify",
            "hub",
            "pending",
            "recover",
        ):
            raise AudioError("operation", "Неизвестная операция")
        if action in ("status", "discover", "verify", "hub", "pending"):
            return _execute_unlocked(config, action, value, effective_cancel)
        if action == "recover":
            return _recover_pending()
        if config.endpoint and action in CONTROLS:
            raise AudioError("external", "Внешним экземпляром управляет владелец")
        if action in CONTROLS:
            _preflight_pending(effective_cancel)
        if action in VOICES:
            return _voices(config, action, value, notify, effective_cancel, expected)
        if effective_cancel is not None and effective_cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        with _lock(CONTROL_DB, effective_cancel):
            return _managed_action(config, action, notify, engines, effective_cancel, deadline)
    except AudioError as exc:
        _raise_audio_error(exc, deadline, cancel)
    except sqlite3.Error as exc:
        raise AudioError("busy", BUSY_MESSAGE) from exc
    except (OSError, HTTPException, psutil.Error, subprocess.SubprocessError) as exc:
        raise AudioError("runtime", f"Ошибка доступа к ресурсу ({type(exc).__name__})") from exc
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError) as exc:
        raise AudioError(
            "invalid", "Проверьте UUID, источник, манифест и формат ответа API"
        ) from exc
