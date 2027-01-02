"""Асинхронное получение дорожек для нескольких потребителей одного процесса."""

import hashlib
import logging
import threading
from concurrent.futures import Future
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from threading import Event
from time import perf_counter, sleep
from typing import Any
from uuid import uuid4

from anki_toolkit.core.config import AudioConfig, Config
from anki_toolkit.core.speech import Profile
from anki_toolkit.dictionaries import DictionaryError, DictionaryService

from . import cache, dsp, service, speech
from .cache import digest
from .executor import DaemonExecutor
from .transport import AudioError, canonical_endpoint

_SYNTHESIS_CONDITION = threading.Condition()
_SYNTHESIS_ACTIVE = False
_STOP_CONDITION = threading.Condition()
_STOP_WORKER: threading.Thread | None = None
_STOP_SHUTDOWN = False
_PENDING_STOPS: list[tuple[AudioConfig, set[str]]] = []
_DEFERRED_STOP_TIMEOUT = 5.0
_SYNTHESIS_KEY_VERSION = 1
_PROCESSING_KEY_VERSION = 1
_DICTIONARY_STAMP_VERSION = 1
_PRONUNCIATION_RULES_VERSION = 2
_CLOSED = "Очередь закрыта"
_LOG = logging.getLogger(__name__)


def _try_acquire_synthesis() -> bool:
    global _SYNTHESIS_ACTIVE
    with _SYNTHESIS_CONDITION:
        if _SYNTHESIS_ACTIVE:
            _SYNTHESIS_CONDITION.wait(0.05)
            return False
        _SYNTHESIS_ACTIVE = True
        return True


def _release_synthesis() -> None:
    global _SYNTHESIS_ACTIVE
    with _SYNTHESIS_CONDITION:
        _SYNTHESIS_ACTIVE = False
        _SYNTHESIS_CONDITION.notify_all()


def _schedule_stop(audio: AudioConfig, engines: set[str]) -> None:
    global _STOP_SHUTDOWN, _STOP_WORKER
    with _STOP_CONDITION:
        _PENDING_STOPS.append((audio, engines))
        if _STOP_WORKER is None:
            _STOP_SHUTDOWN = False
            _STOP_WORKER = threading.Thread(
                target=_run_stop_worker, daemon=True, name="anki-toolkit-engine-stop"
            )
            _STOP_WORKER.start()
        _STOP_CONDITION.notify_all()


def _run_stop_worker() -> None:
    global _STOP_WORKER
    while True:
        with _STOP_CONDITION:
            while not _PENDING_STOPS and not _STOP_SHUTDOWN:
                _STOP_CONDITION.wait()
            if not _PENDING_STOPS:
                _STOP_WORKER = None
                _STOP_CONDITION.notify_all()
                return
            audio, engines = _PENDING_STOPS[0]
        try:
            stop_engines(audio, engines, timeout=_DEFERRED_STOP_TIMEOUT)
        except Exception:
            _LOG.exception("Не удалось остановить движок после синтеза; повторяю попытку.")
            sleep(1.0)
        else:
            with _STOP_CONDITION:
                _PENDING_STOPS.pop(0)
                _STOP_CONDITION.notify_all()


def shutdown_stops(timeout: float) -> bool:
    """Дожидается остановки движков и завершает фоновый обработчик."""
    global _STOP_SHUTDOWN
    deadline = perf_counter() + max(0.0, timeout)
    with _STOP_CONDITION:
        while _PENDING_STOPS:
            remaining = deadline - perf_counter()
            if remaining <= 0:
                return False
            _STOP_CONDITION.wait(remaining)
        _STOP_SHUTDOWN = True
        _STOP_CONDITION.notify_all()
        worker = _STOP_WORKER
    if worker is not None:
        worker.join(max(0.0, deadline - perf_counter()))
    return worker is None or not worker.is_alive()


def stop_engines(
    audio: AudioConfig,
    engines: set[str],
    *,
    timeout: float | None = None,
    cancel: Event | None = None,
) -> dict[str, Any]:
    """Останавливает движки после завершения текущего синтеза."""
    global _SYNTHESIS_ACTIVE
    deadline = None if timeout is None else perf_counter() + max(0.0, timeout)
    while True:
        with _SYNTHESIS_CONDITION:
            if not _SYNTHESIS_ACTIVE:
                _SYNTHESIS_ACTIVE = True
                break
            if cancel is not None and cancel.is_set():
                _schedule_stop(audio, engines)
                return {"state": "unowned"}
            if deadline is None:
                _SYNTHESIS_CONDITION.wait(0.05)
                continue
            remaining = deadline - perf_counter()
            if remaining <= 0:
                raise AudioError("busy", "Движок ещё используется синтезом")
            _SYNTHESIS_CONDITION.wait(remaining)
    try:
        remaining = None if deadline is None else max(0.0, deadline - perf_counter())
        return service.execute(audio, "stop", engines=engines, timeout=remaining)
    finally:
        _release_synthesis()


@dataclass(frozen=True)
class Request:
    text: str
    mode: str = "word"
    accent: int | None = None
    variant: int | None = None
    engine_accent: bool = False
    profile: Profile | None = None
    force: bool = False


@dataclass(frozen=True)
class Recording:
    path: Path
    key: str
    source: str
    origin: str
    identity: dict[str, Any]
    processing: dict[str, Any]
    seconds: dict[str, float]


def _signature(path: Path) -> tuple[str, int, int, int]:
    info = path.stat()
    return str(path.resolve()), info.st_ino, info.st_size, info.st_mtime_ns


def pronunciation_stamp(config: Config, mode: str) -> str:
    directory = config.dictionaries.data_dir
    if mode == "sentence" or not directory:
        return ""
    try:
        generations = DictionaryService(Path(directory)).frequency_generations()
    except DictionaryError as exc:
        raise AudioError("dictionary", f"Ошибка словаря: {exc.message}") from exc
    return digest(_DICTIONARY_STAMP_VERSION, sorted(generations.items()))


def _canonical(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _canonical(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(_canonical(x) for x in value)
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _keys(config: Config, request: Request, profile: Profile) -> tuple[str, str]:
    audio = config.audio
    scope: object = audio.endpoint
    if not scope:
        path = service.runtime.discover(audio.executable)
        scope = (
            audio.port,
            audio.executable,
            _signature(path) if path and path.is_file() else None,
        )
    options = asdict(request)
    options.pop("profile")
    options.pop("force")
    synthesis = profile.synthesis_settings()
    processing = profile.processing_settings()
    return (
        digest(_SYNTHESIS_KEY_VERSION, scope, options, _canonical(synthesis)),
        digest(_PROCESSING_KEY_VERSION, _canonical(processing)),
    )


@dataclass
class _Job:
    request: Request
    profile: Profile
    background: bool
    id: str = field(default_factory=lambda: uuid4().hex)
    consumers: list["Operation"] = field(default_factory=list)
    started: float = field(default_factory=perf_counter)
    times: dict[str, float] = field(default_factory=dict)
    state: str = "checking"
    stamp: str = ""
    key: str = ""
    effects: str = ""
    pronunciation: speech.Pronunciation | None = None
    engines: set[str] | None = None
    cancel: Event | None = None

    def check(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise AudioError("closed", _CLOSED)

    def analyze(self, config: Config) -> speech.Pronunciation:
        if self.pronunciation is None:
            r = self.request
            self.pronunciation = replace(
                speech.analyze(
                    config,
                    r.text,
                    r.mode,
                    accent=r.accent,
                    variant=r.variant,
                    engine_accent=r.engine_accent,
                ),
                analysis=None,
                limitation=None,
            )
        return self.pronunciation

    def find(
        self, config: Config, owner: str, *, raw: bool = False
    ) -> Recording | tuple[dict[str, Any], bytes] | None:
        if self.request.force:
            return None
        cache.repair_stale(self.cancel)
        with cache.transaction(cancel=self.cancel) as db:
            row = db.execute("SELECT * FROM bindings WHERE request=?", (self.key,)).fetchone()
        if not row or (self.profile.model and self.profile.model != row["model"]):
            return None
        recheck = (
            row["stamp"] != self.stamp
            or row["automatic"] is None
            or (
                row["automatic"] == "accent"
                and row["rules_version"] != _PRONUNCIATION_RULES_VERSION
            )
        )
        pronunciation = self.analyze(config) if recheck else None
        identity = dict(row)
        if pronunciation is not None:
            if row["pronunciation"] != digest(asdict(pronunciation)):
                return None
            identity["automatic"] = _automatic(self.request, pronunciation)
        identity["rules_version"] = _PRONUNCIATION_RULES_VERSION
        source = row["source"]
        key = digest(source, self.effects)
        with cache.transaction(cancel=self.cancel) as db:
            if not db.execute(
                "SELECT 1 FROM bindings WHERE request=? AND source=?", (self.key, source)
            ).fetchone():
                return None
            db.execute(
                "UPDATE bindings SET stamp=?, automatic=?, rules_version=? WHERE request=?",
                (self.stamp, identity["automatic"], _PRONUNCIATION_RULES_VERSION, self.key),
            )
            if hit := cache.lookup(db, key, owner):
                return Recording(hit[0], key, source, "hit", identity, hit[1], self.times)
            if raw and (hit := cache.lookup(db, source, owner)):
                return identity, hit[0].read_bytes()
        return None

    def synthesize(self, config: Config, owner: str) -> tuple[dict[str, Any], bytes]:
        start = perf_counter()
        self.check()
        pronunciation = self.analyze(config)
        self.check()
        if not config.audio.endpoint:
            state = service.execute(config.audio, "start", engines=self.engines, cancel=self.cancel)
            if state.get("restart_required") or state["state"] != "ready":
                raise AudioError("engine", "Проверьте состояние и настройки локального движка")
        self.check()
        plan = speech.prepare(config, pronunciation, self.profile, cancel=self.cancel)
        self.times["prepare"] = perf_counter() - start
        start = perf_counter()
        generation = cache.generation(cancel=self.cancel)
        data = speech.synthesize(plan, cancel=self.cancel)
        self.check()
        self.times["synthesis"] = perf_counter() - start
        voice = plan.voice
        identity: dict[str, Any] = {
            "request": self.key,
            "endpoint": canonical_endpoint(plan.endpoint, cancel=self.cancel),
            "configured": config.audio.endpoint,
            "engine": plan.version,
            "model": voice["model"],
            "version": voice["version"],
            "speaker": voice["speaker"],
            "style": voice["style"]["id"],
            "stamp": self.stamp,
            "pronunciation": digest(asdict(pronunciation)),
            "query": digest(plan.query),
        }
        source = digest(identity | {"stamp": ""}, hashlib.sha256(data).hexdigest())
        identity["source"] = source
        identity["automatic"] = _automatic(self.request, pronunciation)
        identity["rules_version"] = _PRONUNCIATION_RULES_VERSION
        with cache.transaction(cancel=self.cancel) as db:
            if cache.generation(db) == generation:
                cache.publish(db, source, source, "wav", data, {}, owner)
                db.execute(
                    """INSERT OR REPLACE INTO bindings(
                    request,endpoint,configured,engine,model,version,speaker,style,stamp,
                    pronunciation,source,query,automatic,rules_version) VALUES
                    (:request,:endpoint,:configured,:engine,:model,:version,:speaker,:style,
                     :stamp,:pronunciation,:source,:query,:automatic,:rules_version)""",
                    identity,
                )
        return identity, data

    def generate(self, config: Config, owner: str, processor: dsp.Processor) -> Recording:
        while not _try_acquire_synthesis():
            self.check()
        try:
            self.check()
            self.key, self.effects = _keys(config, self.request, self.profile)
            stamp = pronunciation_stamp(config, self.request.mode)
            if self.stamp != stamp:
                self.pronunciation = None
                self.stamp = stamp
            found = self.find(config, owner, raw=True)
            if isinstance(found, Recording):
                return found
            self.check()
            identity, data = found or self.synthesize(config, owner)
            self.check()
            source = identity["source"]
            key = digest(source, self.effects)
            start = perf_counter()
            output, report = processor.process(data, self.profile, 0, cancel=self.cancel)
            self.check()
            self.times["processing"] = perf_counter() - start
            details = asdict(report.output) | {"gain_db": report.gain_db}
            details.pop("envelope")
            with cache.transaction(cancel=self.cancel) as db:
                path = cache.publish(db, key, source, self.profile.format, output, details, owner)
            return Recording(
                path, key, source, "source" if found else "generated", identity, details, self.times
            )
        finally:
            _release_synthesis()


def _automatic(request: Request, pronunciation: speech.Pronunciation) -> str:
    if (
        request.mode == "sentence"
        or pronunciation.notation
        or request.engine_accent
        or request.accent is not None
    ):
        return ""
    return "accent" if pronunciation.reading else "reading"


class Operation:
    def __init__(self, job: _Job, queue: "GenerationQueue | None" = None):
        self.id = uuid4().hex
        self.job_id = job.id
        self._job = job
        self._queue = queue
        self._future: Future[Recording] = Future()

    @property
    def state(self) -> str:
        if self._future.done():
            if self._future.cancelled():
                return "cancelled"
            return "error" if self._future.exception() else "success"
        return self._job.state

    def cancel(self) -> bool:
        cancelled = self._future.cancel()
        if cancelled and self._queue is not None:
            self._queue._cancelled(self)
        return cancelled

    def result(self, timeout: float | None = None) -> Recording:
        return self._future.result(timeout)


class GenerationQueue(AbstractContextManager):
    def __init__(
        self,
        config: Config,
        *,
        capacity: int = 64,
        processor: dsp.Processor | None = None,
        engines: set[str] | None = None,
        cancel: Event | None = None,
    ):
        self.config = config
        self.engines = engines
        self.processor = processor or dsp.Processor()
        self.capacity = capacity
        self.owner = uuid4().hex
        self._claim = cache.claim(self.owner)
        self._condition = threading.Condition()
        self._jobs: dict[Request, _Job] = {}
        self._closed = False
        self._cancel = cancel or Event()
        self._reader = DaemonExecutor()
        self._reader_futures: set[Future] = set()
        self._worker = threading.Thread(
            target=self._run, daemon=True, name="anki-toolkit-generation"
        )
        self._worker.start()

    def submit(self, request: Request, *, background: bool = False) -> Operation:
        if request.mode not in ("word", "sentence"):
            raise AudioError("input", "Укажите режим word или sentence")
        profile = request.profile or self.config.audio.profile(request.mode)
        request = replace(request, profile=profile)
        with self._condition:
            if self._closed:
                raise AudioError("closed", _CLOSED)
            job = self._jobs.get(request)
            if job is None:
                if len(self._jobs) >= self.capacity:
                    raise AudioError("full", "Очередь заполнена")
                job = _Job(request, profile, background, engines=self.engines, cancel=self._cancel)
                self._jobs[request] = job

            operation = Operation(job, self)
            job.consumers.append(operation)
            if len(job.consumers) == 1:
                future = self._reader.submit(self._perform, job, False)
                with self._condition:
                    self._reader_futures.add(future)
                future.add_done_callback(self._reader_finished)
            job.background &= background
            return operation

    def _reader_finished(self, future: Future) -> None:
        with self._condition:
            self._reader_futures.discard(future)
            self._condition.notify_all()

    def _cancelled(self, operation: Operation) -> None:
        with self._condition:
            job = operation._job
            if self._jobs.get(job.request) is not job or job.state not in ("checking", "waiting"):
                return
            if any(op.state != "cancelled" for op in job.consumers):
                return
            self._jobs.pop(job.request, None)
            self._condition.notify()

    def _drop(self, job: _Job) -> None:
        if self._jobs.get(job.request) is job:
            self._jobs.pop(job.request, None)

    def _next(self) -> _Job | None:
        background = None
        for job in self._jobs.values():
            if job.state == "waiting" and not job.background:
                return job
            if job.state == "checking" and not job.background:
                return None
            if job.state == "waiting" and background is None:
                background = job
        return background

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._next())
                if self._closed:
                    return
                job = self._next()
                assert job
                job.state = "running"
            self._perform(job, True)

    def probe(self, request: Request) -> Recording | None:
        """Проверить актуальность и удерживать готовый файл до закрытия очереди."""
        profile = request.profile or self.config.audio.profile(request.mode)
        job = _Job(request, profile, True, cancel=self._cancel)
        result = self._lookup(job)
        if result is None:
            job.analyze(self.config)
        return result

    def _lookup(self, job: _Job) -> Recording | None:
        job.check()
        if job.profile.style_id is None:
            raise AudioError(
                "voice",
                "Выберите стиль голоса в настройках профиля",
                reason="audioStyleMissing",
            )
        job.key, job.effects = _keys(self.config, job.request, job.profile)
        job.stamp = pronunciation_stamp(self.config, job.request.mode)
        job.check()
        result = job.find(self.config, self.owner)
        return result if isinstance(result, Recording) else None

    def _check(self, job: _Job) -> Recording | None:
        if result := self._lookup(job):
            return result
        with self._condition:
            job.state = "waiting"
            self._condition.notify()
        return None

    def _perform(self, job: _Job, generate: bool) -> None:
        try:
            with self._condition:
                if all(op.state == "cancelled" for op in job.consumers):
                    self._drop(job)
                    self._condition.notify()
                    return
            result = (
                job.generate(self.config, self.owner, self.processor)
                if generate
                else self._check(job)
            )
            if result is None:
                return
            job.times["total"] = perf_counter() - job.started
            self._finish(job, result, None)
        except Exception as exc:
            error = (
                exc
                if isinstance(exc, AudioError)
                else AudioError("generation", f"Ошибка генерации: {exc}")
            )
            if not isinstance(exc, AudioError):
                # Исходная причина нужна потребителям для локализации системных ошибок.
                error.__cause__ = exc
            self._finish(job, None, error)

    def _finish(self, job: _Job, result: Recording | None, error: AudioError | None) -> None:
        with self._condition:
            self._drop(job)
            self._condition.notify()
            for op in job.consumers:
                if op._future.set_running_or_notify_cancel():
                    if error:
                        op._future.set_exception(error)
                    else:
                        assert result
                        op._future.set_result(result)

    def _cancel_pending(self) -> None:
        with self._condition:
            self._closed = True
            operations = [
                op for job in self._jobs.values() if job.state != "running" for op in job.consumers
            ]
            self._condition.notify()
        for op in operations:
            op.cancel()

    def cancel(self) -> None:
        self._cancel.set()
        self._cancel_pending()

    def _wait_finished(self, deadline: float | None) -> None:
        while True:
            with self._condition:
                if not self._reader_futures and not self._worker.is_alive():
                    return
                left = None if deadline is None else deadline - perf_counter()
                if left is not None and left <= 0:
                    raise AudioError("busy", "Очередь ещё завершает работу")
                self._condition.wait(0.05 if left is None else min(0.05, left))

    def _delete_pins(self, timeout: float | None) -> None:
        transaction = cache.transaction() if timeout is None else cache.transaction(timeout)
        with transaction as db:
            db.execute("DELETE FROM pins WHERE owner=?", (self.owner,))

    def _finish_close(self, deadline: float | None, *, keep_pins: bool) -> None:
        self._worker.join(0 if deadline is None else max(0.0, deadline - perf_counter()))
        if keep_pins:
            return
        remaining = None if deadline is None else max(0.0, deadline - perf_counter())
        try:
            self._delete_pins(remaining)
        except AudioError as exc:
            if exc.kind != "cache":
                raise

    def close(
        self,
        *,
        cancel: bool = False,
        timeout: float | None = None,
        keep_pins: bool = False,
    ) -> None:
        if cancel:
            self._cancel.set()
        self._cancel_pending()
        deadline = None if timeout is None else perf_counter() + timeout
        self._reader.shutdown(wait=False, cancel_futures=True)
        self._wait_finished(deadline)
        try:
            self._finish_close(deadline, keep_pins=keep_pins)
        finally:
            if not keep_pins:
                claim, self._claim = self._claim, None
                if claim is not None:
                    cache.release(self.owner, claim)

    def __exit__(self, *args: object) -> None:
        self.close()
