"""Граница между обращениями к файлам и штатной заменой дополнения."""

from collections.abc import Iterator
from contextlib import contextmanager
from threading import Condition, Event


class Lifetime:
    def __init__(self) -> None:
        self.stopped = Event()
        self._idle = Condition()
        self._active: set[Event] = set()

    @contextmanager
    def use(self, cancel: Event | None = None) -> Iterator[bool]:
        token = cancel or Event()
        with self._idle:
            admitted = not self.stopped.is_set()
            if admitted:
                self._active.add(token)
        try:
            yield admitted
        finally:
            if admitted:
                with self._idle:
                    self._active.remove(token)
                    self._idle.notify_all()

    def stop(self, timeout: float = 10) -> bool:
        with self._idle:
            self.stopped.set()
            for cancel in self._active:
                cancel.set()
            return self._idle.wait_for(lambda: not self._active, timeout)


lifetime = Lifetime()
