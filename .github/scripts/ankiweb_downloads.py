"""Чтение Downloads без загрузки стороннего кода в процесс с секретами.

Протокол входа и поля SharedListMineResponse сверены с ankiweb_auth.py и
ankiweb_schema.py в athulkrishna2015/ankiweb-api@02e9dc54795978badd9b54d090152f7887a314e6.
"""

import json
import os
import sys
from collections.abc import Iterator
from contextlib import closing
from http.client import HTTPResponse, HTTPSConnection
from http.cookies import SimpleCookie
from io import BytesIO
from pathlib import Path


def login_field(tag: int, value: str) -> bytes:
    if not value:
        raise ValueError
    data = value.encode()
    size = len(data)
    prefix = bytearray([tag])
    while size >= 128:
        prefix.append(128 | (size & 127))
        size >>= 7
    prefix.append(size)
    return bytes(prefix) + data


def varint(stream: BytesIO) -> int:
    result = 0
    for shift in range(0, 64, 7):
        (byte,) = stream.read(1)
        result |= (byte & 127) << shift
        if byte < 128 and result < 2**64:
            return result
    raise ValueError


def fields(data: bytes) -> Iterator[tuple[int, int, int | bytes]]:
    # Поля фиксированной ширины тоже отдаём как bytes: иначе известное поле
    # с неверным типом выглядело бы отсутствующим.
    stream = BytesIO(data)
    while stream.tell() < len(data):
        number, wire = divmod(varint(stream), 8)
        if not 0 < number < 2**29 or wire not in (0, 1, 2, 5):
            raise ValueError
        if wire in (1, 5):
            size = 8 if wire == 1 else 4
            if len(data) - stream.tell() < size:
                raise ValueError
            yield number, wire, stream.read(size)
            continue
        value = varint(stream)
        if wire == 0:
            yield number, wire, value
        else:
            if value > len(data) - stream.tell():
                raise ValueError
            yield number, wire, stream.read(value)


def downloads(data: bytes, addon: int) -> int:
    matches = []
    for number, wire, item in fields(data):
        if number != 1:
            continue
        if wire != 2 or not isinstance(item, bytes):
            raise ValueError
        record = list(fields(item))
        (item_id,) = [v for k, _, v in record if k == 1]
        if item_id == addon:
            counts = [v for k, _, v in record if k == 6]
            if len(counts) > 1:
                raise ValueError
            count = counts[0] if counts else 0
            if not isinstance(count, int) or count >= 2**32:
                raise ValueError
            matches.append(count)
    (result,) = matches
    return result


def read_message(response: HTTPResponse, limit: int) -> bytes:
    if response.status != 200:
        raise ValueError
    if (
        response.length is None
        and not response.chunked
        and response.headers.get("Content-Length") is not None
    ):
        raise ValueError
    data = response.read(limit + 1)
    if len(data) > limit or response.length:
        raise ValueError
    return data


def configured_addon() -> int:
    path = Path(__file__).resolve().parents[2] / "docs" / "ankiweb.json"
    return int(json.loads(path.read_text("utf-8"))["addon-id"])


def fetch() -> int:
    print("Вход в AnkiWeb", file=sys.stderr)
    body = login_field(10, os.environ["USERNAME"]) + login_field(18, os.environ["PASSWORD"])
    headers = {
        "Content-Type": "application/octet-stream",
        "Referer": "https://ankiweb.net/account/login",
    }
    with closing(HTTPSConnection("ankiweb.net", timeout=30)) as client:
        client.request("POST", "/svc/account/login", body, headers)
        with client.getresponse() as response:
            if [v for k, _, v in fields(read_message(response, 64 * 1024)) if k == 1] != [1]:
                raise ValueError
            cookies = SimpleCookie()
            for key, value in response.getheaders():
                if key.lower() == "set-cookie":
                    cookies.load(value)
            session = cookies["ankiweb"].value
            if not session:
                raise ValueError
        headers = {
            **headers,
            "Cookie": f"has_auth=1; ankiweb={session}",
            "Referer": "https://ankiweb.net/shared/mine",
        }
        print("Получение списка публикаций", file=sys.stderr)
        client.request("POST", "/svc/shared/list-mine", b"", headers)
        with client.getresponse() as response:
            data = read_message(response, 16 * 1024 * 1024)
        print("Проверка записи и числа скачиваний", file=sys.stderr)
        return downloads(data, configured_addon())


def main() -> None:
    try:
        count = fetch()
    except Exception:
        # Исключения HTTP и cookie могут содержать приватные данные.
        raise SystemExit("Не удалось получить достоверное число скачиваний AnkiWeb.") from None
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"downloads={count}\n")


if __name__ == "__main__":
    main()
