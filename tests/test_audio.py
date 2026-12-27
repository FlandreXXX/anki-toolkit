"""Проверки границ доверия, восстановления и владения процессом."""

import hashlib
import io
import json
import socket
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import Mock

import psutil
import pytest

from anki_toolkit.audio import models, runtime, service, transport
from anki_toolkit.audio.service import execute
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.cli.main import main
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.errors import ConfigError

from .audio_server import UID, Server

CONFIG = default_config().audio


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    for name in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setattr(runtime, "locations", list)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")


@pytest.fixture
def external():
    with Server(0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield replace(CONFIG, endpoint=f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("port", False),
        ("port", 65536),
        ("device", "auto"),
        ("timeout", 0),
        ("threads", -1),
        ("executable", "../run"),
        ("endpoint", "file:///tmp"),
        ("endpoint", "http://user@host"),
        ("endpoint", "http://localhost:65536"),
    ],
)
def test_invalid_config(key, bad):
    with pytest.raises(ConfigError):
        Config.from_mapping({"audio": {key: bad}})


def test_defaults_and_cli(tmp_path, capsys):
    path = tmp_path / "old.json"
    path.write_text('{"display":{"padding":7}}')
    assert main(["config", "set", "audio.threads", "2", "-c", str(path)]) == 0
    data = json.loads(capsys.readouterr().out)["config"]
    assert data["audio"] == asdict(CONFIG) | {"threads": 2}
    assert data["display"]["padding"] == 7
    assert not runtime.root().exists()
    assert main(["audio", "status", "-c", str(path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {"state": "missing"}
    assert main(["audio", "start", "--json"]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "missing"
    assert not service.state().exists()


def test_external(external, tmp_path):
    assert service.status(external)["state"] == "external"
    for action in ("stop", "restart", "start", "remove"):
        with pytest.raises(AudioError, match="Внешним"):
            execute(external, action)
    assert not service.state().exists()
    assert execute(external, "list") == {"models": []}
    file = tmp_path / "voice.aivmx"
    file.write_bytes(b"bad")
    with pytest.raises(AudioError, match="422"):
        execute(external, "add", str(file))
    file.write_bytes(b"payload")
    events = []
    added = execute(external, "add", str(file), notify=events.append)
    assert events[-1].completed == 7
    assert added["changed"][0]["uuid"] == UID
    assert execute(external, "list")["models"][0]["loaded"] is False
    assert execute(external, "info", UID)["speakers"][0]["styles"][0]["id"] == 13
    assert execute(external, "load", UID)["loaded"]
    assert not execute(external, "unload", UID)["loaded"]
    assert execute(external, "check", UID)["update_available"]
    assert execute(external, "update", UID)["version"] == "2.0.0"
    assert execute(external, "delete", UID) == {"removed": UID}
    assert execute(external, "list") == {"models": []}


def test_stale_pid_and_busy_port():
    p = psutil.Process()
    execute(CONFIG, "stop")
    record = service.Running(p.pid, p.create_time() - 1, "fake", p.exe(), 1024, "cpu", 0)
    runtime.save(service.state(), asdict(record))
    with pytest.raises(AudioError, match="устарела"):
        execute(CONFIG, "status")
    assert execute(CONFIG, "stop")["state"] == "stopped"
    assert p.is_running()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        busy = replace(CONFIG, port=sock.getsockname()[1])
        with pytest.raises(AudioError, match=r"audio\.port"):
            execute(busy, "status")


def test_lifecycle_across_invocations(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    script = Path(__file__).with_name("audio_server.py")
    bootstrap = """
import sys,subprocess
from anki_toolkit.audio import runtime
from anki_toolkit.cli.main import main
exe=sys._base_executable
runtime.inspect=lambda *a,**kw:{"executable":exe,"version":"1.3.1"}
launch=subprocess.Popen
subprocess.Popen=lambda args,**kw:launch([exe,sys.argv[1],*args[1:]],**kw)
sys.exit(main(sys.argv[2:]))
"""

    def call(action, *extra, code=0):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                bootstrap,
                str(script),
                "audio",
                action,
                "--port",
                port,
                "--json",
                *extra,
            ],
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == code, (result.stdout, result.stderr)
        return json.loads(result.stdout)

    try:
        first = call("start")
        assert call("start")["pid"] == first["pid"] == call("status")["pid"]
        changed = call("status", "--threads", "3")
        assert changed["threads"] == 0
        assert changed["restart_required"]
        second = call("restart", "--threads", "3")
        assert second["threads"] == 3
        assert second["pid"] != first["pid"]
        assert call("stop")["state"] == "stopped"
        assert call("start", "--device", "gpu", code=4)["error"]["kind"] == "gpu_unavailable"
    finally:
        execute(CONFIG, "stop")


@pytest.mark.parametrize("name", ["../run", "/run", "X:/run", "aux", "folder/file:stream"])
def test_archive_paths(name):
    listing = f"Path = {runtime.target()}/{name}\nSize = 1"
    with pytest.raises(AudioError):
        runtime.layout(listing)


def test_install_and_recovery(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda _: "7zz")
    monkeypatch.setattr(runtime, "release", lambda directory, _: directory / "engine-1.3.1.7z.001")

    def extract(tool, archive):
        folder = archive.parent / "extracted" / runtime.target()
        folder.mkdir(parents=True)
        runtime.save(
            folder / "engine_manifest.json", {"uuid": runtime.ENGINE_ID, "version": "1.3.1"}
        )
        (folder / runtime.RUN).write_bytes(b"engine")
        return folder

    monkeypatch.setattr(runtime, "unpack", extract)
    monkeypatch.setattr(
        runtime.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=b"--cpu_num_threads"),
    )
    installed = execute(CONFIG, "install")
    path = Path(installed["executable"])
    assert execute(CONFIG, "verify") == installed
    candidate = execute(CONFIG, "update-engine")
    assert path.is_file()
    assert candidate != installed
    monkeypatch.setattr(service, "launch", Mock(side_effect=AudioError("crashed", "Сбой запуска")))
    with pytest.raises(AudioError, match="Сбой запуска"):
        execute(CONFIG, "start")
    assert not Path(candidate["executable"]).exists()
    assert execute(CONFIG, "verify") == installed
    monkeypatch.setattr(runtime, "unpack", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        execute(CONFIG, "update-engine")
    assert execute(CONFIG, "discover") == installed
    path.write_bytes(b"corrupt")
    with pytest.raises(AudioError, match="изменены"):
        execute(CONFIG, "verify")
    assert execute(CONFIG, "remove") == {"removed": True}
    assert not path.exists()
    with pytest.raises(AudioError):
        execute(CONFIG, "remove")


class Response(io.BytesIO):
    status = 200
    headers: ClassVar = {"Content-Length": "4"}


def test_download(monkeypatch, tmp_path):
    monkeypatch.setattr(transport, "_open", lambda *args: Response(b"data"))
    url = "https://example.org/model"
    target = tmp_path / "file"
    transport.download(url, target, Mock(), digest=hashlib.sha256(b"data").hexdigest())
    assert target.read_bytes() == b"data"
    with pytest.raises(AudioError, match="SHA-256"):
        transport.download(url, tmp_path / "bad", Mock(), digest="0" * 64)
    with pytest.raises(AudioError, match="полностью"):
        transport.download(url, tmp_path / "short", Mock(), size=5)
    with pytest.raises(AudioError, match="размер"):
        transport.download(url, tmp_path / "large", Mock(), limit=3)
    with pytest.raises(AudioError, match="HTTPS"):
        transport.download("file:///data", tmp_path / "local", Mock())


def test_network_install(external, monkeypatch):
    metadata = {
        "aivm_model_uuid": UID,
        "name": "Тест",
        "version": "1.0.0",
        "license_type": "CC0",
        "license_text": None,
        "file_size": 7,
        "model_type": "AIVMX",
        "model_format": "ONNX",
        "model_architecture": "Style-Bert-VITS2",
        "checksum": hashlib.sha256(b"payload").hexdigest(),
    }
    original = models.request

    def request(url, *args, **kwargs):
        if url == models.API + UID:
            assert kwargs["public"]
            return {"model_files": [metadata]}
        return original(url, *args, **kwargs)

    def fetch(url, path, notify, **kwargs):
        if url.startswith(models.API):
            assert url.endswith(f"{UID}/download?model_type=AIVMX")
            assert kwargs == {"digest": metadata["checksum"], "size": 7}
        path.write_bytes(b"payload")

    monkeypatch.setattr(models, "request", request)
    monkeypatch.setattr(models, "download", fetch)
    assert execute(external, "hub", models.HUB + UID)["license_type"] == "CC0"
    assert execute(external, "add", UID)["installed"] == [UID]
    assert execute(external, "add", "https://example.org/model.aivmx")["installed"] == [UID]
    metadata["model_format"] = "unknown"
    with pytest.raises(AudioError, match="совместимого"):
        execute(external, "hub", UID)


def test_release_manifest_and_parts(tmp_path, monkeypatch):
    prefix = f"AivisSpeech-Engine-{runtime.target()}-1.3.1.7z."
    names = [prefix + "001", prefix + "002"]
    assets = [
        {
            "name": name,
            "size": 4,
            "digest": "sha256:" + "a" * 64,
            "browser_download_url": f"https://github.com/{runtime.REPO}/releases/download/1.3.1/{name}",
        }
        for name in [prefix + "txt", *names]
    ]
    data = {"tag_name": "1.3.1", "assets": assets, "draft": False, "prerelease": False}
    monkeypatch.setattr(runtime, "request", Mock(return_value=data))

    def fetch(url, path, notify, *, digest, size, limit):
        assert digest == "a" * 64
        assert size == 4
        assert limit > 0
        path.write_text("\n".join(names) if path.suffix == ".txt" else "data")

    monkeypatch.setattr(runtime, "download", fetch)
    assert runtime.release(tmp_path, Mock()) == tmp_path / names[0]
    assert (tmp_path / names[1]).is_file()
    assets[1]["browser_download_url"] = "https://example.org/engine"
    with pytest.raises(AudioError, match="источник"):
        runtime.release(tmp_path, Mock())
    names.reverse()
    with pytest.raises(AudioError, match="перечень"):
        runtime.release(tmp_path, Mock())
    data["prerelease"] = True
    with pytest.raises(AudioError, match="стабильной"):
        runtime.release(tmp_path, Mock())


def test_unpack(tmp_path, monkeypatch):
    archive = tmp_path / "engine.7z.001"
    listing = f"Path = {runtime.target()}/run\nSize = 42\n".encode()
    tool = Mock(return_value=SimpleNamespace(returncode=0, stdout=listing))
    monkeypatch.setattr(runtime.subprocess, "run", tool)
    assert runtime.unpack("7zz", archive) == tmp_path / "extracted" / runtime.target()
    assert [c.args[0][1] for c in tool.call_args_list] == ["l", "x"]
    tool.return_value.returncode = 2
    with pytest.raises(AudioError, match="7-Zip"):
        runtime.unpack("7zz", archive)
    oversized = f"Path = {runtime.target()}/run\nSize = {5 * 1024**3}"
    with pytest.raises(AudioError, match="размер"):
        runtime.layout(oversized)


def test_owned_server(monkeypatch, external):
    port = int(external.endpoint.rsplit(":", 1)[1])
    process = Mock()
    process.pid = 1337
    process.create_time.return_value = 1.5
    process.exe.return_value = str(Path(sys.executable).resolve())
    process.net_connections.return_value = [
        SimpleNamespace(status="LISTEN", laddr=("127.0.0.1", port))
    ]

    def launch(args, **kw):
        process.environ.return_value = kw["env"]
        assert "--no-use_gpu" in args
        return process

    monkeypatch.setattr(service, "check_port", Mock())
    monkeypatch.setattr(service.psutil, "Process", Mock(return_value=process))
    monkeypatch.setattr(
        runtime, "inspect", Mock(return_value={"executable": sys.executable, "version": "1.3.1"})
    )
    monkeypatch.setattr(service.subprocess, "Popen", launch)
    cfg = replace(CONFIG, port=port)
    assert execute(cfg, "start")["state"] == "ready"
    assert execute(cfg, "status")["pid"] == 1337
    assert execute(cfg, "start")["restart_required"] is False
    assert execute(cfg, "restart")["port"] == port
    assert execute(cfg, "stop")["state"] == "stopped"
    assert process.terminate.call_count == 2
    process.net_connections.return_value = []
    process.poll.return_value = None
    with pytest.raises(AudioError, match="Истекло"):
        execute(replace(cfg, timeout=1), "start")
    process.kill.assert_called_once()
    assert not service.state().exists()


def test_bad_engine(monkeypatch):
    monkeypatch.setattr(service, "request", Mock(return_value="VOICEVOX"))
    with pytest.raises(AudioError, match="AivisSpeech"):
        execute(replace(CONFIG, endpoint="http://localhost"), "status")
    monkeypatch.setattr(service, "request", Mock(side_effect=["1.3.1", {"uuid": UID}, {}]))
    with pytest.raises(AudioError, match="API"):
        execute(replace(CONFIG, endpoint="http://localhost"), "status")
    with pytest.raises(AudioError, match="Сначала"):
        execute(CONFIG, "list")


def test_link_parent_and_invalid_marker():
    link = runtime.target() + "/link"
    with pytest.raises(AudioError, match="ссылку"):
        runtime.layout(
            f"Path = {link}/run\nSize = 1\n\nPath = {link}\nSize = 3\nAttributes = A lrwxrwxrwx"
        )
    runtime.root().mkdir(parents=True)
    runtime.save(runtime.root() / "current", "../other")
    with pytest.raises(AudioError, match="указатель"):
        execute(CONFIG, "remove")
    assert service.local(CONFIG)["state"] == "invalid"


def test_disallowed_redirect_and_invalid_json(monkeypatch):
    handler = transport._Redirect(False)
    with pytest.raises(AudioError, match="Перенаправление"):
        handler.redirect_request(Mock(), Mock(), 302, "", Mock(), "https://example.org")
    response = Response(b"other")
    monkeypatch.setattr(transport, "_open", Mock(return_value=response))
    with pytest.raises(AudioError, match="JSON"):
        transport.request("http://127.0.0.1/version")
