"""Проверки границ доверия, восстановления и владения процессом."""

import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from typing import ClassVar, cast
from unittest.mock import Mock

import psutil
import pytest

from anki_toolkit.audio import models, runtime, service, transport
from anki_toolkit.audio.service import execute
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.cli.main import main
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.errors import ConfigError

from .audio_server import UID, Server, aivmx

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
        ("endpoint", "http://example.org:10101"),
        ("endpoint", "HTTP://example.org:10101"),
    ],
)
def test_invalid_config(key, bad):
    with pytest.raises(ConfigError):
        Config.from_mapping({"audio": {key: bad}})


def test_remote_endpoint_requires_https():
    assert Config.from_mapping({"audio": {"endpoint": "https://example.org"}}).audio.endpoint
    assert Config.from_mapping({"audio": {"endpoint": "HTTPS://example.org"}}).audio.endpoint
    assert Config.from_mapping({"audio": {"endpoint": "http://localhost:10101"}}).audio.endpoint
    assert Config.from_mapping({"audio": {"endpoint": "http://[::1]:10101"}}).audio.endpoint


def test_empty_endpoint_override_returns_to_managed(tmp_path, capsys):
    path = tmp_path / "external.json"
    path.write_text('{"audio":{"endpoint":"http://127.0.0.1:9"}}')
    assert main(["audio", "status", "-c", str(path), "--json", "--endpoint", ""]) == 0
    assert json.loads(capsys.readouterr().out) == {"state": "missing"}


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
    file.write_bytes(aivmx(content=b"bad"))
    with pytest.raises(AudioError, match="422"):
        execute(external, "add", str(file))
    payload = aivmx()
    file.write_bytes(payload)
    events = []
    added = execute(external, "add", str(file), notify=events.append)
    assert events[-1].completed == len(payload)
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
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        cfg = replace(CONFIG, port=sock.getsockname()[1])
    p = psutil.Process()
    execute(cfg, "stop")
    record = service.Running(p.pid, p.create_time() - 1, "fake", p.exe(), 1024, "cpu", 0)
    runtime.save(service.state(), asdict(record))
    with pytest.raises(AudioError, match="устарела"):
        execute(cfg, "status")
    assert execute(cfg, "stop")["state"] == "stopped"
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
    runtime.root().mkdir(parents=True)
    stale = runtime.root() / "staging-old"
    stale.mkdir()
    (stale / "archive").write_text("stale")
    orphan = _managed_runtime("runtime-" + "9" * 32)
    installed = execute(CONFIG, "install")
    assert not stale.exists()
    assert not orphan.exists()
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
    upper = tmp_path / "upper"
    transport.download(
        "HTTPS://example.org/model", upper, Mock(), digest=hashlib.sha256(b"data").hexdigest()
    )
    assert upper.read_bytes() == b"data"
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
        else:
            assert url.lower() == "https://example.org/model.aivmx"
        path.write_bytes(aivmx())

    monkeypatch.setattr(models, "request", request)
    monkeypatch.setattr(models, "download", fetch)
    assert execute(external, "hub", models.HUB + UID)["license_type"] == "CC0"
    assert execute(external, "add", UID)["installed"] == [UID]
    assert execute(external, "add", "https://example.org/model.aivmx")["installed"] == [UID]
    assert execute(external, "add", "HTTPS://example.org/model.aivmx")["installed"] == [UID]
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
    status = {"code": 0}
    calls = []

    def tool(args, **kwargs):
        calls.append(args)
        if args[1] == "l":
            return SimpleNamespace(returncode=status["code"], stdout=listing)
        assert args[1] == "x"
        destination = tmp_path / "extracted"
        assert f"-o{destination}" in args
        folder = destination / runtime.target()
        folder.mkdir(parents=True)
        (folder / "run").write_text("engine")
        return SimpleNamespace(returncode=status["code"], stdout=b"")

    monkeypatch.setattr(runtime.subprocess, "run", tool)
    assert runtime.unpack("7zz", archive) == tmp_path / "extracted" / runtime.target()
    assert [c[1] for c in calls] == ["l", "x"]
    assert (tmp_path / "extracted" / runtime.target() / "run").is_file()
    status["code"] = 2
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
    cfg = replace(CONFIG, port=port, executable=sys.executable)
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


def test_redirect_respects_deadline(monkeypatch):
    handler = transport._Redirect(True, deadline=10.0)
    request = transport.Request("https://example.org/old")
    request.timeout = 10.0
    monkeypatch.setattr(transport.time, "monotonic", lambda: 4.0)
    redirected = handler.redirect_request(
        request, Mock(), 302, "", Mock(), "https://example.org/new"
    )
    assert request.timeout == pytest.approx(6.0)
    assert redirected is not None
    assert redirected.full_url == "https://example.org/new"
    request.timeout = 4.0
    monkeypatch.setattr(transport.time, "monotonic", lambda: 1.0)
    handler.redirect_request(request, Mock(), 302, "", Mock(), "https://example.org/next")
    assert request.timeout == pytest.approx(4.0)
    monkeypatch.setattr(transport.time, "monotonic", lambda: 11.0)
    with pytest.raises(AudioError) as error:
        handler.redirect_request(request, Mock(), 302, "", Mock(), "https://example.org/new")
    assert error.value.kind == "unavailable"


def test_request_enforces_overall_deadline(monkeypatch):
    class Slow(io.BytesIO):
        status = 200

        def read(self, size: int | None = -1) -> bytes:
            raise AssertionError("read() ждёт заполнения всего тела")

        def read1(self, size: int | None = -1) -> bytes:
            return super().read1(min(size or 1, 1))

    monkeypatch.setattr(transport, "_open", lambda *args: Slow(b"0123456789"))
    monkeypatch.setattr(transport.time, "monotonic", Mock(side_effect=[0.0, 0.0, 20.0]))
    with pytest.raises(AudioError) as error:
        transport.request("http://127.0.0.1/version", timeout=10)
    assert error.value.kind == "unavailable"

    monkeypatch.setattr(transport, "LIMIT", 3)
    monkeypatch.setattr(transport.time, "monotonic", Mock(return_value=0.0))
    monkeypatch.setattr(transport, "_open", lambda *args: Response(b"longer"))
    with pytest.raises(AudioError, match="JSON"):
        transport.request("http://127.0.0.1/version", timeout=10)


def test_upload_rejects_shrunk_file(monkeypatch, tmp_path):
    source = tmp_path / "model.aivmx"
    source.write_bytes(b"12345")

    class Shrunk:
        suffix = ".aivmx"

        def is_file(self):
            return True

        def stat(self):
            return SimpleNamespace(st_size=9)

        def open(self, mode):
            return source.open(mode)

    def request(url, method="GET", **kwargs):
        for _ in kwargs["body"]:
            pass

    monkeypatch.setattr(transport, "request", request)
    upload_source = cast(Path, Shrunk())
    notify = Mock()
    with pytest.raises(AudioError, match="изменился"):
        transport.upload("http://127.0.0.1", upload_source, notify)


def test_download_reads_available_chunks_until_deadline(monkeypatch, tmp_path):
    class Slow(io.BytesIO):
        status = 200
        headers: ClassVar = {"Content-Length": "10"}

        def read(self, size: int | None = -1) -> bytes:
            raise AssertionError("read() ждёт заполнения всего блока")

        def read1(self, size: int | None = -1) -> bytes:
            return super().read1(min(size or 1, 1))

    monkeypatch.setattr(transport, "_open", lambda *args: Slow(b"0123456789"))
    monkeypatch.setattr(transport.time, "monotonic", Mock(side_effect=[0, 0, 1801]))
    with pytest.raises(AudioError, match="ограничение"):
        transport.download("https://example.org/model", tmp_path / "slow", Mock())


def test_download_timeout_reports_limit(monkeypatch, tmp_path):
    class Stalled(io.BytesIO):
        status = 200
        headers: ClassVar = {"Content-Length": "10"}

        def read1(self, size: int | None = -1) -> bytes:
            raise TimeoutError

    monkeypatch.setattr(transport, "_open", lambda *args: Stalled(b"0123456789"))
    with pytest.raises(AudioError, match="ограничение"):
        transport.download("https://example.org/model", tmp_path / "stalled", Mock())


def test_needs_restart_uses_normalized_selection(monkeypatch, tmp_path):
    exe = tmp_path / "run.exe"
    exe.write_bytes(b"")
    running = service.Running(
        1, 2.0, "token", str(exe.resolve()), CONFIG.port, CONFIG.device, CONFIG.threads
    )
    explicit = str(exe).replace("\\", "/") if os.name == "nt" else f"{exe.parent}/./{exe.name}"
    monkeypatch.setattr(runtime, "discover", lambda value: Path(value) if value else None)
    assert running.needs_restart(replace(CONFIG, executable=explicit)) is False

    other = tmp_path / "other" / runtime.RUN
    monkeypatch.setattr(runtime, "discover", lambda value: exe)
    assert running.needs_restart(CONFIG) is False
    monkeypatch.setattr(runtime, "discover", lambda value: other)
    assert running.needs_restart(CONFIG) is True
    monkeypatch.setattr(runtime, "discover", lambda value: None)
    assert running.needs_restart(CONFIG) is True


def test_discover_skips_incompatible_standard_location(monkeypatch):
    root = runtime.root()
    root.mkdir(parents=True)
    bad = root / "incompatible"
    good = root / "compatible"
    for folder, uuid in ((bad, "bad"), (good, runtime.ENGINE_ID)):
        folder.mkdir()
        runtime.save(folder / "engine_manifest.json", {"uuid": uuid, "version": "1.3.1"})
        (folder / runtime.RUN).write_bytes(b"engine")
    monkeypatch.setattr(runtime, "locations", lambda: [bad / runtime.RUN, good / runtime.RUN])
    assert runtime.discover(None) == good / runtime.RUN


def test_linux_process_identity_ignores_epoch_create_time(monkeypatch):
    process = Mock()
    process.pid = 42
    process.create_time.return_value = 100.0
    process.exe.return_value = str(Path(sys.executable).resolve())
    process.environ.return_value = {"ANKI_TOOLKIT_ENGINE": "token"}
    monkeypatch.setattr(service.psutil, "LINUX", True)
    monkeypatch.setattr(service.psutil, "Process", Mock(return_value=process))
    run = service.Running(
        42,
        5.0,
        "token",
        str(Path(sys.executable).resolve()),
        CONFIG.port,
        CONFIG.device,
        CONFIG.threads,
    )
    assert run.process() is process
    assert replace(run, created=5.0).process() is process
    process.environ.return_value = {}
    assert run.process() is None


def test_pending_launch_is_recovered_by_token(monkeypatch):
    class Denied:
        def environ(self):
            raise psutil.AccessDenied()

    process = Mock()
    process.pid = 777
    process.create_time.side_effect = lambda monotonic=False: 5.0
    process.environ.return_value = {"ANKI_TOOLKIT_ENGINE": "token"}
    monkeypatch.setattr(service.psutil, "process_iter", lambda: iter([Denied(), process]))
    runtime.root().mkdir(parents=True)
    pending = service.Running(
        0, 0.0, "token", str(Path(sys.executable).resolve()), CONFIG.port, CONFIG.device, 0
    )
    runtime.save(service.state(), asdict(pending))
    recovered = service.read()
    assert recovered == replace(pending, pid=777, created=5.0)
    assert json.loads(service.state().read_text("utf8"))["pid"] == 777

    runtime.save(service.state(), asdict(pending))
    monkeypatch.setattr(service.psutil, "process_iter", lambda: iter([]))
    assert service.read() is None
    assert not service.state().exists()

    runtime.save(service.state(), asdict(pending))
    assert service.read(persist=False) == pending
    assert execute(CONFIG, "status") == {"state": "starting"}
    assert service.state().exists()


def _managed_runtime(name: str) -> Path:
    folder = runtime.root() / name
    folder.mkdir(parents=True)
    runtime.save(folder / "engine_manifest.json", {"uuid": runtime.ENGINE_ID, "version": "1.3.1"})
    (folder / runtime.RUN).write_bytes(b"engine")
    folder.with_suffix(runtime.CHECKSUM_SUFFIX).write_text("signature", "ascii")
    return folder


def test_finish_update_keeps_pointer_when_removal_fails(monkeypatch):
    old = _managed_runtime("runtime-" + "a" * 32)
    new = _managed_runtime("runtime-" + "b" * 32)
    runtime.save(runtime.root() / "current", new.name)
    runtime.save(runtime.root() / "previous", old.name)
    real_remove = runtime.remove
    failed = []

    def remove(folder):
        if not failed:
            failed.append(folder)
            raise OSError("занято")
        real_remove(folder)

    monkeypatch.setattr(runtime, "remove", remove)
    with pytest.raises(OSError):
        runtime.finish_update(rollback=False)
    assert runtime.active("previous") == old
    runtime.finish_update(rollback=False)
    assert runtime.active() == new
    assert not (runtime.root() / "previous").exists()
    assert not old.exists()


def test_remove_recovers_interrupted_deletion():
    folder = _managed_runtime("runtime-" + "c" * 32)
    runtime.save(runtime.root() / "current", folder.name)
    shutil.rmtree(folder)
    assert execute(CONFIG, "remove") == {"removed": True}
    assert not folder.with_suffix(runtime.CHECKSUM_SUFFIX).exists()
    assert not (runtime.root() / "current").exists()

    folder = _managed_runtime("runtime-" + "d" * 32)
    runtime.save(runtime.root() / "current", folder.name)
    shutil.rmtree(folder)
    folder.with_suffix(runtime.CHECKSUM_SUFFIX).unlink()
    with pytest.raises(AudioError, match="указатель"):
        runtime.active()
    assert execute(CONFIG, "remove") == {"removed": True}
    assert not (runtime.root() / "current").exists()


def test_remove_refuses_unowned_directories():
    runtime.root().mkdir(parents=True)
    folder = runtime.root() / ("runtime-" + "e" * 32)
    folder.mkdir()
    (folder / "keep.txt").write_text("keep")
    runtime.save(runtime.root() / "current", folder.name)
    with pytest.raises(AudioError, match="указатель"):
        execute(CONFIG, "remove")
    assert (folder / "keep.txt").read_text() == "keep"
    assert (runtime.root() / "current").exists()

    current = _managed_runtime("runtime-" + "f" * 32)
    runtime.save(runtime.root() / "current", current.name)
    shutil.rmtree(current)
    current.with_suffix(runtime.CHECKSUM_SUFFIX).unlink()
    runtime.save(runtime.root() / "previous", folder.name)
    with pytest.raises(AudioError, match="указатель"):
        execute(CONFIG, "remove")
    assert (folder / "keep.txt").read_text() == "keep"
    assert (runtime.root() / "previous").exists()


def test_managed_inspection_resolves_explicit_path(monkeypatch):
    folder = _managed_runtime("runtime-" + "1" * 32)
    runtime.save(runtime.root() / "current", folder.name)
    explicit = runtime.root() / folder.name / ".." / folder.name / runtime.RUN
    folder.with_suffix(runtime.CHECKSUM_SUFFIX).write_text("wrong", "ascii")
    with pytest.raises(AudioError, match="изменены"):
        runtime.inspect(explicit, probe=True)
    folder.with_suffix(runtime.CHECKSUM_SUFFIX).unlink()
    with pytest.raises(AudioError, match="указатель"):
        runtime.inspect(folder / runtime.RUN, probe=True)


def test_fingerprint_tracks_internal_directory_link():
    folder = runtime.root() / ("runtime-" + "2" * 32)
    for name in ("one", "two"):
        (folder / name).mkdir(parents=True)
        (folder / name / "file").write_text(name)
    try:
        (folder / "link").symlink_to("one", target_is_directory=True)
    except OSError:
        pytest.skip("Создание символических ссылок недоступно")
    first = runtime.fingerprint(folder)
    (folder / "link").unlink()
    (folder / "link").symlink_to("two", target_is_directory=True)
    assert runtime.fingerprint(folder) != first


def test_install_requires_confirmed_model(external, monkeypatch, tmp_path):
    first = tmp_path / "voice.aivmx"
    first.write_bytes(aivmx())
    assert execute(external, "add", str(first))["installed"] == [UID]
    second = tmp_path / "other.aivmx"
    other = "11111111-1111-4111-8111-111111111111"
    second.write_bytes(aivmx(content=b"payload", uid=other))
    monkeypatch.setattr(models, "upload", lambda *args: None)
    with pytest.raises(AudioError, match="не подтвердил"):
        execute(external, "add", str(second))
    bad = tmp_path / "bad.aivmx"
    bad.write_bytes(b"not an aivmx")
    with pytest.raises(AudioError, match="манифест"):
        execute(external, "add", str(bad))


@pytest.mark.skipif(os.name == "nt", reason="Символ ? недопустим в имени файла Windows")
def test_local_source_keeps_question_mark(external, tmp_path):
    question = tmp_path / "voice?.aivmx"
    question.write_bytes(aivmx())
    assert execute(external, "add", str(question))["source"] == str(question)


def test_external_operations_do_not_take_control_lock(external):
    runtime.root().mkdir(parents=True)
    with closing(sqlite3.connect(runtime.root() / "control.sqlite", timeout=0)) as db:
        db.execute("BEGIN EXCLUSIVE")
        assert execute(external, "list") == {"models": []}
        with pytest.raises(AudioError) as error:
            execute(CONFIG, "list")
        assert error.value.kind != "busy"


@pytest.mark.parametrize("version", ["1.3.1", "1.3.2"])
def test_start_finalizes_pending_update(monkeypatch, version):
    old = _managed_runtime("runtime-" + "e" * 32)
    new = _managed_runtime("runtime-" + "f" * 32)
    runtime.save(runtime.root() / "current", new.name)
    runtime.save(runtime.root() / "previous", old.name)
    (runtime.root() / "engine.log").write_bytes(b"")
    exe = (new / runtime.RUN).resolve()
    process = Mock()
    process.create_time.side_effect = lambda monotonic=False: 5.0
    process.exe.return_value = str(exe)
    process.environ.return_value = {"ANKI_TOOLKIT_ENGINE": "token"}
    process.net_connections.return_value = [
        SimpleNamespace(status=psutil.CONN_LISTEN, laddr=("127.0.0.1", CONFIG.port))
    ]
    run = service.Running(55, 5.0, "token", str(exe), CONFIG.port, CONFIG.device, CONFIG.threads)
    runtime.save(service.state(), asdict(run))
    monkeypatch.setattr(service.psutil, "Process", Mock(return_value=process))
    monkeypatch.setattr(
        service,
        "request",
        Mock(
            side_effect=[
                version,
                {"uuid": runtime.ENGINE_ID},
                {"cpu": True, "cuda": False, "dml": False},
            ]
        ),
    )
    if version == "1.3.1":
        result = execute(CONFIG, "start")
        assert result["state"] == "ready"
        assert not (runtime.root() / "previous").exists()
        assert runtime.active() == new
        assert not old.exists()
    else:
        with pytest.raises(AudioError, match="отличается от манифеста"):
            execute(CONFIG, "start")
        assert runtime.active() == old
        assert not new.exists()
        assert not service.state().exists()
        process.terminate.assert_called_once()
