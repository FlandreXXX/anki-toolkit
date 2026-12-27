"""Минимальный HTTP-стенд для проверки API, multipart и независимых вызовов CLI."""

import copy
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from uuid import UUID

UID = "ac09666c-6ae1-4c73-b0e6-404aa5915cdb"
INSTALL_PATH = "/aivm_models/install"
MODELS_PATH = "/aivm_models/"
ENTRY = {
    "is_loaded": False,
    "is_update_available": True,
    "manifest": {
        "name": "Тест",
        "uuid": UID,
        "version": "1.0.0",
        "model_format": "ONNX",
        "model_architecture": "Style-Bert-VITS2",
        "speakers": [{"uuid": UID, "supported_languages": ["ja"]}],
    },
    "speakers": [
        {"speaker": {"speaker_uuid": UID, "name": "Голос", "styles": [{"name": "Стиль", "id": 13}]}}
    ],
}


def aivmx(content=b"payload", version="1.0.0", uid=UID, name="Тест"):
    manifest = {"uuid": uid, "version": version, "name": name}
    header = json.dumps({"__metadata__": {"aivm_manifest": json.dumps(manifest)}}).encode()
    return len(header).to_bytes(8, "little") + header + content


def parse_aivmx(data):
    if len(data) < 8:
        raise ValueError("короткий заголовок")
    size = int.from_bytes(data[:8], "little")
    if not 0 < size <= 100 * 1024**2 or 8 + size > len(data):
        raise ValueError("неверный размер заголовка")
    header = json.loads(data[8 : 8 + size].decode("utf8"))
    manifest = json.loads(header["__metadata__"]["aivm_manifest"])
    uid = str(UUID(manifest["uuid"]))
    version = manifest["version"]
    name = manifest.get("name", "Тест")
    if not isinstance(version, str) or not version or not isinstance(name, str):
        raise ValueError("неверный манифест")
    return uid, version, name, data[8 + size :]


def parse_multipart(headers, body):
    content_type = headers.get("Content-Type", "")
    match = re.fullmatch(r'multipart/form-data;\s*boundary=(?:"([^"]+)"|([^\s;]+))', content_type)
    if not match:
        raise ValueError("нет boundary multipart")
    boundary = (match.group(1) or match.group(2)).encode("ascii")
    if not 0 < len(boundary) <= 200 or b"\r\n" in boundary:
        raise ValueError("недопустимый boundary")
    opening = b"--" + boundary + b"\r\n"
    closing = b"\r\n--" + boundary + b"--\r\n"
    if not body.startswith(opening) or not body.endswith(closing):
        raise ValueError("неверные границы multipart")
    part = body[len(opening) : -len(closing)]
    head, separator, data = part.partition(b"\r\n\r\n")
    if not separator:
        raise ValueError("нет заголовков части")
    lines = head.decode("latin-1").split("\r\n")
    disposition = None
    part_type = None
    for line in lines:
        name, sep, value = line.partition(":")
        if not sep:
            raise ValueError("неверный заголовок части")
        lowered = name.strip().lower()
        if lowered == "content-disposition":
            disposition = value.strip()
        elif lowered == "content-type":
            part_type = value.strip().lower()
        else:
            raise ValueError("лишний заголовок части")
    if disposition is None or not re.fullmatch(
        r'form-data;\s*name="file";\s*filename="[^"\r\n]+"', disposition
    ):
        raise ValueError("ожидалось поле file")
    if part_type != "application/octet-stream":
        raise ValueError("неверный тип файла")
    if b"\r\n--" + boundary in data:
        raise ValueError("несколько частей или лишние данные")
    return data


def make_entry(uid, version="1.0.0", name="Тест", file_path=None):
    entry = copy.deepcopy(ENTRY)
    entry["manifest"]["uuid"] = uid
    entry["manifest"]["version"] = version
    entry["manifest"]["name"] = name
    entry["latest_version"] = "2.0.0"
    entry["is_update_available"] = version != "2.0.0"
    entry["speakers"][0]["speaker"]["speaker_uuid"] = uid
    entry["manifest"]["speakers"][0]["uuid"] = uid
    if file_path is not None:
        entry["file_path"] = str(file_path)
    return entry


class Handler(BaseHTTPRequestHandler):
    @property
    def catalog(self):
        assert isinstance(self.server, Server)
        return self.server

    def answer(self, status, data=None):
        raw = json.dumps(data).encode() if data is not None else b""
        self.send_response(status)
        if data is not None:
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
        else:
            self.send_header("Content-Length", "0")
        self.end_headers()
        if status != 204 and data is not None:
            self.wfile.write(raw)

    def reject(self, status, detail):
        self.answer(status, {"detail": detail})

    def gate(self, operation, uid, data):
        directory = self.catalog.model_dir
        path = directory / f"{uid}.aivmx" if directory is not None else None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as stream:
                stream.write(data[: max(1, len(data) // 2)])
                stream.flush()
        gate = self.catalog.gate_dir
        if gate is not None:
            gate.mkdir(parents=True, exist_ok=True)
            (gate / f"{operation}.started").write_text(str(os.getpid()), encoding="utf8")
            deadline = time.monotonic() + 30
            while not (gate / f"{operation}.release").exists():
                if time.monotonic() > deadline:
                    break
                time.sleep(0.02)
        if path is not None:
            path.write_bytes(data)

    def do_GET(self):
        self.catalog.requests.append(("GET", self.path))
        if self.path == "/version":
            self.answer(200, "1.3.1")
        elif self.path == "/engine_manifest":
            self.answer(200, {"uuid": "1b4a5014-d9fd-11ee-b97d-83c170a68ed3"})
        elif self.path == "/supported_devices":
            self.answer(200, {"cpu": True, "dml": False, "cuda": False})
        elif self.path == MODELS_PATH.rstrip("/"):
            self.answer(200, self.catalog.models)
        elif self.path.startswith(MODELS_PATH):
            uid = self.path[len(MODELS_PATH) :]
            if uid in self.catalog.models:
                self.answer(200, self.catalog.models[uid])
            else:
                self.reject(404, "Модель не установлена")
        else:
            self.reject(404, "Неизвестный маршрут")

    def read_body(self):
        length_header = self.headers.get("Content-Length")
        if length_header is None or not length_header.isdigit():
            self.reject(422, "Не указан размер тела")
            return None
        length = int(length_header)
        if length > 2 * 1024**3:
            self.reject(413, "Слишком большой запрос")
            return None
        data = self.rfile.read(length)
        if len(data) != length:
            self.reject(400, "Тело запроса оборвано")
            return None
        return data

    def install(self):
        body = self.read_body()
        if body is None:
            return
        try:
            uploaded = parse_multipart(self.headers, body)
            uid, version, name, content = parse_aivmx(uploaded)
            if content != b"payload":
                raise ValueError("недопустимое содержимое AIVMX")
        except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
            self.reject(422, f"Модель отклонена: {exc}")
            return
        self.gate("install", uid, uploaded)
        directory = self.catalog.model_dir
        file_path = directory / f"{uid}.aivmx" if directory is not None else None
        self.catalog.models[uid] = make_entry(uid, version, name, file_path=file_path)
        self.catalog.files[uid] = uploaded
        self.answer(204)

    def mutate_model(self, rest):
        parts = rest.split("/")
        if len(parts) != 2:
            self.reject(404, "Неизвестный маршрут")
            return
        uid, action = parts
        entry = self.catalog.models.get(uid)
        if entry is None or action not in ("load", "unload", "update"):
            self.reject(404, "Модель или операция не найдены")
            return
        if action == "update":
            if not entry["is_update_available"]:
                self.reject(422, "Новой версии модели нет")
                return
            data = aivmx(version="2.0.0", uid=uid, name=entry["manifest"]["name"])
            self.gate("update", uid, data)
            entry["manifest"]["version"] = "2.0.0"
            entry["latest_version"] = "2.0.0"
            entry["is_update_available"] = False
            directory = self.catalog.model_dir
            if directory is not None:
                entry["file_path"] = str(directory / f"{uid}.aivmx")
            self.catalog.files[uid] = data
        elif action == "load":
            entry["is_loaded"] = True
        else:
            entry["is_loaded"] = False
        self.answer(204)

    def do_POST(self):
        self.catalog.requests.append(("POST", self.path))
        if self.path == INSTALL_PATH:
            self.install()
            return
        if self.path.startswith(MODELS_PATH):
            self.mutate_model(self.path[len(MODELS_PATH) :])
            return
        self.reject(404, "Неизвестный маршрут")

    def do_DELETE(self):
        self.catalog.requests.append(("DELETE", self.path))
        if self.path.startswith(MODELS_PATH):
            rest = self.path[len(MODELS_PATH) :]
            parts = rest.split("/")
            if len(parts) == 2 and parts[1] == "uninstall" and parts[0] in self.catalog.models:
                uid = parts[0]
                del self.catalog.models[uid]
                self.catalog.files.pop(uid, None)
                directory = self.catalog.model_dir
                if directory is not None:
                    (directory / f"{uid}.aivmx").unlink(missing_ok=True)
                self.answer(204)
                return
        self.reject(404, "Модель или маршрут не найдены")

    def log_message(self, format, *args):
        pass


class Server(HTTPServer):
    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.models = {}
        self.files = {}
        self.requests = []
        gate = os.environ.get("AUDIO_SERVER_GATE")
        model_dir = os.environ.get("AUDIO_SERVER_MODEL_DIR")
        self.gate_dir = Path(gate) if gate else None
        self.model_dir = Path(model_dir) if model_dir else None


if __name__ == "__main__":
    with Server(int(sys.argv[sys.argv.index("--port") + 1])) as server:
        server.serve_forever()
