"""Минимальный HTTP-стенд для независимых вызовов CLI."""

import copy
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

UID = "ac09666c-6ae1-4c73-b0e6-404aa5915cdb"


def aivmx(content=b"payload", version="1.0.0", uid=UID):
    manifest = {"uuid": uid, "version": version}
    header = json.dumps({"__metadata__": {"aivm_manifest": json.dumps(manifest)}}).encode()
    return len(header).to_bytes(8, "little") + header + content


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


class Handler(BaseHTTPRequestHandler):
    @property
    def catalog(self):
        assert isinstance(self.server, Server)
        return self.server

    def answer(self, status, data=None):
        self.send_response(status)
        self.end_headers()
        if data is not None:
            self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        values = {
            "/version": "1.3.1",
            "/engine_manifest": {"uuid": "1b4a5014-d9fd-11ee-b97d-83c170a68ed3"},
            "/supported_devices": {"cpu": True, "dml": False, "cuda": False},
            "/aivm_models": self.catalog.models,
            "/aivm_models/" + UID: self.catalog.entry,
        }
        self.answer(200, values[self.path])

    def do_POST(self):
        if self.path == "/aivm_models/install":
            data = self.rfile.read(int(self.headers["Content-Length"]))
            if b'name="file"' not in data or b"payload" not in data:
                self.answer(422, {"detail": "Модель отклонена"})
                return
            self.catalog.models[UID] = self.catalog.entry
        elif self.path == f"/aivm_models/{UID}/update":
            self.catalog.entry["manifest"]["version"] = "2.0.0"
        else:
            self.catalog.entry["is_loaded"] = self.path == f"/aivm_models/{UID}/load"
        self.answer(204)

    def do_DELETE(self):
        assert self.path == f"/aivm_models/{UID}/uninstall"
        self.catalog.models.clear()
        self.answer(204)


class Server(HTTPServer):
    def __init__(self, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.models = {}
        self.entry = copy.deepcopy(ENTRY)


if __name__ == "__main__":
    with Server(int(sys.argv[sys.argv.index("--port") + 1])) as server:
        server.serve_forever()
