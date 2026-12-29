"""Фоновый исполнитель, не удерживающий выход процесса Anki."""

from collections.abc import Callable
from concurrent.futures import Future
from queue import Empty, SimpleQueue
from threading import Lock, Thread
from typing import Any


class DaemonExecutor:
    """Однопоточный исполнитель, который не мешает завершению процесса."""

    def __init__(self) -> None:
        self._jobs: SimpleQueue[
            tuple[Future[Any], Callable[..., Any], tuple[Any, ...], dict[str, Any]] | None
        ] = SimpleQueue()
        self._lock = Lock()
        self._closed = False
        self._thread = Thread(target=self._run, daemon=True, name="anki-toolkit-audio")
        self._thread.start()

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        future: Future[Any] = Future()
        with self._lock:
            if self._closed:
                raise RuntimeError("Нельзя добавлять задачи после остановки исполнителя")
            self._jobs.put((future, fn, args, kwargs))
        return future

    def _run(self) -> None:
        while (item := self._jobs.get()) is not None:
            future, fn, args, kwargs = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:
                future.set_exception(exc)
            except BaseException as exc:
                future.set_exception(exc)
                raise
            else:
                future.set_result(result)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        with self._lock:
            if cancel_futures:
                while True:
                    try:
                        item = self._jobs.get_nowait()
                    except Empty:
                        break
                    if item is None:
                        self._jobs.put(None)
                        break
                    item[0].cancel()
            if not self._closed:
                self._closed = True
                self._jobs.put(None)
        if wait:
            self._thread.join()
