"""Ограниченный журнал операции. Во время чтения словаря нет файлового вывода."""

import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from time import perf_counter_ns
from uuid import uuid4


class Trace:
    def __init__(
        self,
        *,
        detailed: bool = False,
        components: tuple[str, ...] = (),
        requests: tuple[str, ...] = (),
        limit: int = 10000,
        size: int = 4194304,
    ):
        self.id = uuid4().hex
        self.detailed = detailed
        self.components = components
        self.requests = requests
        self.limit = limit
        self.size = size
        self.data = bytearray()
        self.counts: Counter[str] = Counter()
        self.dropped = 0
        self.sequence = 0
        self.shows: dict[str, str] = {}

    def event(
        self,
        component: str,
        name: str,
        outcome: str = "ok",
        *,
        source: str = "python",
        **fields: object,
    ) -> None:
        request = _request.get()
        if (self.components and component not in self.components) or (
            self.requests and request not in self.requests
        ):
            return
        self.counts[f"{component}.{name}"] += 1
        self.sequence += 1
        if self.sequence > self.limit or self.dropped:
            self.dropped += 1
            return
        span, parent = _span.get()
        if component == "card" and name == "html":
            self.shows[str(fields["context"])] = span
        record = {
            "version": 1,
            "trace_id": self.id,
            "span_id": span,
            "parent_id": parent,
            "sequence": self.sequence,
            "time_ns": perf_counter_ns(),
            "source": source,
            "component": component,
            "name": name,
            "outcome": outcome,
            "request_id": request,
            "fields": fields,
        }
        line = (json.dumps(record, default=str, separators=(",", ":")) + "\n").encode()
        if len(self.data) + len(line) > self.size:
            self.dropped += 1
        else:
            self.data.extend(line)

    def save(self, path: Path) -> None:
        with path.open("xb") as file:
            file.write(self.data)
            file.write(
                (
                    json.dumps(
                        {
                            "version": 1,
                            "trace_id": self.id,
                            "summary": True,
                            "counts": self.counts,
                            "dropped": self.dropped,
                            "complete": not self.dropped,
                        }
                    )
                    + "\n"
                ).encode()
            )


current = ContextVar[Trace | None]("trace", default=None)
_request = ContextVar("request", default="1")
_span = ContextVar[tuple[str, str | None]]("span", default=("root", None))


@contextmanager
def operation(
    component: str, name: str, request: str | None = None, source: str = "python"
) -> Iterator[None]:
    trace = current.get()
    if trace is None:
        yield
        return
    token = _span.set((uuid4().hex, _span.get()[0]))
    key = _request.set(request if request is not None else _request.get())
    start = perf_counter_ns()
    outcome = "error"
    try:
        trace.event(component, name, "start", source=source)
        yield
        outcome = "ok"
    finally:
        trace.event(
            component,
            name,
            outcome,
            source=source,
            duration=perf_counter_ns() - start,
            unit="ns",
            boundary=name,
        )
        _request.reset(key)
        _span.reset(token)
