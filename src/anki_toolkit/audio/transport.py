"""Раздельные каналы API и публичных загрузок."""

import contextlib
import hashlib
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

LIMIT = 128 * 1024**2
MODEL_LIMIT = 2 * 1024**3
LIMIT_ERROR = "Превышено ограничение объёма или времени загрузки"
API_ERROR = "Ожидался JSON AivisSpeech в пределах 128 МиБ"
UNREACHABLE = "Нет соединения. Проверьте адрес, сеть и тайм-аут"


class AudioError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Progress:
    stage: str
    completed: int = 0
    total: int | None = None


Notify = Callable[[Progress], None]


class _Redirect(HTTPRedirectHandler):
    def __init__(self, public: bool, deadline: float | None = None):
        self.public = public
        self.deadline = deadline

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not self.public or urlsplit(newurl).scheme != "https":
            raise AudioError("redirect", "Перенаправление запрещено")
        if self.deadline is not None:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise AudioError("unavailable", UNREACHABLE)
            current = req.timeout
            req.timeout = remaining if current is None else min(current, remaining)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(request: Request, timeout: float, public: bool, deadline: float | None = None):
    handlers = [] if public else [ProxyHandler({})]
    try:
        return build_opener(*handlers, _Redirect(public, deadline)).open(request, timeout=timeout)
    except HTTPError as exc:
        with exc:
            detail = ""
            if not public:
                with contextlib.suppress(ValueError, TypeError, KeyError, RecursionError):
                    detail = str(json.loads(exc.read(4096))["detail"])[:500]
            raise AudioError("http", f"HTTP {exc.code} {detail}".strip()) from exc
    except (OSError, HTTPException) as exc:
        raise AudioError("unavailable", UNREACHABLE) from exc


def request(
    url: str,
    method: str = "GET",
    *,
    timeout: float = 10,
    public: bool = False,
    body: Iterator[bytes] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    deadline = time.monotonic() + timeout
    req = Request(url, data=body, headers=headers or {}, method=method)
    with _open(req, timeout, public, deadline) as response:
        if response.status == 204:
            return None
        raw = _read_api(response, deadline)
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise AudioError("incompatible", API_ERROR) from exc


def download(
    url: str,
    target: Path,
    notify: Notify,
    *,
    digest: str | None = None,
    size: int | None = None,
    limit: int = MODEL_LIMIT,
) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
        raise AudioError("source", "Нужна прямая ссылка HTTPS")
    actual = hashlib.sha256()
    count = 0
    deadline = time.monotonic() + 1800
    with (
        _open(Request(url), 60, True, deadline) as response,
        target.open("xb") as out,
    ):
        length = response.headers.get("Content-Length")
        total = int(length) if length else size
        if total is not None and not 0 < total <= limit:
            raise AudioError("size", "Недопустимый размер загрузки")
        while chunk := _read_chunk(response, deadline):
            count += len(chunk)
            if count > limit or time.monotonic() > deadline:
                raise _limit()
            actual.update(chunk)
            out.write(chunk)
            notify(Progress("Загрузка", count, total))
    if not count or any(n is not None and n != count for n in (size, total)):
        raise AudioError("truncated", "Файл загружен не полностью")
    if digest is not None and digest.lower() != actual.hexdigest():
        raise AudioError("checksum", "Не совпадает SHA-256")


def _set_timeout(response: Any, timeout: float) -> None:
    raw = getattr(getattr(response, "fp", None), "raw", None)
    sock = getattr(raw, "_sock", None)
    if sock is not None:
        sock.settimeout(max(0.01, timeout))


def _limit() -> AudioError:
    return AudioError("limit", LIMIT_ERROR)


def _read_chunk(response: Any, deadline: float) -> bytes:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _limit()
    _set_timeout(response, min(60, remaining))
    try:
        return response.read1(1024**2)
    except TimeoutError as exc:
        raise _limit() from exc


def _read_api(response: Any, deadline: float) -> bytes:
    data = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AudioError("unavailable", UNREACHABLE)
        _set_timeout(response, remaining)
        try:
            chunk = response.read1(1024**2)
        except OSError as exc:
            raise AudioError("unavailable", UNREACHABLE) from exc
        if not chunk:
            return bytes(data)
        data.extend(chunk)
        if len(data) > LIMIT:
            raise AudioError("incompatible", API_ERROR)


def upload(endpoint: str, file: Path, notify: Notify) -> None:
    boundary = uuid4().hex
    start = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        'filename="model.aivmx"\r\nContent-Type: application/octet-stream\r\n\r\n'
    ).encode()
    end = f"\r\n--{boundary}--\r\n".encode()
    size = file.stat().st_size
    if file.suffix.lower() != ".aivmx" or not file.is_file() or not 0 < size <= MODEL_LIMIT:
        raise AudioError("model", "Нужен непустой файл .aivmx до 2 ГиБ")

    def chunks() -> Iterator[bytes]:
        yield start
        sent = 0
        with file.open("rb") as stream:
            while chunk := stream.read(1024**2):
                sent += len(chunk)
                if sent > size:
                    raise AudioError("model", "Размер модели изменился при чтении")
                yield chunk
                notify(Progress("Передача модели", sent, size))
        if sent != size:
            raise AudioError("model", "Размер модели изменился при чтении")
        yield end

    request(
        endpoint + "/aivm_models/install",
        "POST",
        timeout=300,
        body=chunks(),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(start) + size + len(end)),
        },
    )
