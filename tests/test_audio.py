"""Проверки границ доверия, восстановления, сети, владения процессом и моделями."""

import hashlib
import io
import json
import os
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from http.server import HTTPServer
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from typing import ClassVar, cast
from unittest.mock import Mock
from uuid import uuid4

import psutil
import pytest

from anki_toolkit.audio import models, runtime, service, transport
from anki_toolkit.audio.service import execute
from anki_toolkit.audio.transport import AudioError
from anki_toolkit.cli.main import main
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.errors import ConfigError

from .audio_http import CERTS
from .audio_http import Handler as LabHandler
from .audio_http import Server as LabServer
from .audio_server import UID, Server, aivmx, make_entry, parse_aivmx
from .audio_server import Handler as StandHandler

CONFIG = default_config().audio
SCRIPT = Path(__file__).with_name("audio_server.py")
EXTERNAL_SERVERS: dict[int, Server] = {}
BOOTSTRAP = """
import os, subprocess, sys, time
from pathlib import Path
from anki_toolkit.audio import models, runtime, service, transport
from anki_toolkit.cli.main import main
runtime.locations = lambda: []
service.LOCK_TIMEOUT = 0.35
model_timeout = os.environ.get("AUDIO_CLI_MODEL_TIMEOUT")
if model_timeout:
    models.MODEL_ACTION_TIMEOUT = float(model_timeout)
    transport.UPLOAD_BUDGET = float(model_timeout)
exe = sys._base_executable
runtime.inspect = lambda *a, **kw: {"executable": exe, "version": "1.3.1"}
launch = subprocess.Popen
pause_before = os.environ.get("AUDIO_CLI_PAUSE_BEFORE_POPEN")
pause_after = os.environ.get("AUDIO_CLI_PAUSE_AFTER_POPEN")
def run_popen(args, **kw):
    if pause_before:
        directory = Path(pause_before)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "popen.waiting").write_text("1")
        deadline = time.monotonic() + 30
        while not (directory / "popen.release").exists():
            if time.monotonic() > deadline:
                break
            time.sleep(0.01)
    proc = launch([exe, sys.argv[1], *args[1:]], **kw)
    if pause_after:
        directory = Path(pause_after)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "popen.done").write_text(str(proc.pid))
        time.sleep(60)
    return proc
subprocess.Popen = run_popen
pause_model = os.environ.get("AUDIO_CLI_PAUSE_BEFORE_MODEL_REQUEST")
if pause_model:
    pause_dir = Path(pause_model)
    def wait_model_request():
        pause_dir.mkdir(parents=True, exist_ok=True)
        (pause_dir / "model.waiting").write_text("1")
        deadline = time.monotonic() + 30
        while not (pause_dir / "model.release").exists():
            if time.monotonic() > deadline:
                break
            time.sleep(0.01)
    original_request = models.request
    def gated_request(url, method="GET", **kw):
        if method in ("POST", "DELETE"):
            wait_model_request()
        return original_request(url, method, **kw)
    models.request = gated_request
    original_upload = models.upload
    def gated_upload(*args, **kw):
        wait_model_request()
        return original_upload(*args, **kw)
    models.upload = gated_upload
sys.exit(main(sys.argv[2:]))
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def mapped_loopback_available() -> bool:
    if not socket.has_ipv6:
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ipv4:
        ipv4.bind(("127.0.0.1", 0))
        ipv4.listen()
        port = int(ipv4.getsockname()[1])
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as mapped:
                mapped.settimeout(1.0)
                mapped.connect(("::ffff:127.0.0.1", port))
        except OSError:
            return False
    return True


def wait_until(predicate, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("Условие не выполнено за отведённое время")


def kill_pid(pid: int) -> None:
    try:
        process = psutil.Process(pid)
        process.terminate()
        try:
            process.wait(3)
        except psutil.TimeoutExpired:
            process.kill()
            process.wait(3)
    except psutil.Error:
        pass


def kill_tree(pid: int) -> None:
    try:
        process = psutil.Process(pid)
        processes = [*process.children(recursive=True), process]
        for item in processes:
            try:
                item.kill()
            except psutil.Error:
                continue
        psutil.wait_procs(processes, timeout=5)
    except psutil.Error:
        pass


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    for name in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setattr(runtime, "locations", list)
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")


@pytest.fixture
def config():
    return replace(CONFIG, port=free_port())


@pytest.fixture
def external():
    with Server(0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        EXTERNAL_SERVERS[server.server_port] = server
        try:
            yield replace(CONFIG, endpoint=f"http://127.0.0.1:{server.server_port}")
        finally:
            EXTERNAL_SERVERS.pop(server.server_port, None)
            server.shutdown()
            thread.join()


def external_server(config) -> Server:
    return EXTERNAL_SERVERS[int(config.endpoint.rsplit(":", 1)[1])]


@pytest.fixture
def lab():
    with LabServer() as server:
        yield server


@pytest.fixture
def trusted_tls(monkeypatch):
    original = ssl.create_default_context
    monkeypatch.setattr(
        ssl, "create_default_context", lambda: original(cafile=str(CERTS / "ca.pem"))
    )
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
    ):
        monkeypatch.delenv(name, raising=False)


def _call(
    port: int,
    action: str,
    *extra: str,
    code: int = 0,
    env: dict[str, str] | None = None,
    timeout: float = 30,
) -> dict:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            BOOTSTRAP,
            str(SCRIPT),
            "audio",
            action,
            "--port",
            str(port),
            "--json",
            *extra,
        ],
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, **(env or {})},
    )
    assert result.returncode == code, (result.returncode, result.stdout, result.stderr)
    return json.loads(result.stdout)


def _spawn_cli(
    port: int,
    action: str,
    *extra: str,
    env: dict[str, str] | None = None,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            BOOTSTRAP,
            str(SCRIPT),
            "audio",
            action,
            "--port",
            str(port),
            "--json",
            *extra,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, **(env or {})},
    )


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
    assert Config.from_mapping(
        {"audio": {"endpoint": "http://[::ffff:127.0.0.1]:10101"}}
    ).audio.endpoint
    with pytest.raises(ConfigError):
        Config.from_mapping({"audio": {"endpoint": "http://[::ffff:8.8.8.8]:10101"}})


def test_empty_endpoint_override_returns_to_managed(tmp_path, capsys):
    port = free_port()
    path = tmp_path / "external.json"
    path.write_text(json.dumps({"audio": {"endpoint": "http://127.0.0.1:9", "port": port}}))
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
    port = str(free_port())
    assert main(["audio", "status", "-c", str(path), "--json", "--port", port]) == 0
    assert json.loads(capsys.readouterr().out) == {"state": "missing"}
    assert main(["audio", "start", "--json", "--port", port]) == 4
    assert json.loads(capsys.readouterr().out)["error"]["kind"] == "missing"
    assert not service.state().exists()


def test_external(external, tmp_path):
    assert service.status(external)["state"] == "external"
    with pytest.raises(AudioError, match="Внешним"):
        execute(external, "start")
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


def test_external_mutations_ignore_corrupt_local_journal(external, tmp_path):
    runtime.root().mkdir(parents=True, exist_ok=True)
    corrupted = "{not valid json"
    _journal_file().write_text(corrupted, encoding="utf8")
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    assert execute(external, "add", str(source))["installed"] == [UID]
    assert execute(external, "update", UID)["version"] == "2.0.0"
    assert execute(external, "delete", UID) == {"removed": UID}
    assert _journal_file().read_text("utf8") == corrupted


def test_stale_pid_and_busy_port(config):
    execute(config, "stop")
    p = psutil.Process()
    record = service.Running(p.pid, p.create_time() - 1, "fake", p.exe(), 1024, "cpu", 0)
    runtime.save(service.state(), asdict(record))
    with pytest.raises(AudioError, match="устарела"):
        execute(config, "status")
    assert execute(config, "stop")["state"] == "stopped"
    assert p.is_running()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        busy = replace(CONFIG, port=sock.getsockname()[1])
        with pytest.raises(AudioError, match="Измените порт"):
            execute(busy, "status")


def test_lifecycle_across_invocations(tmp_path):
    port = free_port()
    try:
        first = _call(port, "start")
        assert _call(port, "start")["pid"] == first["pid"] == _call(port, "status")["pid"]
        changed = _call(port, "status", "--threads", "3")
        assert changed["threads"] == 0
        assert changed["restart_required"]
        second = _call(port, "restart", "--threads", "3")
        assert second["threads"] == 3
        assert second["pid"] != first["pid"]
        assert _call(port, "stop")["state"] == "stopped"
        assert not service.state().exists()
        assert _call(port, "status")["state"] == "missing"
        assert _call(port, "list", code=4)["error"]["kind"] == "stopped"
        assert not service.state().exists()
        assert _call(port, "start", "--device", "gpu", code=4)["error"]["kind"] == "gpu_unavailable"
    finally:
        execute(replace(CONFIG, port=port), "stop")


@pytest.mark.parametrize("name", ["../run", "/run", "X:/run", "aux", "folder/file:stream"])
def test_archive_paths(name):
    listing = f"Path = {runtime.target()}/{name}\nSize = 1"
    with pytest.raises(AudioError):
        runtime.layout(listing)


def test_install_and_recovery(config, monkeypatch):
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

    class Probe:
        pid = 123
        returncode = 0

        def __init__(self):
            self.stdout = io.BytesIO(b"--cpu_num_threads")

        def poll(self):
            return 0

        def wait(self):
            return 0

        def kill(self):
            pass

    def popen(*_args, **kwargs):
        kwargs["stdout"].write(b"--cpu_num_threads")
        kwargs["stdout"].flush()
        return Probe()

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    runtime.root().mkdir(parents=True)
    stale = runtime.root() / "staging-old"
    stale.mkdir()
    (stale / "archive").write_text("stale")
    orphan = _managed_runtime("runtime-" + "9" * 32)
    installed = execute(config, "install")
    assert not stale.exists()
    assert not orphan.exists()
    path = Path(installed["executable"])
    assert execute(config, "verify") == installed
    candidate = execute(config, "update-engine")
    assert path.is_file()
    assert candidate != installed
    monkeypatch.setattr(service, "launch", Mock(side_effect=AudioError("crashed", "Сбой запуска")))
    with pytest.raises(AudioError, match="Сбой запуска"):
        execute(config, "start")
    assert not Path(candidate["executable"]).exists()
    assert execute(config, "verify") == installed
    monkeypatch.setattr(runtime, "unpack", Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        execute(config, "update-engine")
    assert execute(config, "discover") == installed
    path.write_bytes(b"corrupt")
    with pytest.raises(AudioError, match="изменены"):
        execute(config, "verify")
    assert execute(config, "remove") == {"removed": True}
    assert not path.exists()
    with pytest.raises(AudioError):
        execute(config, "remove")


class Response(io.BytesIO):
    status = 200
    headers: ClassVar = {"Content-Length": "4"}


def test_download(monkeypatch, tmp_path):
    seen = {}

    def open_download(request, timeout, public, deadline=None, cancel=None):
        seen["cancel"] = cancel
        return Response(b"data")

    monkeypatch.setattr(transport, "_open", open_download)
    url = "https://example.org/model"
    target = tmp_path / "file"
    cancel = Event()
    transport.download(
        url, target, Mock(), digest=hashlib.sha256(b"data").hexdigest(), cancel=cancel
    )
    assert target.read_bytes() == b"data"
    assert seen["cancel"] is cancel
    upper = tmp_path / "upper"
    transport.download(
        "HTTPS://example.org/model", upper, Mock(), digest=hashlib.sha256(b"data").hexdigest()
    )
    assert upper.read_bytes() == b"data"
    with pytest.raises(AudioError, match="SHA-256"):
        transport.download(url, tmp_path / "bad", Mock(), digest="0" * 64)
    assert not (tmp_path / "bad").exists()
    with pytest.raises(AudioError, match="полностью"):
        transport.download(url, tmp_path / "short", Mock(), size=5)
    with pytest.raises(AudioError, match="размер"):
        transport.download(url, tmp_path / "large", Mock(), limit=3)
    with pytest.raises(AudioError, match="HTTPS"):
        transport.download("file:///data", tmp_path / "local", Mock())
    cancel.set()
    with pytest.raises(AudioError) as error:
        transport.download(url, tmp_path / "cancelled", Mock(), cancel=cancel)
    assert error.value.kind == "closed"
    assert not (tmp_path / "cancelled").exists()


def test_download_read_failure_has_download_reason(monkeypatch, tmp_path):
    class BrokenResponse(Response):
        def read1(self, size: int | None = -1) -> bytes:
            raise OSError("read failed")

    monkeypatch.setattr(transport, "_open", lambda *args, **kwargs: BrokenResponse(b""))
    with pytest.raises(AudioError) as error:
        transport.download("https://example.org/model", tmp_path / "broken", Mock())
    assert error.value.kind == "unavailable"
    assert error.value.reason == "audioDownloadUnavailable"
    assert not (tmp_path / "broken").exists()


def test_audio_error_rejects_unregistered_reason():
    with pytest.raises(ValueError):
        AudioError("model", "Сбой", reason="unknownReason")


def _metadata(payload: bytes, **changes):
    metadata = {
        "aivm_model_uuid": UID,
        "name": "Тест",
        "version": "1.0.0",
        "license_type": "CC0",
        "license_text": None,
        "file_size": len(payload),
        "model_type": "AIVMX",
        "model_format": "ONNX",
        "model_architecture": "Style-Bert-VITS2",
        "checksum": hashlib.sha256(payload).hexdigest(),
    }
    metadata.update(changes)
    return metadata


def test_network_install_with_real_https_stand(external, trusted_tls, monkeypatch):
    payload = aivmx(content=b"payload", version="1.0.0")
    metadata = _metadata(payload)
    other_uid = "11111111-1111-4111-8111-111111111111"
    direct_payload = aivmx(content=b"payload", version="1.0.0", uid=other_uid)
    with LabServer(tls=True) as lab:
        prefix = f"/v1/aivm-models/{UID}"
        lab.routes = {
            prefix: lambda h: LabHandler.send_json(h, 200, {"model_files": [metadata]}),
            prefix + "/download?model_type=AIVMX": lambda h: LabHandler.send(h, 200, payload),
            "/direct/model.aivmx": lambda h: LabHandler.send(h, 200, direct_payload),
        }
        monkeypatch.setattr(models, "API", f"https://127.0.0.1:{lab.port}/v1/aivm-models/")
        assert execute(external, "hub", models.HUB + UID)["license_type"] == "CC0"
        added = execute(external, "add", UID)
        assert added["installed"] == [UID]
        assert added["source"] == models.HUB + UID
        assert added["changed"][0]["version"] == "1.0.0"
        direct = execute(external, "add", f"https://127.0.0.1:{lab.port}/direct/model.aivmx")
        assert set(direct["installed"]) == {UID, other_uid}
        assert direct["changed"][0]["uuid"] == other_uid


@pytest.mark.parametrize(
    "changes",
    [
        {"checksum": None},
        {"checksum": ""},
        {"checksum": "xyz"},
        {"checksum": "A" * 64},
        {"file_size": None},
        {"file_size": 0},
        {"file_size": -1},
        {"file_size": True},
        {"file_size": "7"},
        {"file_size": 2 * 1024**3 + 1},
        {"version": ""},
        {"version": None},
        {"name": None},
        {"license_type": None},
        {"license_type": ""},
        {"model_format": "AIVMX"},
        {"model_architecture": "unknown"},
        {"aivm_model_uuid": "11111111-1111-4111-8111-111111111111"},
    ],
)
def test_aivis_hub_metadata_is_validated_before_download(monkeypatch, changes):
    payload = aivmx()
    metadata = _metadata(payload, **changes)
    monkeypatch.setattr(models, "request", Mock(return_value={"model_files": [metadata]}))
    download = Mock()
    monkeypatch.setattr(models, "download", download)
    with pytest.raises(AudioError):
        models.catalog(models.HUB + UID)
    download.assert_not_called()


def test_model_errors_keep_concrete_reasons(monkeypatch, tmp_path):
    def catalog_reason(response):
        monkeypatch.setattr(models, "request", Mock(return_value=response))
        with pytest.raises(AudioError) as error:
            models.catalog(models.HUB + UID)
        return error.value.reason

    assert catalog_reason({"model_files": "bad"}) == "audioCatalogInvalid"
    assert catalog_reason({"model_files": []}) == "audioCatalogMissing"
    metadata = _metadata(aivmx(), checksum=None)
    assert catalog_reason({"model_files": [metadata]}) == "audioHubMetadata"
    bad_manifest = tmp_path / "bad.aivmx"
    bad_manifest.write_bytes(b"not a model")
    with pytest.raises(AudioError) as error:
        models.manifest(bad_manifest)
    assert error.value.reason == "audioManifestInvalid"
    monkeypatch.setattr(
        models, "catalog", lambda source, cancel=None: {"uuid": UID, "source": source}
    )

    def prepare_changed():
        with models.prepare(models.HUB + UID, Mock(), expected="old"):
            pass

    with pytest.raises(AudioError) as error:
        prepare_changed()
    assert error.value.reason == "audioHubChanged"


def test_aivis_hub_early_refusal_does_not_touch_engine_or_downloader(
    external, trusted_tls, monkeypatch
):
    payload = aivmx()
    metadata = _metadata(payload, checksum=None)
    with LabServer(tls=True) as lab:
        lab.routes = {
            f"/v1/aivm-models/{UID}": lambda h: LabHandler.send_json(
                h, 200, {"model_files": [metadata]}
            )
        }
        monkeypatch.setattr(models, "API", f"https://127.0.0.1:{lab.port}/v1/aivm-models/")
        downloader = Mock()
        monkeypatch.setattr(models, "download", downloader)
        with pytest.raises(AudioError, match="контрольной суммы"):
            execute(external, "add", UID)
        downloader.assert_not_called()
        assert external_server(external).requests == []


@pytest.mark.parametrize(
    ("case", "match", "reason"),
    [
        ("checksum", "SHA-256", None),
        ("size", "полностью", None),
        ("uuid", "не совпадает с AivisHub", "audioManifestMismatch"),
        ("version", "не совпадает с AivisHub", "audioManifestMismatch"),
    ],
)
def test_download_integrity_failures_do_not_reach_engine(
    external, trusted_tls, monkeypatch, case, match, reason
):
    good = aivmx(content=b"payload", version="1.0.0")
    served = good
    metadata = _metadata(good)
    if case == "checksum":
        metadata["checksum"] = hashlib.sha256(b"other").hexdigest()
    elif case == "size":
        metadata["file_size"] = len(good) + 1
    elif case == "uuid":
        served = aivmx(
            content=b"payload", version="1.0.0", uid="11111111-1111-4111-8111-111111111111"
        )
        metadata = _metadata(served)
    elif case == "version":
        metadata["version"] = "9.9.9"
    with LabServer(tls=True) as lab:
        prefix = f"/v1/aivm-models/{UID}"
        lab.routes = {
            prefix: lambda h: LabHandler.send_json(h, 200, {"model_files": [metadata]}),
            prefix + "/download?model_type=AIVMX": lambda h: LabHandler.send(h, 200, served),
        }
        monkeypatch.setattr(models, "API", f"https://127.0.0.1:{lab.port}/v1/aivm-models/")
        with pytest.raises(AudioError, match=match) as error:
            execute(external, "add", UID)
        assert error.value.reason == reason
        assert external_server(external).requests == []
        assert execute(external, "list") == {"models": []}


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
    status = service.status(cfg)
    assert status["state"] == "ready"
    assert status["pid"] == 1337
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


def test_bad_engine(config, monkeypatch):
    monkeypatch.setattr(service, "request", Mock(return_value="VOICEVOX"))
    with pytest.raises(AudioError, match="AivisSpeech"):
        execute(replace(CONFIG, endpoint="http://localhost:10102"), "status")
    monkeypatch.setattr(service, "request", Mock(side_effect=["1.3.1", {"uuid": UID}, {}]))
    with pytest.raises(AudioError, match="API"):
        execute(replace(CONFIG, endpoint="http://localhost:10102"), "status")
    with pytest.raises(AudioError, match="Запустите движок"):
        execute(config, "list")


def test_link_parent_and_invalid_marker(config):
    link = runtime.target() + "/link"
    with pytest.raises(AudioError, match="ссылку"):
        runtime.layout(
            f"Path = {link}/run\nSize = 1\n\nPath = {link}\nSize = 3\nAttributes = A lrwxrwxrwx"
        )
    runtime.root().mkdir(parents=True)
    runtime.save(runtime.root() / "current", "../other")
    with pytest.raises(AudioError, match="указатель"):
        execute(config, "remove")
    assert service.local(config)["state"] == "invalid"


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

    clock = {"now": 0.0}
    monkeypatch.setattr(transport, "_open", lambda *args: Slow(b"0123456789"))
    original_read1 = Slow.read1

    def read1(self, size: int | None = -1) -> bytes:
        data = original_read1(self, size)
        clock["now"] = 20.0
        return data

    Slow.read1 = read1
    monkeypatch.setattr(transport.time, "monotonic", lambda: clock["now"])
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

    clock = {"now": 0.0}
    monkeypatch.setattr(transport, "_open", lambda *args: Slow(b"0123456789"))
    monkeypatch.setattr(transport.time, "monotonic", lambda: clock["now"])
    original_read1 = Slow.read1
    calls = {"count": 0}

    def read1(self, size: int | None = -1) -> bytes:
        calls["count"] += 1
        if calls["count"] > 1:
            clock["now"] = 1801.0
        return original_read1(self, size)

    Slow.read1 = read1
    clock["now"] = 1.0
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


def test_compatibility_policy_is_shared(monkeypatch, config):
    assert runtime.compatible("1.3.1")
    assert runtime.compatible("1.3.12")
    assert not runtime.compatible("1.3.0")
    assert not runtime.compatible("1.3.01")
    assert not runtime.compatible("1.4.0")
    assert not runtime.compatible("1.3.1-beta")
    assert not runtime.compatible(None)
    assert "1.3.1" in runtime.ENGINE_REQUIREMENT
    monkeypatch.setattr(service, "request", Mock(return_value="1.4.0"))
    with pytest.raises(AudioError, match=r"1\.3\.x от 1\.3\.1"):
        execute(replace(CONFIG, endpoint="http://localhost:10102"), "status")
    assert "1.3.x" in runtime.ENGINE_REQUIREMENT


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
    assert replace(run, created=123456.0).process() is process
    process.environ.return_value = {}
    assert run.process() is None
    process.environ.return_value = {"ANKI_TOOLKIT_ENGINE": "token"}
    process.exe.return_value = str(Path(sys.executable).parent / "other-python")
    assert run.process() is None


def test_pending_launch_is_recovered_by_token(monkeypatch, config):
    class Denied:
        def environ(self):
            raise psutil.AccessDenied()

    process = Mock()
    process.pid = 777
    process.create_time.side_effect = lambda monotonic=False: 5.0
    process.exe.return_value = str(Path(sys.executable).resolve())
    process.environ.return_value = {"ANKI_TOOLKIT_ENGINE": "token"}
    monkeypatch.setattr(service.psutil, "process_iter", lambda: iter([Denied(), process]))
    runtime.root().mkdir(parents=True)
    pending = service.Running(
        0, 0.0, "token", str(Path(sys.executable).resolve()), config.port, config.device, 0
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
    assert execute(config, "status") == {"state": "starting"}
    assert service.state().exists()


def _managed_runtime(name: str, checksum: str = "signature") -> Path:
    folder = runtime.root() / name
    folder.mkdir(parents=True)
    runtime.save(folder / "engine_manifest.json", {"uuid": runtime.ENGINE_ID, "version": "1.3.1"})
    (folder / runtime.RUN).write_bytes(b"engine")
    digest = runtime.fingerprint(folder) if checksum == "real" else checksum
    folder.with_suffix(runtime.CHECKSUM_SUFFIX).write_text(digest, "ascii")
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


def test_remove_recovers_interrupted_deletion(config):
    folder = _managed_runtime("runtime-" + "c" * 32)
    runtime.save(runtime.root() / "current", folder.name)
    shutil.rmtree(folder)
    assert execute(config, "remove") == {"removed": True}
    assert not folder.with_suffix(runtime.CHECKSUM_SUFFIX).exists()
    assert not (runtime.root() / "current").exists()

    folder = _managed_runtime("runtime-" + "d" * 32)
    runtime.save(runtime.root() / "current", folder.name)
    shutil.rmtree(folder)
    folder.with_suffix(runtime.CHECKSUM_SUFFIX).unlink()
    with pytest.raises(AudioError, match="указатель"):
        runtime.active()
    assert execute(config, "remove") == {"removed": True}
    assert not (runtime.root() / "current").exists()


def test_remove_refuses_unowned_directories(config):
    runtime.root().mkdir(parents=True)
    folder = runtime.root() / ("runtime-" + "e" * 32)
    folder.mkdir()
    (folder / "keep.txt").write_text("keep")
    runtime.save(runtime.root() / "current", folder.name)
    with pytest.raises(AudioError, match="указатель"):
        execute(config, "remove")
    assert (folder / "keep.txt").read_text() == "keep"
    assert (runtime.root() / "current").exists()

    current = _managed_runtime("runtime-" + "f" * 32)
    runtime.save(runtime.root() / "current", current.name)
    shutil.rmtree(current)
    current.with_suffix(runtime.CHECKSUM_SUFFIX).unlink()
    runtime.save(runtime.root() / "previous", folder.name)
    with pytest.raises(AudioError, match="указатель"):
        execute(config, "remove")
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


def test_saved_previous_installation_is_owned_checked_and_rollback_safe(monkeypatch):
    old = _managed_runtime("runtime-" + "3" * 32, checksum="real")
    new = _managed_runtime("runtime-" + "4" * 32, checksum="real")
    runtime.save(runtime.root() / "current", new.name)
    runtime.save(runtime.root() / "previous", old.name)

    class Probe:
        pid = 123
        returncode = 0

        def __init__(self):
            self.stdout = io.BytesIO(b"--cpu_num_threads")

        def poll(self):
            return 0

        def wait(self):
            return 0

        def kill(self):
            pass

    def popen(*_args, **kwargs):
        kwargs["stdout"].write(b"--cpu_num_threads")
        kwargs["stdout"].flush()
        return Probe()

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    explicit = runtime.root() / old.name / ".." / old.name / runtime.RUN
    info = runtime.inspect(explicit, probe=True)
    assert info == {"executable": str(explicit), "version": "1.3.1", "installation": "managed"}
    assert runtime.active() == new
    assert runtime.active("previous") == old

    (old / "extra.txt").write_text("corrupt")
    with pytest.raises(AudioError, match="изменены"):
        runtime.inspect(explicit, probe=True)
    (old / "extra.txt").unlink()
    checksum = old.with_suffix(runtime.CHECKSUM_SUFFIX)
    checksum.unlink()
    with pytest.raises(AudioError, match="отпечаток"):
        runtime.inspect(explicit, probe=True)
    checksum.write_text(runtime.fingerprint(old), "ascii")

    vendor = runtime.root() / ("runtime-" + "5" * 32)
    vendor.mkdir()
    runtime.save(vendor / "engine_manifest.json", {"uuid": runtime.ENGINE_ID, "version": "1.3.1"})
    (vendor / runtime.RUN).write_bytes(b"vendor")
    assert runtime.inspect(vendor / runtime.RUN, probe=True)["installation"] == "existing"
    with pytest.raises(AudioError):
        runtime.remove(vendor)
    assert (vendor / runtime.RUN).is_file()

    runtime.finish_update(rollback=True)
    assert runtime.active() == old
    assert old.is_dir()
    assert not new.exists()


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


def test_running_stop_honors_deadline(monkeypatch, tmp_path):
    state = tmp_path / "process.json"
    state.write_text("{}", encoding="utf8")
    process = Mock()
    process.wait.side_effect = [psutil.TimeoutExpired(0.01), psutil.TimeoutExpired(0.01)]
    run = service.Running(
        123,
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    monkeypatch.setattr(service.Running, "process", lambda _self: process)
    monkeypatch.setattr(service, "state", lambda: state)
    with pytest.raises(AudioError) as captured:
        run.stop(0.01)
    assert captured.value.kind == "busy"
    process.terminate.assert_called_once()
    process.kill.assert_called_once()
    assert state.exists()


def test_execute_timeout_bounds_control_lock(config):
    runtime.root().mkdir(parents=True)
    with closing(sqlite3.connect(runtime.root() / service.CONTROL_DB, timeout=0)) as db:
        db.execute("BEGIN IMMEDIATE")
        started = time.monotonic()
        with pytest.raises(AudioError) as captured:
            execute(config, "stop", timeout=0.15)
        assert captured.value.kind == "busy"
        assert time.monotonic() - started < 1.0
        db.rollback()


def test_execute_timeout_cancels_pending_preflight(config, monkeypatch):
    entry = SimpleNamespace(
        operation_id="pending",
        action="update",
        baseline="old",
        expected="new",
        uuid=UID,
        endpoint="http://127.0.0.1:10101",
    )
    entered = Event()

    def slow_request(url, *, cancel=None, **_kwargs):
        entered.set()
        assert cancel is not None
        cancel.wait(10)
        assert cancel.is_set()
        raise AudioError("closed", service.CANCELLED_MESSAGE)

    monkeypatch.setattr(service, "_journal_read", lambda: [entry])
    monkeypatch.setattr(service, "_entry_alive", lambda _entry: True)
    monkeypatch.setattr(service, "request", slow_request)
    started = time.monotonic()
    with pytest.raises(AudioError) as captured:
        execute(config, "stop", timeout=0.15)
    assert entered.is_set()
    assert captured.value.kind == "busy"
    assert time.monotonic() - started < 1.0


def test_dangerous_voice_cancel_interrupts_control_lock_wait(external, monkeypatch):
    runtime.root().mkdir(parents=True, exist_ok=True)
    cancel = Event()
    called = Event()
    monkeypatch.setattr(service, "_run_voice", lambda *args, **kwargs: called.set() or {})
    lock = sqlite3.connect(runtime.root() / service.CONTROL_DB, timeout=0)
    lock.execute("BEGIN IMMEDIATE")
    errors = []

    def run():
        try:
            execute(external, "delete", UID, cancel=cancel)
        except BaseException as exc:
            errors.append(exc)

    worker = Thread(target=run)
    try:
        worker.start()
        time.sleep(0.15)
        cancel.set()
        worker.join(2)
    finally:
        lock.rollback()
        lock.close()
        cancel.set()
        worker.join(2)
    assert not worker.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], AudioError)
    assert errors[0].kind == "closed"
    assert not called.is_set()


def test_deadline_event_wait_reports_deadline():
    expired = service._DeadlineEvent(time.monotonic() + 0.01, None)
    assert expired.wait(1)
    assert expired.is_set()
    assert not service._DeadlineEvent(time.monotonic() + 10, None).wait(0.01)


def test_install_requires_confirmed_model_version(external, monkeypatch, tmp_path):
    first = tmp_path / "voice.aivmx"
    first.write_bytes(aivmx())
    assert execute(external, "add", str(first))["installed"] == [UID]
    real_upload = models.upload
    other = "11111111-1111-4111-8111-111111111111"
    second = tmp_path / "other.aivmx"
    second.write_bytes(aivmx(content=b"payload", uid=other))
    monkeypatch.setattr(models, "upload", lambda *args, **kwargs: None)
    with pytest.raises(AudioError, match="не подтвердил"):
        execute(external, "add", str(second))
    mismatched = tmp_path / "mismatched.aivmx"
    mismatched.write_bytes(aivmx(version="9.9.9"))
    with pytest.raises(AudioError, match="не подтвердил"):
        execute(external, "add", str(mismatched))
    monkeypatch.setattr(models, "upload", real_upload)
    updated = tmp_path / "updated.aivmx"
    updated.write_bytes(aivmx(version="1.1.0"))
    result = execute(external, "add", str(updated))
    assert result["changed"][0]["version"] == "1.1.0"
    assert execute(external, "info", UID)["version"] == "1.1.0"
    bad = tmp_path / "bad.aivmx"
    bad.write_bytes(b"not an aivmx")
    with pytest.raises(AudioError, match="манифест"):
        execute(external, "add", str(bad))


def test_audio_server_stand_routes_and_multipart():
    import urllib.error
    import urllib.request

    with Server(0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def call(path, method="GET", data=None, headers=None):
            req = urllib.request.Request(
                base + path, data=data, method=method, headers=headers or {}
            )
            try:
                with opener.open(req, timeout=5) as response:
                    return response.status, response.read()
            except urllib.error.HTTPError as error:
                with error:
                    return error.code, error.read()

        try:
            assert call(f"/aivm_models/{UID}")[0] == 404
            assert call(f"/aivm_models/{UID}/unload", "POST")[0] == 404
            assert call(f"/aivm_models/{UID}/update", "POST")[0] == 404
            assert call(f"/aivm_models/{UID}/uninstall", "DELETE")[0] == 404
            assert call("/unknown", "POST")[0] == 404
            assert server.models == {}
            boundary = "test-boundary"
            body = aivmx()
            good = (
                (
                    f"--{boundary}\r\n"
                    'Content-Disposition: form-data; name="file"; filename="model.aivmx"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode()
                + body
                + f"\r\n--{boundary}--\r\n".encode()
            )
            headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
            assert call("/aivm_models/install", "POST", good[:-4], headers)[0] == 422
            assert (
                call("/aivm_models/install", "POST", good, {"Content-Type": "text/plain"})[0] == 422
            )
            assert call("/aivm_models/install", "POST", good, headers)[0] == 204
            assert UID in server.models
            bad_content = aivmx(content=b"not-payload")
            bad = (
                (
                    f"--{boundary}\r\n"
                    'Content-Disposition: form-data; name="file"; filename="model.aivmx"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode()
                + bad_content
                + f"\r\n--{boundary}--\r\n".encode()
            )
            assert call("/aivm_models/install", "POST", bad, headers)[0] == 422
            assert server.models[UID]["manifest"]["version"] == "1.0.0"
            assert call(f"/aivm_models/{UID}/unloads", "POST")[0] == 404
            assert server.models[UID]["is_loaded"] is False
            assert call(f"/aivm_models/{UID}/load", "POST")[0] == 204
            assert server.models[UID]["is_loaded"] is True
            assert call(f"/aivm_models/{UID}/unload", "POST")[0] == 204
            assert server.models[UID]["is_loaded"] is False
            assert call(f"/aivm_models/{UID}/update", "POST")[0] == 204
            assert server.models[UID]["manifest"]["version"] == "2.0.0"
            assert call(f"/aivm_models/{UID}/update", "POST")[0] == 422
            assert call(f"/aivm_models/{UID}/uninstall", "DELETE")[0] == 204
            assert server.models == {}
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.skipif(os.name == "nt", reason="Символ ? недопустим в имени файла Windows")
def test_local_source_keeps_question_mark(external, tmp_path):
    question = tmp_path / "voice?.aivmx"
    question.write_bytes(aivmx())
    assert execute(external, "add", str(question))["source"] == str(question)


def test_external_operations_do_not_take_control_lock(external, config):
    runtime.root().mkdir(parents=True)
    with closing(sqlite3.connect(runtime.root() / "control.sqlite", timeout=0)) as db:
        db.execute("BEGIN EXCLUSIVE")
        assert execute(external, "list") == {"models": []}
        with pytest.raises(AudioError) as error:
            execute(config, "list")
        assert error.value.kind != "busy"


@pytest.mark.parametrize("version", ["1.3.1", "1.3.2"])
def test_start_finalizes_pending_update(config, monkeypatch, version):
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
        SimpleNamespace(status=psutil.CONN_LISTEN, laddr=("127.0.0.1", config.port))
    ]
    run = service.Running(55, 5.0, "token", str(exe), config.port, config.device, config.threads)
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
        result = execute(config, "start")
        assert result["state"] == "ready"
        assert not (runtime.root() / "previous").exists()
        assert runtime.active() == new
        assert not old.exists()
    else:
        with pytest.raises(AudioError, match="отличается от манифеста"):
            execute(config, "start")
        assert runtime.active() == old
        assert not new.exists()
        assert not service.state().exists()
        process.terminate.assert_called_once()


def _gpu_run(config, log: Path, *, device: str = "gpu") -> service.Running:
    info = log.stat()
    return service.Running(
        4321,
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        config.port,
        device,
        config.threads,
        log_dev=info.st_dev,
        log_ino=info.st_ino,
    )


def _gpu_process(config, *, port: int | None = None):
    process = Mock()
    process.is_running.return_value = True
    process.net_connections.return_value = [
        SimpleNamespace(status=psutil.CONN_LISTEN, laddr=("127.0.0.1", port or config.port))
    ]
    return process


def _ready_gpu(config, monkeypatch, run, process, devices=None):
    monkeypatch.setattr(
        service,
        "probe",
        Mock(
            return_value={
                "version": "1.3.1",
                "devices": devices or {"cpu": True, "cuda": True, "dml": False},
                "endpoint": run.endpoint,
            }
        ),
    )
    return service.ready(run, process, 1.0)


def test_gpu_confirmation_streams_whole_log_and_detects_contradictions(config, monkeypatch):
    runtime.root().mkdir(parents=True)
    log = runtime.root() / "engine.log"
    process = _gpu_process(config)
    big = b"startup line\n" * (350_000)
    assert len(big) > 4 * 1024**2
    log.write_bytes(big + b"Using GPU (DirectML) for inference.\n" + b"tail\n" * 1000)
    run = _gpu_run(config, log)
    result = _ready_gpu(config, monkeypatch, run, process)
    assert result["state"] == "ready"
    assert result["device"] == "gpu"

    marker = b"Using GPU (DirectML) for inference.\n"
    log.write_bytes(b"x" * (service.GPU_LOG_CHUNK - 5) + marker)
    run = _gpu_run(config, log)
    assert _ready_gpu(config, monkeypatch, run, process)["state"] == "ready"

    log.write_bytes(marker + b"Using CPU for inference.\n")
    run = _gpu_run(config, log)
    with pytest.raises(AudioError, match="GPU") as error:
        _ready_gpu(config, monkeypatch, run, process)
    assert error.value.kind == "gpu_unavailable"

    log.write_bytes(b"Using CPU for inference.\n")
    run = _gpu_run(config, log)
    with pytest.raises(AudioError) as error:
        _ready_gpu(config, monkeypatch, run, process)
    assert error.value.kind == "gpu_unavailable"

    log.write_bytes(b"no gpu marker here\n" * 100)
    run = _gpu_run(config, log)
    with pytest.raises(AudioError) as error:
        _ready_gpu(config, monkeypatch, run, process)
    assert error.value.kind == "gpu_unavailable"

    log.write_bytes(marker)
    run = _gpu_run(config, log)
    with pytest.raises(AudioError) as error:
        _ready_gpu(config, monkeypatch, run, process, {"cpu": True, "cuda": False, "dml": False})
    assert error.value.kind == "gpu_unavailable"

    replacement = runtime.root() / "new-engine.log"
    replacement.write_bytes(marker)
    replacement.replace(log)
    with pytest.raises(AudioError) as error:
        _ready_gpu(config, monkeypatch, run, process)
    assert error.value.kind == "gpu_unavailable"


def test_gpu_cache_rescans_only_appended_log_tail(config, monkeypatch):
    runtime.root().mkdir(parents=True)
    log = runtime.root() / "engine.log"
    marker = b"Using GPU (DirectML) for inference.\n"
    log.write_bytes(b"x" * (4 * 1024**2) + marker)
    run = _gpu_run(config, log)
    process = _gpu_process(config)
    monkeypatch.setattr(
        service,
        "probe",
        Mock(
            return_value={
                "version": "1.3.1",
                "devices": {"cpu": True, "cuda": True, "dml": False},
                "endpoint": run.endpoint,
            }
        ),
    )
    bases = []
    original = service._scan_gpu_log

    def spy(path, base, *args, **kwargs):
        bases.append(base)
        return original(path, base, *args, **kwargs)

    monkeypatch.setattr(service, "_scan_gpu_log", spy)
    assert service.ready(run, process, 1.0, persist_gpu=True)["state"] == "ready"
    cache = json.loads((runtime.root() / service.GPU_CACHE_FILE).read_text("utf8"))
    assert cache["offset"] == log.stat().st_size
    assert cache["gpu"] is True
    assert cache["size"] == log.stat().st_size
    assert cache["mtime_ns"] == log.stat().st_mtime_ns
    assert bases == [0]

    assert service.ready(run, process, 1.0)["state"] == "ready"
    assert bases == [0]

    previous_offset = cache["offset"]
    with log.open("ab") as stream:
        stream.write(b"normal log line\n")
    assert service.ready(run, process, 1.0)["state"] == "ready"
    assert bases[-1] == previous_offset
    updated = json.loads((runtime.root() / service.GPU_CACHE_FILE).read_text("utf8"))
    assert updated["offset"] == log.stat().st_size

    current_size = log.stat().st_size
    cpu_marker = b"Using CPU for inference.\n"
    replacement = b"y" * (4 * 1024**2) + cpu_marker
    replacement += b" " * (current_size - len(replacement))
    assert len(replacement) == current_size
    time.sleep(0.02)
    log.write_bytes(replacement)
    with pytest.raises(AudioError) as error:
        service.ready(run, process, 1.0)
    assert error.value.kind == "gpu_unavailable"
    assert bases[-1] == 0

    without_gpu = b"z" * (4 * 1024**2) + b"no gpu marker here\n"
    without_gpu += b" " * (current_size - len(without_gpu))
    time.sleep(0.02)
    log.write_bytes(without_gpu)
    with pytest.raises(AudioError) as error:
        service.ready(run, process, 1.0)
    assert error.value.kind == "gpu_unavailable"
    assert bases[-1] == 0


def test_status_typed_contract_and_validation(config, external, monkeypatch, capsys):
    assert service.status(external)["state"] == "external"
    assert service.status(config) == {"state": "missing"}
    runtime.save(
        service.state(),
        asdict(
            service.Running(
                0, 0.0, "token", str(Path(sys.executable).resolve()), config.port, "cpu", 0
            )
        ),
    )
    assert service.status(config) == {"state": "starting"}
    assert service.state().exists()
    service.state().unlink()
    vendor = runtime.root() / "vendor"
    vendor.mkdir(parents=True)
    runtime.save(vendor / "engine_manifest.json", {"uuid": runtime.ENGINE_ID, "version": "1.3.1"})
    (vendor / runtime.RUN).write_bytes(b"engine")
    stopped = service.status(
        replace(CONFIG, port=config.port, executable=str(vendor / runtime.RUN))
    )
    assert stopped["state"] == "stopped"
    assert stopped["installation"] == "existing"
    assert stopped["executable"] == str(vendor / runtime.RUN)
    assert stopped["version"] == "1.3.1"
    for bad in (
        {},
        {"state": "ready"},
        {"state": "missing", "extra": 1},
        {"state": "external", "version": "1.3.1", "devices": {"cpu": "yes"}, "endpoint": "x"},
        {"state": "external", "version": 131, "devices": {}, "endpoint": "x"},
    ):
        monkeypatch.setattr(service, "execute", Mock(return_value=bad))
        with pytest.raises(AudioError) as error:
            service.status(external)
        assert error.value.kind == "invalid"
    assert capsys.readouterr().out == ""


def test_status_reports_unresponsive_live_engine(config, monkeypatch):
    run = SimpleNamespace(pid=123, process=lambda: object())
    monkeypatch.setattr(service, "_snapshot", lambda: run)

    def fail(*args, **kwargs):
        raise AudioError("unavailable", "Движок не отвечает")

    monkeypatch.setattr(service, "_live", fail)
    assert service.status(config) == {"state": "unresponsive"}


def test_pause_before_spawn_model_command_does_not_delete_pending_record(tmp_path):
    port = free_port()
    pause = tmp_path / "pause"
    env = {"AUDIO_CLI_PAUSE_BEFORE_POPEN": str(pause)}
    start = _spawn_cli(port, "start", env=env)
    try:
        wait_until(lambda: (pause / "popen.waiting").exists())
        pending = json.loads(service.state().read_text("utf8"))
        assert pending["pid"] == 0
        token = pending["token"]
        listed = _call(port, "list", code=4)
        assert listed["error"]["kind"] == "stopped"
        assert json.loads(service.state().read_text("utf8"))["token"] == token
        assert json.loads(service.state().read_text("utf8"))["pid"] == 0
        (pause / "popen.release").write_text("go")
        out, err = start.communicate(timeout=30)
        assert start.returncode == 0, (out, err)
        ready = json.loads(out)
        assert ready["state"] == "ready"
        assert _call(port, "status")["pid"] == ready["pid"]
        kill_pid(ready["pid"])
    finally:
        (pause / "popen.release").write_text("go")
        if start.poll() is None:
            start.kill()
            start.wait(5)
        execute(replace(CONFIG, port=port), "stop")


def test_interrupted_cli_recovers_spawned_process_without_duplicate(tmp_path):
    port = free_port()
    pause = tmp_path / "after"
    env = {"AUDIO_CLI_PAUSE_AFTER_POPEN": str(pause)}
    start = _spawn_cli(port, "start", env=env)
    child = None
    try:
        wait_until(lambda: (pause / "popen.done").exists())
        child = int((pause / "popen.done").read_text())
        start.kill()
        start.wait(10)
        assert psutil.pid_exists(child)
        status = _call(port, "status")
        assert status["state"] == "ready"
        assert status["pid"] == child
        assert json.loads(service.state().read_text("utf8"))["pid"] == 0
        again = _call(port, "start")
        assert again["pid"] == child
        saved = json.loads(service.state().read_text("utf8"))
        assert saved["pid"] == child
        token = saved["token"]
        matches = []
        for proc in psutil.process_iter():
            try:
                name = Path(proc.exe()).name.lower()
                if "python" in name and proc.environ().get("ANKI_TOOLKIT_ENGINE") == token:
                    matches.append(proc.pid)
            except psutil.Error:
                continue
        assert matches == [child]
        assert _call(port, "stop")["state"] == "stopped"
        assert not psutil.pid_exists(child)
    finally:
        if start.poll() is None:
            start.kill()
            start.wait(5)
        if child is not None:
            kill_pid(child)
        execute(replace(CONFIG, port=port), "stop")


def test_explicit_own_add_blocks_stop_until_write_completes(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    payload = aivmx()
    source.write_bytes(payload)
    add = _spawn_cli(port, "add", str(source), "--endpoint", f"http://127.0.0.1:{port}", env=env)
    try:
        wait_until(lambda: (gate / "install.started").exists())
        partial = models_dir / f"{UID}.aivmx"
        assert partial.exists()
        assert partial.read_bytes() != payload
        contended = subprocess.run(
            [
                sys.executable,
                "-c",
                BOOTSTRAP,
                str(SCRIPT),
                "audio",
                "stop",
                "--port",
                str(port),
                "--json",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            env={**os.environ, **env},
        )
        assert contended.returncode == 4, (contended.stdout, contended.stderr)
        assert json.loads(contended.stdout)["error"]["kind"] == "busy"
        assert psutil.pid_exists(pid)
        assert partial.read_bytes() != payload
        (gate / "install.release").write_text("go")
        out, err = add.communicate(timeout=30)
        assert add.returncode == 0, (out, err)
        added = json.loads(out)
        assert added["installed"] == [UID]
        assert partial.read_bytes() == payload
        assert parse_aivmx(partial.read_bytes())[:2] == (UID, "1.0.0")
        assert _call(port, "stop")["state"] == "stopped"
        assert not psutil.pid_exists(pid)
    finally:
        (gate / "install.release").write_text("go")
        if add.poll() is None:
            add.kill()
            add.wait(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_ipv4_mapped_ipv6_own_add_blocks_stop(tmp_path):
    if not mapped_loopback_available():
        pytest.skip("IPv4-mapped IPv6 loopback недоступен в этой среде")
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    payload = aivmx()
    source.write_bytes(payload)
    endpoint = f"http://[::ffff:127.0.0.1]:{port}"
    add = _spawn_cli(port, "add", str(source), "--endpoint", endpoint, env=env)
    try:
        wait_until(lambda: (gate / "install.started").exists())
        partial = models_dir / f"{UID}.aivmx"
        assert partial.exists()
        assert partial.read_bytes() != payload
        assert _journal_file().exists()
        contended = _call(port, "stop", code=4, env=env)
        assert contended["error"]["kind"] == "busy"
        assert psutil.pid_exists(pid)
        assert partial.read_bytes() != payload
        (gate / "install.release").write_text("go")
        out, err = add.communicate(timeout=30)
        assert add.returncode == 0, (out, err)
        assert json.loads(out)["installed"] == [UID]
        assert partial.read_bytes() == payload
        assert _call(port, "stop", env=env)["state"] == "stopped"
        assert not psutil.pid_exists(pid)
    finally:
        (gate / "install.release").write_text("go")
        if add.poll() is None:
            add.kill()
            add.wait(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_update_blocks_restart_until_rewrite_completes(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    try:
        gate.mkdir(parents=True, exist_ok=True)
        (gate / "install.release").write_text("go")
        _call(port, "add", str(source), "--endpoint", f"http://127.0.0.1:{port}")
        assert parse_aivmx((models_dir / f"{UID}.aivmx").read_bytes())[:2] == (UID, "1.0.0")
        (gate / "install.release").unlink()
        update = _spawn_cli(port, "update", UID, "--endpoint", f"http://127.0.0.1:{port}", env=env)
        wait_until(lambda: (gate / "update.started").exists())
        contended = subprocess.run(
            [
                sys.executable,
                "-c",
                BOOTSTRAP,
                str(SCRIPT),
                "audio",
                "restart",
                "--port",
                str(port),
                "--json",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            env={**os.environ, **env},
        )
        assert contended.returncode == 4, (contended.stdout, contended.stderr)
        assert json.loads(contended.stdout)["error"]["kind"] == "busy"
        assert psutil.pid_exists(pid)
        (gate / "update.release").write_text("go")
        out, err = update.communicate(timeout=30)
        assert update.returncode == 0, (out, err)
        assert json.loads(out)["version"] == "2.0.0"
        assert parse_aivmx((models_dir / f"{UID}.aivmx").read_bytes())[:2] == (UID, "2.0.0")
        restarted = _call(port, "restart")
        assert restarted["pid"] != pid
        assert parse_aivmx((models_dir / f"{UID}.aivmx").read_bytes())[:2] == (UID, "2.0.0")
        kill_pid(restarted["pid"])
    finally:
        (gate / "update.release").write_text("go")
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def _journal_file() -> Path:
    return runtime.root() / service.MODEL_JOURNAL_FILE


def _journal_entries() -> list[dict]:
    return cast(list[dict], json.loads(_journal_file().read_text("utf8")))


def _engine_models(port: int) -> dict:
    try:
        data = transport.request(
            f"http://127.0.0.1:{port}/aivm_models", timeout=1.0, operation="list"
        )
    except AudioError:
        return {}
    return cast(dict, data) if isinstance(data, dict) else {}


def _journal_operation(action: str) -> service.ModelOperation:
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    endpoint = "http://127.0.0.1:10101"
    if action == "add":
        return service.ModelOperation("add", UID, endpoint, run, expected="1.0.0")
    if action == "update":
        return service.ModelOperation("update", UID, endpoint, run, baseline="1.0.0")
    return service.ModelOperation("delete", UID, endpoint, run)


def _owned_run() -> service.Running:
    return service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )


def _cancel_on_journal_save(monkeypatch, cancel: Event) -> None:
    original = service._journal_save

    def save_then_cancel(entries):
        original(entries)
        if entries:
            cancel.set()

    monkeypatch.setattr(service, "_journal_save", save_then_cancel)


def test_pending_add_survives_client_timeout_and_blocks_lifecycle(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    payload = aivmx()
    source.write_bytes(payload)
    add = _spawn_cli(
        port,
        "add",
        str(source),
        "--endpoint",
        f"http://127.0.0.1:{port}",
        env=env | {"AUDIO_CLI_MODEL_TIMEOUT": "0.4"},
    )
    try:
        wait_until(lambda: (gate / "install.started").exists())
        partial = models_dir / f"{UID}.aivmx"
        assert partial.exists()
        assert partial.read_bytes() != payload
        out, err = add.communicate(timeout=30)
        assert add.returncode == 4, (out, err)
        assert json.loads(out)["error"]["kind"] == "unavailable"
        entries = _journal_entries()
        assert [
            (item["action"], item["uuid"], item["expected"], item["baseline"]) for item in entries
        ] == [("add", UID, "1.0.0", None)]
        assert entries[0]["endpoint"] == f"http://127.0.0.1:{port}"
        assert entries[0]["run"]["pid"] == pid
        assert partial.read_bytes() != payload
        time.sleep(service.JOURNAL_TIMEOUT + 0.2)
        for action in ("stop", "restart"):
            contended = _call(port, action, code=4, env=env)
            assert contended["error"]["kind"] == "busy"
            assert "Не подтверждено" in contended["error"]["message"]
            assert "audio stop" in contended["error"]["message"]
            assert psutil.pid_exists(pid)
            assert partial.read_bytes() != payload
            assert _journal_file().exists()
        blocked = _call(port, "delete", UID, code=4, env=env)
        assert blocked["error"]["kind"] == "busy"
        assert "Не подтверждено" in blocked["error"]["message"]
        assert psutil.pid_exists(pid)
        assert partial.read_bytes() != payload
        assert _journal_file().exists()
        (gate / "install.release").write_text("go")
        wait_until(lambda: UID in _engine_models(port))
        assert _call(port, "list")["models"][0]["uuid"] == UID
        assert _journal_file().exists()
        assert _call(port, "stop")["state"] == "stopped"
        assert not psutil.pid_exists(pid)
        assert not _journal_file().exists()
    finally:
        (gate / "install.release").write_text("go")
        if add.poll() is None:
            add.kill()
            add.wait(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_pending_update_survives_killed_cli_and_blocks_restart_until_confirmed(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    update = None
    try:
        gate.mkdir(parents=True, exist_ok=True)
        (gate / "install.release").write_text("go")
        _call(port, "add", str(source), "--endpoint", f"http://127.0.0.1:{port}")
        model_file = models_dir / f"{UID}.aivmx"
        assert parse_aivmx(model_file.read_bytes())[:2] == (UID, "1.0.0")
        (gate / "install.release").unlink()
        update = _spawn_cli(port, "update", UID, "--endpoint", f"http://127.0.0.1:{port}", env=env)
        wait_until(lambda: (gate / "update.started").exists())
        partial = model_file.read_bytes()
        assert partial != aivmx(version="2.0.0")
        entries = _journal_entries()
        assert [
            (item["action"], item["uuid"], item["baseline"], item["expected"]) for item in entries
        ] == [("update", UID, "1.0.0", None)]
        kill_tree(update.pid)
        update.wait(10)
        assert _journal_file().exists()
        time.sleep(0.3)
        for action in ("stop", "restart"):
            contended = _call(port, action, code=4, env=env)
            assert contended["error"]["kind"] == "busy"
            assert psutil.pid_exists(pid)
            assert model_file.read_bytes() == partial
        (gate / "update.release").write_text("go")
        wait_until(
            lambda: _engine_models(port).get(UID, {}).get("manifest", {}).get("version") == "2.0.0"
        )
        restarted = _call(port, "restart")
        assert restarted["pid"] != pid
        assert not _journal_file().exists()
        assert parse_aivmx(model_file.read_bytes())[:2] == (UID, "2.0.0")
        kill_pid(restarted["pid"])
        kill_pid(pid)
    finally:
        (gate / "update.release").write_text("go")
        if update is not None and update.poll() is None:
            kill_tree(update.pid)
            update.wait(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_same_version_overwrite_keeps_protection_until_process_death(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    payload = aivmx()
    source.write_bytes(payload)
    overwrite = None
    try:
        gate.mkdir(parents=True, exist_ok=True)
        (gate / "install.release").write_text("go")
        _call(port, "add", str(source), "--endpoint", f"http://127.0.0.1:{port}")
        model_file = models_dir / f"{UID}.aivmx"
        assert parse_aivmx(model_file.read_bytes())[:2] == (UID, "1.0.0")
        baseline_signature = service._file_signature(model_file.stat())
        (gate / "install.release").unlink()
        (gate / "install.started").unlink()
        overwrite = _spawn_cli(
            port,
            "add",
            str(source),
            "--endpoint",
            f"http://127.0.0.1:{port}",
            env=env,
        )
        wait_until(lambda: (gate / "install.started").exists())
        partial = model_file.read_bytes()
        assert partial != payload
        entries = _journal_entries()
        assert [
            (
                item["action"],
                item["uuid"],
                item["baseline"],
                item["expected"],
                item["size"],
                item["digest"],
            )
            for item in entries
        ] == [("add", UID, "1.0.0", "1.0.0", len(payload), hashlib.sha256(payload).hexdigest())]
        assert entries[0]["baseline_stat"] == list(baseline_signature)
        kill_tree(overwrite.pid)
        overwrite.wait(10)
        assert _journal_file().exists()
        for action in ("stop", "restart"):
            contended = _call(port, action, code=4, env=env)
            assert contended["error"]["kind"] == "busy"
            assert psutil.pid_exists(pid)
            assert model_file.read_bytes() == partial
            assert _journal_file().exists()
        (gate / "install.release").write_text("go")
        wait_until(lambda: model_file.read_bytes() == payload)
        assert service._file_signature(model_file.stat()) != baseline_signature
        stopped = _call(port, "stop")
        assert stopped["state"] == "stopped"
        assert not psutil.pid_exists(pid)
        assert not _journal_file().exists()
        assert parse_aivmx(model_file.read_bytes())[:2] == (UID, "1.0.0")
        restarted = _call(port, "start", env=env)
        pid = restarted["pid"]
        endpoint = f"http://127.0.0.1:{port}"
        assert _call(port, "add", str(source), "--endpoint", endpoint)["installed"] == [UID]
        assert _call(port, "add", str(source), "--endpoint", endpoint)["installed"] == [UID]
        assert not _journal_file().exists()
        assert _call(port, "stop")["state"] == "stopped"
        assert not psutil.pid_exists(pid)
    finally:
        (gate / "install.release").write_text("go")
        if overwrite is not None and overwrite.poll() is None:
            kill_tree(overwrite.pid)
            overwrite.wait(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_same_version_overwrite_without_file_path_is_rejected_before_upload(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    env = {"AUDIO_SERVER_GATE": str(gate)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    endpoint = f"http://127.0.0.1:{port}"
    try:
        gate.mkdir(parents=True, exist_ok=True)
        (gate / "install.release").write_text("go")
        _call(port, "add", str(source), "--endpoint", endpoint)
        (gate / "install.release").unlink()
        (gate / "install.started").unlink()
        rejected = _call(
            port,
            "add",
            str(source),
            "--endpoint",
            endpoint,
            code=4,
            env=env,
        )
        assert rejected["error"]["kind"] == "model"
        assert "исходный файл" in rejected["error"]["message"]
        assert not (gate / "install.started").exists()
        assert not _journal_file().exists()
        assert UID in _engine_models(port)
        assert psutil.pid_exists(pid)
        assert _call(port, "stop", env=env)["state"] == "stopped"
        assert not psutil.pid_exists(pid)
    finally:
        (gate / "install.release").write_text("go")
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_same_version_overwrite_requires_existing_baseline_file(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    endpoint = f"http://127.0.0.1:{port}"
    try:
        gate.mkdir(parents=True, exist_ok=True)
        (gate / "install.release").write_text("go")
        _call(port, "add", str(source), "--endpoint", endpoint)
        model_file = models_dir / f"{UID}.aivmx"
        assert parse_aivmx(model_file.read_bytes())[:2] == (UID, "1.0.0")
        (gate / "install.release").unlink()
        (gate / "install.started").unlink()
        model_file.unlink()
        rejected = _call(
            port,
            "add",
            str(source),
            "--endpoint",
            endpoint,
            code=4,
            env=env,
        )
        assert rejected["error"]["kind"] == "model"
        assert "исходный файл" in rejected["error"]["message"]
        assert not (gate / "install.started").exists()
        assert not _journal_file().exists()
        assert psutil.pid_exists(pid)
        assert _call(port, "stop", env=env)["state"] == "stopped"
        assert not psutil.pid_exists(pid)
    finally:
        (gate / "install.release").write_text("go")
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


@pytest.mark.parametrize("action", ["stop", "restart"])
def test_file_confirmation_runs_outside_control_lock(action, tmp_path, monkeypatch):
    port = free_port()
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_GATE": str(gate), "AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    new_pid: int | None = None
    source = tmp_path / "voice.aivmx"
    payload = aivmx()
    source.write_bytes(payload)
    overwrite = None
    try:
        gate.mkdir(parents=True, exist_ok=True)
        (gate / "install.release").write_text("go")
        _call(port, "add", str(source), "--endpoint", f"http://127.0.0.1:{port}")
        (gate / "install.release").unlink()
        (gate / "install.started").unlink()
        overwrite = _spawn_cli(
            port,
            "add",
            str(source),
            "--endpoint",
            f"http://127.0.0.1:{port}",
            env=env,
        )
        wait_until(lambda: (gate / "install.started").exists())
        kill_tree(overwrite.pid)
        overwrite.wait(10)
        assert _journal_file().exists()
        (gate / "install.release").write_text("go")
        model_file = models_dir / f"{UID}.aivmx"
        wait_until(lambda: model_file.read_bytes() == payload)
        wait_until(lambda: UID in _engine_models(port))
        assert _journal_file().exists()
        entered = Event()
        release = Event()
        original_matches = service._file_matches
        calls = 0

        def slow_matches(*args, **kwargs):
            nonlocal calls
            calls += 1
            entered.set()
            assert release.wait(10)
            return original_matches(*args, **kwargs)

        monkeypatch.setattr(service, "_file_matches", slow_matches)
        base = Path(vars(sys)["_base_executable"]).resolve()
        original_popen = subprocess.Popen

        def fake_popen(args, **kwargs):
            return original_popen([str(base), str(SCRIPT), *args[1:]], **kwargs)

        monkeypatch.setattr(subprocess, "Popen", fake_popen)
        monkeypatch.setattr(
            runtime,
            "inspect",
            lambda *args, **kwargs: {"executable": str(base), "version": "1.3.1"},
        )
        result: dict[str, object] = {}

        def run_action() -> None:
            try:
                result["value"] = execute(replace(CONFIG, port=port), action)
            except BaseException as exc:
                result["error"] = exc

        worker = Thread(target=run_action, daemon=True)
        worker.start()
        try:
            assert entered.wait(5)
            with service._lock(service.CONTROL_DB):
                pass
            with service._lock(service.VOICES_DB):
                pass
            assert worker.is_alive()
        finally:
            release.set()
        worker.join(15)
        assert not worker.is_alive()
        assert "error" not in result, result.get("error")
        assert calls == 1
        assert not _journal_file().exists()
        value = cast(dict, result["value"])
        if action == "stop":
            assert value["state"] == "stopped"
            assert not psutil.pid_exists(pid)
        else:
            assert value["state"] == "ready"
            new_pid = cast(int, value["pid"])
            assert new_pid != pid
            assert not psutil.pid_exists(pid)
            assert psutil.pid_exists(new_pid)
    finally:
        (gate / "install.release").write_text("go")
        if overwrite is not None and overwrite.poll() is None:
            kill_tree(overwrite.pid)
            overwrite.wait(5)
        if new_pid is not None:
            kill_pid(new_pid)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        pytest.param("pid", "1", id="pid-text"),
        pytest.param("created", "вчера", id="created-text"),
        pytest.param("token", 7, id="token-number"),
        pytest.param("token", "", id="token-empty"),
        pytest.param("executable", 5, id="executable-number"),
        pytest.param("port", "10101", id="port-text"),
        pytest.param("device", 5, id="device-number"),
        pytest.param("threads", "0", id="threads-text"),
        pytest.param("log_dev", "x", id="log-dev-text"),
        pytest.param("log_ino", [], id="log-ino-list"),
    ],
)
def test_corrupt_journal_run_fields_report_integrity(tmp_path, field, bad):
    runtime.root().mkdir(parents=True)
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation("add", UID, "http://127.0.0.1:10101", run, expected="1.0.0")
    data = [asdict(entry)]
    data[0]["run"][field] = bad
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._settle_pending()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


@pytest.mark.parametrize(
    "endpoint",
    [
        pytest.param("https://127.0.0.1:10101", id="scheme"),
        pytest.param("http://example.com:10101", id="host"),
        pytest.param("http://127.0.0.1:10102", id="port"),
    ],
)
def test_corrupt_journal_endpoint_reports_integrity(tmp_path, endpoint):
    runtime.root().mkdir(parents=True)
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation("add", UID, "http://127.0.0.1:10101", run, expected="1.0.0")
    data = [asdict(entry)]
    data[0]["endpoint"] = endpoint
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._settle_pending()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


@pytest.mark.parametrize(
    ("size", "digest"),
    [
        pytest.param("10", "a" * 64, id="size-text"),
        pytest.param(-1, "a" * 64, id="size-negative"),
        pytest.param(0, "a" * 64, id="size-zero"),
        pytest.param(transport.MODEL_LIMIT + 1, "a" * 64, id="size-too-large"),
        pytest.param(True, "a" * 64, id="size-bool"),
        pytest.param(10, None, id="digest-missing"),
        pytest.param(None, "a" * 64, id="size-missing"),
        pytest.param(10, "A" * 64, id="digest-upper"),
        pytest.param(10, "a" * 63, id="digest-short"),
        pytest.param(10, 5, id="digest-number"),
        pytest.param(10, "g" * 64, id="digest-nonhex"),
    ],
)
def test_corrupt_journal_snapshot_fields_report_integrity(tmp_path, size, digest):
    runtime.root().mkdir(parents=True)
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation(
        "add",
        UID,
        "http://127.0.0.1:10101",
        run,
        baseline="1.0.0",
        expected="1.0.0",
        baseline_stat=(1, 2, 3, 4, 5),
    )
    data = [asdict(entry)]
    data[0]["size"] = size
    data[0]["digest"] = digest
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._settle_pending()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


@pytest.mark.parametrize(
    "bad",
    [
        pytest.param("x", id="text"),
        pytest.param([1, 2, 3, 4], id="short"),
        pytest.param([1, 2, 3, 4, "5"], id="non-int"),
        pytest.param([1, 2, 3, 4, True], id="bool"),
    ],
)
def test_corrupt_journal_baseline_stat_reports_integrity(tmp_path, bad):
    runtime.root().mkdir(parents=True)
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation(
        "add",
        UID,
        "http://127.0.0.1:10101",
        run,
        baseline="1.0.0",
        expected="1.0.0",
        size=10,
        digest="a" * 64,
    )
    data = [asdict(entry)]
    data[0]["baseline_stat"] = bad
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._settle_pending()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


def test_journal_baseline_stat_requires_snapshot_pair(tmp_path):
    runtime.root().mkdir(parents=True)
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation(
        "add",
        UID,
        "http://127.0.0.1:10101",
        run,
        baseline="1.0.0",
        expected="1.0.0",
        baseline_stat=(1, 2, 3, 4, 5),
    )
    _journal_file().write_text(json.dumps([asdict(entry)]), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE


@pytest.mark.parametrize("missing", ["operation_id", "size", "digest", "baseline_stat"])
def test_journal_missing_required_fields_report_integrity(tmp_path, missing):
    runtime.root().mkdir(parents=True)
    data = [asdict(_journal_operation("add"))]
    data[0].pop(missing)
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


@pytest.mark.parametrize("missing", ["size", "digest", "baseline_stat"])
def test_same_version_overwrite_requires_confirmation_data(tmp_path, missing):
    runtime.root().mkdir(parents=True)
    entry = replace(
        _journal_operation("add"),
        baseline="1.0.0",
        expected="1.0.0",
        size=10,
        digest="a" * 64,
        baseline_stat=(1, 2, 3, 4, 5),
    )
    data = [asdict(entry)]
    data[0].pop(missing)
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


@pytest.mark.parametrize("action", ["add", "update", "delete"])
@pytest.mark.parametrize("bad_uuid", ["not-a-uuid", "", UID.upper(), "{" + UID + "}"])
def test_corrupt_journal_model_uuid_reports_integrity(tmp_path, action, bad_uuid):
    runtime.root().mkdir(parents=True)
    data = [asdict(_journal_operation(action))]
    data[0]["uuid"] = bad_uuid
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


@pytest.mark.parametrize("bad_id", ["not-a-uuid", "", UID.upper()])
def test_corrupt_journal_operation_id_reports_integrity(tmp_path, bad_id):
    runtime.root().mkdir(parents=True)
    data = [asdict(_journal_operation("delete"))]
    data[0]["operation_id"] = bad_id
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


def test_journal_duplicate_operation_ids_report_integrity(tmp_path):
    runtime.root().mkdir(parents=True)
    entry = asdict(_journal_operation("delete"))
    _journal_file().write_text(json.dumps([entry, entry]), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


@pytest.mark.parametrize(
    ("action", "changes"),
    [
        ("add", {"expected": None}),
        ("add", {"expected": " \t"}),
        ("add", {"baseline": "  "}),
        (
            "add",
            {"baseline": "0.9.0", "expected": "1.0.0", "size": 10, "digest": "a" * 64},
        ),
        ("update", {"baseline": None}),
        ("update", {"expected": "1.0.0"}),
        ("update", {"size": 10}),
        ("delete", {"baseline": "1.0.0"}),
        ("delete", {"expected": "1.0.0"}),
    ],
)
def test_journal_rejects_fields_inconsistent_with_operation(tmp_path, action, changes):
    runtime.root().mkdir(parents=True)
    data = [asdict(replace(_journal_operation(action), **changes))]
    _journal_file().write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().exists()


def test_non_utf8_journal_reports_integrity(tmp_path):
    runtime.root().mkdir(parents=True)
    raw = b"\xff\xfe\x00"
    _journal_file().write_bytes(raw)
    with pytest.raises(AudioError) as error:
        service._journal_read()
    assert error.value.kind == "integrity"
    assert str(error.value) == service.JOURNAL_CORRUPT_MESSAGE
    assert _journal_file().read_bytes() == raw


def test_same_version_add_confirmation_requires_matching_snapshot(tmp_path, monkeypatch):
    snapshot = b"complete-model-bytes"
    model_file = tmp_path / "model.aivmx"
    model_file.write_bytes(snapshot)
    baseline = service._file_signature(model_file.stat())
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation(
        "add",
        UID,
        "http://127.0.0.1:10101",
        run,
        baseline="1.0.0",
        expected="1.0.0",
        size=len(snapshot),
        digest=hashlib.sha256(snapshot).hexdigest(),
        baseline_stat=baseline,
    )
    catalog = {UID: {"manifest": {"version": "1.0.0"}}}
    info: dict[str, object] = {
        "manifest": {"uuid": UID, "version": "1.0.0"},
        "file_path": str(model_file),
    }
    calls: list[str] = []

    def fake_request(url: str, **kwargs: object) -> object:
        calls.append(url)
        if url.endswith("/aivm_models"):
            return catalog
        if url.endswith("/aivm_models/" + UID):
            return info
        raise AssertionError(url)

    monkeypatch.setattr(service, "request", fake_request)
    # Старый файл уже совпадает со снимком, но подпись не изменилась — подтверждения нет.
    assert service._model_confirmed(entry) is False
    assert service._model_confirmed(replace(entry, baseline_stat=None)) is False
    model_file.write_bytes(snapshot[: len(snapshot) // 2])
    assert service._model_confirmed(entry) is False
    model_file.write_bytes(snapshot)
    os.utime(model_file, ns=(baseline[3] + 1_000_000, baseline[3] + 1_000_000))
    assert service._model_confirmed(entry) is True
    assert calls.count("http://127.0.0.1:10101/aivm_models/" + UID) >= 1
    model_file.write_bytes(b"x" * len(snapshot))
    os.utime(model_file, ns=(baseline[3] + 2_000_000, baseline[3] + 2_000_000))
    assert service._model_confirmed(entry) is False
    model_file.write_bytes(snapshot)
    os.utime(model_file, ns=(baseline[3] + 3_000_000, baseline[3] + 3_000_000))
    assert service._model_confirmed(entry) is True
    info["file_path"] = "model.aivmx"
    assert service._model_confirmed(entry) is False
    info["file_path"] = str(tmp_path / "missing.aivmx")
    assert service._model_confirmed(entry) is False
    info.pop("file_path")
    assert service._model_confirmed(entry) is False
    info["file_path"] = str(tmp_path)
    assert service._model_confirmed(entry) is False
    info["file_path"] = str(model_file)
    info["manifest"] = {"uuid": UID, "version": "0.9.0"}
    assert service._model_confirmed(entry) is False
    info["manifest"] = {"uuid": UID, "version": "1.0.0"}
    assert (
        service._model_confirmed(replace(entry, size=None, digest=None, baseline_stat=None))
        is False
    )
    calls.clear()
    assert service._model_confirmed(replace(entry, baseline=None, size=None, digest=None)) is True
    assert calls == ["http://127.0.0.1:10101/aivm_models"]
    calls.clear()
    assert (
        service._model_confirmed(replace(entry, baseline="0.9.0", size=None, digest=None)) is True
    )
    assert calls == ["http://127.0.0.1:10101/aivm_models"]

    def broken(url: str, **kwargs: object) -> object:
        if url.endswith("/aivm_models"):
            return catalog
        raise AudioError("unavailable", transport.UNREACHABLE)

    monkeypatch.setattr(service, "request", broken)
    assert service._confirmed_pending(entry) is False


def test_file_matches_rejects_oversized_file_without_reading(tmp_path, monkeypatch):
    snapshot = b"complete-model-bytes"
    model_file = tmp_path / "model.aivmx"
    model_file.write_bytes(snapshot + b"!")

    def unexpected_open(*args, **kwargs):
        raise AssertionError("Файл не должен открываться при неверном размере")

    monkeypatch.setattr(Path, "open", unexpected_open)
    assert (
        service._file_matches(
            model_file,
            len(snapshot),
            hashlib.sha256(snapshot).hexdigest(),
            (1, 2, len(snapshot), 3, 4),
        )
        is False
    )


def test_file_matches_reads_only_expected_size_and_rejects_growth(tmp_path, monkeypatch):
    snapshot = b"complete-model-bytes"
    model_file = tmp_path / "model.aivmx"
    model_file.write_bytes(snapshot)
    original_open = Path.open
    appended = False
    read_sizes: list[int] = []

    class GrowingStream:
        def __init__(self, inner):
            self.inner = inner

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            self.inner.close()
            return False

        def read(self, amount=-1):
            nonlocal appended
            read_sizes.append(amount)
            if not appended:
                appended = True
                with original_open(model_file, "ab") as extra:
                    extra.write(b"!")
            return self.inner.read(amount)

    def growing_open(self, mode="r", *args, **kwargs):
        inner = original_open(self, mode, *args, **kwargs)
        if self == model_file and mode == "rb":
            return GrowingStream(inner)
        return inner

    monkeypatch.setattr(Path, "open", growing_open)
    assert (
        service._file_matches(
            model_file,
            len(snapshot),
            hashlib.sha256(snapshot).hexdigest(),
            (1, 2, len(snapshot), 3, 4),
        )
        is False
    )
    assert appended
    assert read_sizes
    assert all(0 < amount <= len(snapshot) for amount in read_sizes)
    assert model_file.stat().st_size == len(snapshot) + 1


def test_file_confirmation_timeout_keeps_pending_journal(tmp_path, monkeypatch):
    runtime.root().mkdir(parents=True)
    old = b"old-model-bytes"
    snapshot = b"complete-model-bytes"
    model_file = tmp_path / "model.aivmx"
    model_file.write_bytes(old)
    baseline = service._file_signature(model_file.stat())
    model_file.write_bytes(snapshot)
    os.utime(model_file, ns=(baseline[3] + 1_000_000, baseline[3] + 1_000_000))
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation(
        "add",
        UID,
        "http://127.0.0.1:10101",
        run,
        baseline="1.0.0",
        expected="1.0.0",
        size=len(snapshot),
        digest=hashlib.sha256(snapshot).hexdigest(),
        baseline_stat=baseline,
    )
    catalog = {UID: {"manifest": {"version": "1.0.0"}}}
    info: dict[str, object] = {
        "manifest": {"uuid": UID, "version": "1.0.0"},
        "file_path": str(model_file),
    }

    def fake_request(url: str, **kwargs: object) -> object:
        if url.endswith("/aivm_models"):
            return catalog
        if url.endswith("/aivm_models/" + UID):
            return info
        raise AssertionError(url)

    monkeypatch.setattr(service, "request", fake_request)
    monkeypatch.setattr(service, "_entry_alive", lambda _entry: True)
    monkeypatch.setattr(service, "FILE_CONFIRM_TIMEOUT", 0.0)
    service._journal_save([entry])
    original = service._file_matches
    calls = 0

    def counting(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "_file_matches", counting)
    service._preflight_pending()
    assert calls == 1
    assert service._journal_read() == [entry]
    with pytest.raises(AudioError) as error:
        service._ensure_no_pending()
    assert error.value.kind == "busy"
    assert calls == 1
    assert service._journal_read() == [entry]


def test_pending_delete_and_dead_process_journal_recovery(tmp_path, monkeypatch):
    runtime.root().mkdir(parents=True)
    run = service.Running(
        424242,
        1.0,
        "no-such-engine-token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    entry = service.ModelOperation("delete", UID, "http://127.0.0.1:10101", run)
    request = Mock(side_effect=AssertionError("API не должен запрашиваться у мёртвого процесса"))
    monkeypatch.setattr(service, "request", request)
    service._journal_save([entry])
    assert service._settle_pending() == []
    assert not _journal_file().exists()
    alive = replace(entry, run=replace(run, token="live-token"))
    service._journal_save([alive])
    monkeypatch.setattr(service, "_entry_alive", lambda _entry: True)
    request = Mock(return_value={UID: {"manifest": {"version": "1.0.0"}}})
    monkeypatch.setattr(service, "request", request)
    assert service._settle_pending() == [alive]
    assert _journal_file().exists()
    request.return_value = {}
    assert service._settle_pending() == []
    assert not _journal_file().exists()


def test_cli_crash_before_model_request_requires_safe_recovery(tmp_path):
    port = free_port()
    pause = tmp_path / "pause"
    env = {"AUDIO_CLI_PAUSE_BEFORE_MODEL_REQUEST": str(pause)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    endpoint = f"http://127.0.0.1:{port}"
    add = _spawn_cli(port, "add", str(source), "--endpoint", endpoint, env=env)
    try:
        wait_until(lambda: (pause / "model.waiting").exists())
        assert _engine_models(port) == {}
        entries = _journal_entries()
        assert len(entries) == 1
        operation_id = entries[0]["operation_id"]
        kill_tree(add.pid)
        add.wait(10)
        assert _journal_file().exists()
        for action in ("stop", "restart"):
            blocked = _call(port, action, code=4, env=env)
            assert blocked["error"]["kind"] == "busy"
            assert "audio pending" in blocked["error"]["message"]
            assert psutil.pid_exists(pid)
        blocked = _call(port, "delete", UID, code=4, env=env)
        assert blocked["error"]["kind"] == "busy"
        diagnosis = _call(port, "pending")
        assert diagnosis["journal"] == str(_journal_file())
        assert diagnosis["operations"] == [
            {
                "operation_id": operation_id,
                "action": "add",
                "uuid": UID,
                "endpoint": endpoint,
                "pid": pid,
                "process_alive": True,
                "completion_confirmed": False,
            }
        ]
        recovered = _call(port, "recover")
        assert recovered["recovered"] == []
        assert recovered["operations"] == diagnosis["operations"]
        assert _journal_file().exists()
        assert _engine_models(port) == {}
        kill_pid(pid)
        assert not psutil.pid_exists(pid)
        diagnosis = _call(port, "pending")
        assert diagnosis["operations"][0]["process_alive"] is False
        recovered = _call(port, "recover")
        assert recovered["recovered"] == [operation_id]
        assert recovered["operations"] == []
        assert not _journal_file().exists()
        assert _call(port, "stop", env=env)["state"] == "stopped"
    finally:
        (pause / "model.release").write_text("go")
        if add.poll() is None:
            kill_tree(add.pid)
            add.wait(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_recover_pending_removes_only_confirmed_operation(tmp_path, monkeypatch):
    runtime.root().mkdir(parents=True)
    confirmed = replace(_journal_operation("delete"), operation_id=str(uuid4()))
    unconfirmed = replace(_journal_operation("update"), operation_id=str(uuid4()))
    monkeypatch.setattr(service, "_entry_alive", lambda _entry: True)
    monkeypatch.setattr(service, "_confirmed_pending", lambda entry, **kwargs: entry == confirmed)
    service._journal_save([confirmed, unconfirmed])
    report = service._recover_pending()
    assert report["recovered"] == [confirmed.operation_id]
    assert report["operations"] == [
        {
            "operation_id": unconfirmed.operation_id,
            "action": "update",
            "uuid": UID,
            "endpoint": "http://127.0.0.1:10101",
            "pid": os.getpid(),
            "process_alive": True,
            "completion_confirmed": False,
        }
    ]
    assert service._journal_read() == [unconfirmed]


def test_stale_confirmation_does_not_delete_new_identical_operation(tmp_path, monkeypatch):
    runtime.root().mkdir(parents=True)
    run = service.Running(
        os.getpid(),
        1.0,
        "token",
        str(Path(sys.executable).resolve()),
        10101,
        "cpu",
        0,
    )
    old = service.ModelOperation("delete", UID, "http://127.0.0.1:10101", run)
    new = replace(old, operation_id=str(uuid4()))
    confirmed = Event()
    release = Event()

    def gated_confirmation(entry, **kwargs):
        assert entry == old
        confirmed.set()
        assert release.wait(10)
        return True

    monkeypatch.setattr(service, "_entry_alive", lambda _entry: True)
    monkeypatch.setattr(service, "_confirmed_pending", gated_confirmation)
    service._journal_save([old])
    result: dict[str, object] = {}

    def preflight() -> None:
        try:
            service._preflight_pending()
        except BaseException as exc:
            result["error"] = exc

    worker = Thread(target=preflight, daemon=True)
    worker.start()
    try:
        assert confirmed.wait(5)
        service._journal_save([new])
        release.set()
    finally:
        release.set()
    worker.join(5)
    assert not worker.is_alive()
    assert "error" not in result, result.get("error")
    assert _journal_file().exists()
    assert service._journal_read() == [new]
    service._journal_forget(old)
    assert service._journal_read() == [new]


def test_dead_engine_clears_pending_journal_on_stop(tmp_path):
    port = free_port()
    gate = tmp_path / "gate"
    env = {"AUDIO_SERVER_GATE": str(gate)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    add = _spawn_cli(port, "add", str(source), env=env)
    try:
        wait_until(lambda: (gate / "install.started").exists())
        entries = _journal_entries()
        assert [(item["action"], item["uuid"], item["expected"]) for item in entries] == [
            ("add", UID, "1.0.0")
        ]
        kill_tree(add.pid)
        add.wait(10)
        kill_pid(pid)
        assert not psutil.pid_exists(pid)
        stopped = _call(port, "stop")
        assert stopped["state"] == "stopped"
        assert not _journal_file().exists()
    finally:
        (gate / "install.release").write_text("go")
        if add.poll() is None:
            kill_tree(add.pid)
            add.wait(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_pre_mutation_failures_do_not_leave_journal(tmp_path, monkeypatch):
    port = free_port()
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    endpoint = f"http://127.0.0.1:{port}"
    config = replace(CONFIG, port=port)
    try:
        _call(port, "add", str(source), "--endpoint", endpoint)
        assert not _journal_file().exists()
        original_installed = models.installed

        def broken_installed(_endpoint, *, cancel=None):
            raise AudioError("unavailable", "Сбой списка моделей")

        monkeypatch.setattr(models, "installed", broken_installed)
        with pytest.raises(AudioError) as error:
            execute(config, "add", str(source))
        assert error.value.kind == "unavailable"
        assert not _journal_file().exists()
        assert psutil.pid_exists(pid)
        monkeypatch.setattr(models, "installed", original_installed)
        original_request = models.request

        def broken_info(url, method="GET", **kwargs):
            if url.endswith(f"/aivm_models/{UID}"):
                raise AudioError("unavailable", "Сбой сведений о модели")
            return original_request(url, method, **kwargs)

        monkeypatch.setattr(models, "request", broken_info)
        for action in ("update", "delete"):
            with pytest.raises(AudioError) as error:
                execute(config, action, UID)
            assert error.value.kind == "unavailable"
            assert not _journal_file().exists()
            assert psutil.pid_exists(pid)
        monkeypatch.setattr(models, "request", original_request)
        assert _call(port, "stop")["state"] == "stopped"
        assert not psutil.pid_exists(pid)
    finally:
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_mutation_transport_failures_clear_or_keep_journal(tmp_path, monkeypatch):
    port = free_port()
    models_dir = tmp_path / "models"
    env = {"AUDIO_SERVER_MODEL_DIR": str(models_dir)}
    started = _call(port, "start", env=env)
    pid = started["pid"]
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    endpoint = f"http://127.0.0.1:{port}"
    config = replace(CONFIG, port=port)
    try:
        _call(port, "add", str(source), "--endpoint", endpoint)
        assert not _journal_file().exists()
        original_request = models.request

        def http_error(url, method="GET", **kwargs):
            if method == "POST" and url.endswith("/update"):
                raise AudioError("http", "Движок отклонил обновление модели (HTTP 500)")
            return original_request(url, method, **kwargs)

        monkeypatch.setattr(models, "request", http_error)
        with pytest.raises(AudioError) as error:
            execute(config, "update", UID)
        assert error.value.kind == "http"
        assert not _journal_file().exists()
        assert psutil.pid_exists(pid)

        def connection_refused(url, method="GET", **kwargs):
            if method == "POST" and url.endswith("/update"):
                try:
                    raise ConnectionRefusedError("соединение отклонено")
                except ConnectionRefusedError as cause:
                    raise AudioError("unavailable", transport.UNREACHABLE) from cause
            return original_request(url, method, **kwargs)

        monkeypatch.setattr(models, "request", connection_refused)
        with pytest.raises(AudioError) as error:
            execute(config, "update", UID)
        assert error.value.kind == "unavailable"
        assert not _journal_file().exists()
        assert psutil.pid_exists(pid)

        def silent_success(url, method="GET", **kwargs):
            if method == "POST" and url.endswith("/update"):
                return None
            return original_request(url, method, **kwargs)

        monkeypatch.setattr(models, "request", silent_success)
        with pytest.raises(AudioError) as error:
            execute(config, "update", UID)
        assert error.value.kind == "model"
        assert not _journal_file().exists()
        assert psutil.pid_exists(pid)

        def network_break(url, method="GET", **kwargs):
            if method == "POST" and url.endswith("/update"):
                started = kwargs.get("on_start")
                if started is not None:
                    started()
                raise AudioError("unavailable", transport.UNREACHABLE)
            return original_request(url, method, **kwargs)

        monkeypatch.setattr(models, "request", network_break)
        with pytest.raises(AudioError) as error:
            execute(config, "update", UID)
        assert error.value.kind == "unavailable"
        entries = _journal_entries()
        assert [(item["action"], item["uuid"], item["baseline"]) for item in entries] == [
            ("update", UID, "1.0.0")
        ]
        assert psutil.pid_exists(pid)
        for action in ("stop", "restart"):
            contended = _call(port, action, code=4)
            assert contended["error"]["kind"] == "busy"
            assert psutil.pid_exists(pid)
            assert _journal_file().exists()
        kill_pid(pid)
        assert not psutil.pid_exists(pid)
        assert _call(port, "stop")["state"] == "stopped"
        assert not _journal_file().exists()
    finally:
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")


def test_cancelled_add_before_upload_clears_pending_journal(tmp_path, monkeypatch):
    runtime.root().mkdir(parents=True)
    endpoint = "http://127.0.0.1:10101"
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    cancel = Event()
    _cancel_on_journal_save(monkeypatch, cancel)
    upload = Mock(side_effect=AssertionError("Файл не должен передаваться"))
    monkeypatch.setattr(models, "upload", upload)
    monkeypatch.setattr(models, "installed", lambda endpoint, *, cancel=None: {})
    monkeypatch.setattr(service, "_model_state", lambda *args, **kwargs: {})
    run = _owned_run()

    def notify(_):
        return None

    source_text = str(source)
    prepared = (source, {"uuid": UID, "version": "1.0.0"}, source_text)

    def profile():
        return {}

    with pytest.raises(AudioError) as error:
        service._guarded_add(
            run,
            source_text,
            notify,
            endpoint,
            prepared,
            profile,
            1.0,
            cancel=cancel,
        )
    assert error.value.kind == "closed"
    assert not _journal_file().exists()
    assert service._journal_read() == []
    upload.assert_not_called()


@pytest.mark.parametrize("action", ["update", "delete"])
def test_cancelled_mutation_before_request_clears_pending_journal(tmp_path, monkeypatch, action):
    runtime.root().mkdir(parents=True)
    endpoint = "http://127.0.0.1:10101"
    cancel = Event()
    _cancel_on_journal_save(monkeypatch, cancel)
    calls = []

    def fake_request(url, method="GET", **kwargs):
        calls.append((method, url))
        return make_entry(UID, "1.0.0")

    monkeypatch.setattr(models, "request", fake_request)
    run = _owned_run()

    def notify(_):
        return None

    with pytest.raises(AudioError) as error:
        service._guarded_mutation(
            run,
            action,
            UID,
            notify,
            endpoint,
            cancel=cancel,
        )
    assert error.value.kind == "closed"
    assert len(calls) == (2 if action == "update" else 1)
    assert calls == [("GET", f"{endpoint}/aivm_models/{UID}")] * len(calls)
    assert not _journal_file().exists()
    assert service._journal_read() == []


@pytest.mark.parametrize("action", ["add", "update", "delete"])
def test_cancel_during_started_mutation_keeps_pending_journal(tmp_path, monkeypatch, action):
    runtime.root().mkdir(parents=True)
    endpoint = "http://127.0.0.1:10101"
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    cancel = Event()
    monkeypatch.setattr(service, "_confirmed_pending", lambda *args, **kwargs: False)
    monkeypatch.setattr(models, "installed", lambda endpoint, *, cancel=None: {})
    monkeypatch.setattr(service, "_model_state", lambda *args, **kwargs: {})

    def fake_request(url, method="GET", **kwargs):
        if method == "GET":
            return make_entry(UID, "1.0.0")
        started = kwargs.get("on_start")
        if started is not None:
            started()
        cancel.set()
        raise AudioError("closed", service.CANCELLED_MESSAGE)

    def fake_upload(*args, **kwargs):
        started = kwargs.get("on_start")
        if started is not None:
            started()
        cancel.set()
        raise AudioError("closed", service.CANCELLED_MESSAGE)

    monkeypatch.setattr(models, "request", fake_request)
    monkeypatch.setattr(models, "upload", fake_upload)
    run = _owned_run()

    def notify(_):
        return None

    if action == "add":
        source_text = str(source)
        prepared = (source, {"uuid": UID, "version": "1.0.0"}, source_text)

        def profile():
            return {}

        def operation():
            return service._guarded_add(
                run, source_text, notify, endpoint, prepared, profile, 1.0, cancel=cancel
            )

    else:

        def operation():
            return service._guarded_mutation(run, action, UID, notify, endpoint, cancel=cancel)

    with pytest.raises(AudioError) as error:
        operation()
    assert error.value.kind == "closed"
    assert [(entry.action, entry.uuid) for entry in service._journal_read()] == [(action, UID)]
    assert _journal_file().exists()


def test_hub_read_passes_cancel_to_catalog(config, monkeypatch):
    cancel = Event()
    catalog = Mock(return_value={"uuid": UID})
    monkeypatch.setattr(models, "catalog", catalog)
    assert service._execute_unlocked(config, "hub", models.HUB + UID, cancel) == {"uuid": UID}
    catalog.assert_called_once_with(models.HUB + UID, cancel=cancel)


def test_run_voice_passes_cancel_to_canonical_endpoint(config, monkeypatch):
    cancel = Event()
    canonical = Mock(return_value="http://127.0.0.1:10101")
    manage = Mock(return_value={"models": []})
    monkeypatch.setattr(service, "canonical_endpoint", canonical)
    monkeypatch.setattr(service, "probe", Mock(return_value={"state": "ready"}))
    monkeypatch.setattr(models, "manage", manage)
    assert service._run_voice(
        config,
        "list",
        "",
        lambda _: None,
        "http://localhost:10101",
        cancel=cancel,
    ) == {"models": []}
    canonical.assert_called_once_with("http://localhost:10101", cancel=cancel)


def test_independent_external_mutation_does_not_block_local_lifecycle(tmp_path, monkeypatch):
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    monkeypatch.setenv("AUDIO_SERVER_GATE", str(gate))
    monkeypatch.setenv("AUDIO_SERVER_MODEL_DIR", str(models_dir))
    port = free_port()
    started = _call(port, "start")
    pid = started["pid"]
    with Server(0) as external_server:
        thread = Thread(target=external_server.serve_forever, daemon=True)
        thread.start()
        source = tmp_path / "voice.aivmx"
        source.write_bytes(aivmx())
        add = _spawn_cli(
            port,
            "add",
            str(source),
            "--endpoint",
            f"http://127.0.0.1:{external_server.server_port}",
        )
        try:
            wait_until(lambda: (gate / "install.started").exists())
            before = time.monotonic()
            stopped = _call(port, "stop")
            elapsed = time.monotonic() - before
            assert stopped["state"] == "stopped"
            assert elapsed < 3.0
            assert not psutil.pid_exists(pid)
            assert add.poll() is None
            restarted = _call(port, "restart")
            assert restarted["pid"] != pid
            assert psutil.pid_exists(restarted["pid"])
            assert add.poll() is None
            (gate / "install.release").write_text("go")
            out, err = add.communicate(timeout=30)
            assert add.returncode == 0, (out, err)
            assert json.loads(out)["installed"] == [UID]
            assert UID in external_server.models
        finally:
            (gate / "install.release").write_text("go")
            if add.poll() is None:
                add.kill()
                add.wait(5)
            kill_pid(pid)
            execute(replace(CONFIG, port=port), "stop")
            external_server.shutdown()
            thread.join()


def test_external_mutation_reserves_loopback_port_against_start(tmp_path, monkeypatch):
    port = free_port()
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    config = replace(CONFIG, endpoint=f"http://127.0.0.1:{port}", port=port)
    paused = Event()
    release = Event()
    original_probe = service.probe

    def slow_probe(endpoint, timeout, *, deadline=None, cancel=None):
        paused.set()
        assert release.wait(10)
        return original_probe(endpoint, timeout, deadline=deadline, cancel=cancel)

    monkeypatch.setattr(service, "probe", slow_probe)
    result: dict[str, object] = {}

    def run_add() -> None:
        try:
            result["value"] = execute(config, "add", str(source))
        except BaseException as exc:
            result["error"] = exc

    worker = Thread(target=run_add, daemon=True)
    worker.start()
    try:
        assert paused.wait(5)
        assert service._port_reserved(port)
        contested = _call(port, "start", code=4)
        assert contested["error"]["kind"] == "busy"
        assert "Порт зарезервирован" in contested["error"]["message"]
        assert not service.state().exists()
        assert not _journal_file().exists()
    finally:
        release.set()
    worker.join(15)
    assert not worker.is_alive()
    assert isinstance(result.get("error"), AudioError)
    assert cast(AudioError, result["error"]).kind == "unavailable"
    assert not service._port_reserved(port)
    assert (runtime.root() / f"{service.PORT_RESERVATION_PREFIX}{port}.sqlite").exists()
    assert not service.state().exists()


def test_stale_port_reservation_lock_is_released_without_owner(tmp_path):
    port = free_port()
    script = (
        "import sys, time\n"
        "from anki_toolkit.audio import service\n"
        "service._reserve_port(int(sys.argv[1]))\n"
        "print('reserved', flush=True)\n"
        "time.sleep(60)\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", script, str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "reserved"
        assert service._port_reserved(port)
        assert _call(port, "start", code=4)["error"]["kind"] == "busy"
    finally:
        kill_tree(child.pid)
        child.wait(10)
    wait_until(lambda: not service._port_reserved(port))
    assert (runtime.root() / f"{service.PORT_RESERVATION_PREFIX}{port}.sqlite").exists()


class IPv6Server(Server):
    address_family = socket.AF_INET6

    def __init__(self, port: int):
        HTTPServer.__init__(self, ("::1", port), StandHandler)
        self.models = {}
        self.files = {}
        self.requests = []
        gate = os.environ.get("AUDIO_SERVER_GATE")
        model_dir = os.environ.get("AUDIO_SERVER_MODEL_DIR")
        self.gate_dir = Path(gate) if gate else None
        self.model_dir = Path(model_dir) if model_dir else None


def free_dual_port() -> int:
    if not socket.has_ipv6:
        pytest.skip("IPv6 недоступен в этой среде")
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ipv4:
            ipv4.bind(("127.0.0.1", 0))
            port = int(ipv4.getsockname()[1])
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as ipv6:
                    ipv6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    ipv6.bind(("::1", port))
            except OSError:
                continue
            return port
    pytest.skip("Нет свободного порта для IPv4 и IPv6 loopback")


def test_localhost_ipv6_external_mutation_does_not_block_local_stop(tmp_path, monkeypatch):
    port = free_dual_port()
    started = _call(port, "start")
    pid = started["pid"]
    gate = tmp_path / "gate"
    models_dir = tmp_path / "models"
    server = None
    thread = None
    worker = None
    try:
        monkeypatch.setenv("AUDIO_SERVER_GATE", str(gate))
        monkeypatch.setenv("AUDIO_SERVER_MODEL_DIR", str(models_dir))
        try:
            server = IPv6Server(port)
        except OSError:
            pytest.skip("IPv6 loopback ::1 недоступен в этой среде")
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        real_getaddrinfo = socket.getaddrinfo

        def ipv6_first(host, port, family=0, type=0, proto=0, flags=0):
            infos = real_getaddrinfo(host, port, family, type, proto, flags)
            if isinstance(host, str) and host.lower() == "localhost":
                infos = sorted(infos, key=lambda info: info[0] != socket.AF_INET6)
            return infos

        monkeypatch.setattr(socket, "getaddrinfo", ipv6_first)
        source = tmp_path / "voice.aivmx"
        source.write_bytes(aivmx())
        config = replace(CONFIG, endpoint=f"http://localhost:{port}", port=port)
        result: dict[str, object] = {}

        def run_add() -> None:
            try:
                result["value"] = execute(config, "add", str(source))
            except BaseException as exc:
                result["error"] = exc

        worker = Thread(target=run_add, daemon=True)
        worker.start()
        wait_until(lambda: (gate / "install.started").exists())
        before = time.monotonic()
        stopped = _call(port, "stop")
        elapsed = time.monotonic() - before
        assert stopped["state"] == "stopped"
        assert elapsed < 3.0
        assert not psutil.pid_exists(pid)
        assert worker.is_alive()
        assert not _journal_file().exists()
        (gate / "install.release").write_text("go")
        worker.join(15)
        assert not worker.is_alive()
        assert "error" not in result, result.get("error")
        assert cast(dict, result["value"])["installed"] == [UID]
        assert UID in server.models
        assert parse_aivmx((models_dir / f"{UID}.aivmx").read_bytes())[:2] == (UID, "1.0.0")
        assert not _journal_file().exists()
    finally:
        (gate / "install.release").write_text("go")
        if worker is not None:
            worker.join(5)
        kill_pid(pid)
        execute(replace(CONFIG, port=port), "stop")
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(5)


def test_slow_model_download_does_not_hold_voice_or_control_locks(external, tmp_path, monkeypatch):
    started = Event()
    release = Event()
    original_prepare = models.prepare

    @contextmanager
    def slow_prepare(source, notify, **kwargs):
        started.set()
        assert release.wait(5)
        with original_prepare(source, notify, **kwargs) as prepared:
            yield prepared

    monkeypatch.setattr(models, "prepare", slow_prepare)
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    result: dict[str, object] = {}

    def run_add() -> None:
        try:
            result["value"] = execute(external, "add", str(source))
        except BaseException as exc:
            result["error"] = exc

    worker = Thread(target=run_add, daemon=True)
    worker.start()
    try:
        assert started.wait(2)
        before = time.monotonic()
        assert execute(external, "list") == {"models": []}
        assert time.monotonic() - before < 1.5
        with service._lock(service.CONTROL_DB):
            pass
        release.set()
        worker.join(10)
        assert "error" not in result, result.get("error")
        value = cast(dict, result["value"])
        assert value["source"] == str(source)
        assert value["installed"] == [UID]
        assert UID in external_server(external).models
    finally:
        release.set()
        worker.join(5)


def test_ownership_does_not_include_other_loopback_hosts(config):
    run = service.Running(
        0,
        0.0,
        "token",
        str(Path(sys.executable).resolve()),
        config.port,
        "cpu",
        0,
    )
    assert service._endpoint_is_own(f"http://127.0.0.1:{config.port}", run)
    assert service._endpoint_is_own(f"http://localhost:{config.port}", run)
    assert service._endpoint_is_own(f"http://[::ffff:127.0.0.1]:{config.port}", run)
    assert service._endpoint_is_own(f"http://[::ffff:7f00:1]:{config.port}", run)
    assert service._endpoint_peer(f"http://[::ffff:7f00:1]:{config.port}") == (
        "127.0.0.1",
        config.port,
    )
    assert not service._endpoint_is_own(f"http://127.0.0.2:{config.port}", run)
    assert not service._endpoint_is_own(f"http://[::ffff:127.0.0.2]:{config.port}", run)
    assert not service._endpoint_is_own(f"http://[::1]:{config.port}", run)


def test_pending_model_operation_has_concrete_reason(monkeypatch):
    monkeypatch.setattr(service, "_settle_pending", lambda **kwargs: True)
    with pytest.raises(AudioError) as error:
        service._ensure_no_pending()
    assert error.value.kind == "busy"
    assert error.value.reason == "audioPendingModel"


def test_required_baseline_stat_propagates_cancellation(monkeypatch):
    cancel = Event()
    cancel.set()

    def request(url, **kwargs):
        assert kwargs.get("cancel") is cancel
        raise AudioError("closed", transport.CANCELLED_MESSAGE)

    monkeypatch.setattr(service, "request", request)
    with pytest.raises(AudioError) as error:
        service._required_baseline_stat("http://127.0.0.1:10101", UID, "1.0.0", cancel=cancel)
    assert error.value.kind == "closed"


def test_dispatch_endpoint_voice_passes_cancel_to_peer(config, monkeypatch):
    cancel = Event()
    seen = []

    def peer(endpoint, *, cancel=None):
        seen.append(cancel)
        return None

    monkeypatch.setattr(service, "_endpoint_peer", peer)
    monkeypatch.setattr(service, "_run_voice", lambda *args, **kwargs: {"ok": True})
    dispatch = replace(config, endpoint="http://127.0.0.1:1")
    result = service._dispatch_endpoint_voice(
        dispatch,
        dispatch.endpoint,
        "update",
        UID,
        lambda _: None,
        None,
        cancel=cancel,
    )
    assert result == {"ok": True}
    assert seen == [cancel]


def test_voice_lock_passes_cancel_to_peer(config, monkeypatch):
    cancel = Event()
    seen = []

    def peer(endpoint, *, cancel=None):
        seen.append(cancel)
        return None

    monkeypatch.setattr(service, "_endpoint_peer", peer)
    monkeypatch.setattr(service, "_dispatch_voice", lambda *args, **kwargs: {"ok": True})
    result = service._voices_locked(
        replace(config, endpoint="http://127.0.0.1:1"),
        "update",
        UID,
        lambda _: None,
        None,
        None,
        cancel=cancel,
    )
    assert result == {"ok": True}
    assert seen == [cancel]


def test_prepared_local_source_is_snapshotted_before_lock_wait(external, tmp_path, monkeypatch):
    source = tmp_path / "voice.aivmx"
    original = aivmx(content=b"payload")
    source.write_bytes(original)
    prepared = Event()
    original_prepare = models.prepare

    @contextmanager
    def observing_prepare(value, notify, **kwargs):
        with original_prepare(value, notify, **kwargs) as item:
            prepared.set()
            yield item

    monkeypatch.setattr(models, "prepare", observing_prepare)
    monkeypatch.setattr(service, "LOCK_TIMEOUT", 10.0)
    result: dict[str, object] = {}

    def run_add() -> None:
        try:
            result["value"] = execute(external, "add", str(source))
        except BaseException as exc:
            result["error"] = exc

    with service._lock(service.VOICES_DB):
        worker = Thread(target=run_add, daemon=True)
        worker.start()
        assert prepared.wait(2)
        source.write_bytes(aivmx(content=b"replaced"))
    worker.join(10)
    assert not worker.is_alive()
    assert "error" not in result, result.get("error")
    uploaded = external_server(external).files[UID]
    assert original in uploaded
    assert b"replaced" not in uploaded


def test_snapshot_hashing_does_not_hold_locks(external, tmp_path, monkeypatch):
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    started = Event()
    release = Event()
    original = service._snapshot_confirmation

    def slow_snapshot(path, cancel=None):
        started.set()
        assert release.wait(10)
        return original(path, cancel)

    monkeypatch.setattr(service, "_snapshot_confirmation", slow_snapshot)
    result: dict[str, object] = {}

    def run_add() -> None:
        try:
            result["value"] = execute(external, "add", str(source))
        except BaseException as exc:
            result["error"] = exc

    worker = Thread(target=run_add, daemon=True)
    worker.start()
    try:
        assert started.wait(5)
        with service._lock(service.CONTROL_DB):
            pass
        with service._lock(service.VOICES_DB):
            pass
        before = time.monotonic()
        stopped = execute(replace(CONFIG, port=free_port()), "stop")
        assert stopped["state"] == "stopped"
        assert time.monotonic() - before < 1.0
        assert worker.is_alive()
    finally:
        release.set()
    worker.join(15)
    assert not worker.is_alive()
    assert "error" not in result, result.get("error")
    assert cast(dict, result["value"])["installed"] == [UID]
    assert UID in external_server(external).models


def _json_route(data: object, status: int = 200):
    def route(handler):
        LabHandler.send_json(handler, status, data)

    return route


def test_https_proxy_with_credentials_is_rejected_before_connect(monkeypatch):
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "https://user:secret@127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    with pytest.raises(AudioError) as error:
        transport.request("https://example.org/model", public=True, timeout=1)
    assert error.value.kind == "proxy"
    assert "HTTPS-прокси" in str(error.value)
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:9")
    with pytest.raises(AudioError) as error:
        transport.request("https://example.org/model", public=True, timeout=1)
    assert error.value.kind == "unavailable"


def test_transport_public_redirect_skips_intermediate_body(trusted_tls):
    def redirect_with_body(handler):
        LabHandler.send_response(handler, 302)
        LabHandler.send_header(handler, "Location", "/target")
        LabHandler.send_header(handler, "Content-Length", "10000000")
        LabHandler.send_header(handler, "Connection", "close")
        LabHandler.end_headers(handler)
        try:
            handler.wfile.write(b"x")
            handler.wfile.flush()
            for _ in range(40):
                handler.lab.sleep(0.05)
                handler.wfile.write(b"y")
                handler.wfile.flush()
        except OSError:
            handler.lab.disconnected.set()

    routes = {
        "/target": lambda h: LabHandler.send_json(h, 200, {"ok": True}),
        "/redirect": redirect_with_body,
    }
    with LabServer(routes, tls=True) as lab:
        base = f"https://127.0.0.1:{lab.port}"
        before = time.monotonic()
        result = transport.request(base + "/redirect", timeout=1.0, public=True)
        assert result == {"ok": True}
        assert time.monotonic() - before < 0.8


def test_transport_rejects_api_redirect_loop_and_http_downgrade(trusted_tls):
    routes = {
        "/target": lambda h: LabHandler.send_json(h, 200, {"ok": True}),
        "/api": lambda h: LabHandler.send(h, 302, b"", {"Location": "/target"}),
        "/loop": lambda h: LabHandler.send(h, 302, b"", {"Location": "/loop"}),
        "/downgrade": lambda h: LabHandler.send(
            h, 302, b"", {"Location": "http://127.0.0.1:1/target"}
        ),
    }
    with LabServer(routes, tls=True) as lab:
        base = f"https://127.0.0.1:{lab.port}"
        with pytest.raises(AudioError) as error:
            transport.request(base + "/api", timeout=1.0, public=False)
        assert error.value.kind == "redirect"
        with pytest.raises(AudioError) as error:
            transport.request(base + "/loop", timeout=1.0, public=True)
        assert error.value.kind == "redirect"
        with pytest.raises(AudioError) as error:
            transport.request(base + "/downgrade", timeout=1.0, public=True)
        assert error.value.kind == "redirect"


def test_public_transport_errors_keep_source_reasons(lab, trusted_tls, tmp_path):
    lab.routes = {
        "/missing": lambda h: LabHandler.send(h, 404, b""),
        "/broken": lambda h: LabHandler.send(h, 500, b""),
    }
    base = f"http://127.0.0.1:{lab.port}"
    cases = [
        ("hub", "/missing", "audioCatalogMissing"),
        ("hub", "/broken", "audioHubHttp"),
        ("download", "/missing", "audioDownloadHttp"),
        ("download", "/broken", "audioDownloadHttp"),
    ]
    for operation, route, reason in cases:
        with pytest.raises(AudioError) as error:
            transport.request(base + route, public=True, operation=operation, timeout=1)
        assert error.value.kind == "http"
        assert error.value.reason == reason
    with pytest.raises(AudioError) as error:
        transport.request(base + "/missing", public=False, operation="list", timeout=1)
    assert error.value.reason is None
    port = free_port()
    with pytest.raises(AudioError) as error:
        transport.request(f"http://127.0.0.1:{port}/", public=True, operation="hub", timeout=1)
    assert error.value.kind == "unavailable"
    assert error.value.reason == "audioHubUnavailable"
    with (
        LabServer({"/missing": lambda h: LabHandler.send(h, 404, b"")}, tls=True) as lab_tls,
        pytest.raises(AudioError) as error,
    ):
        transport.download(
            f"https://127.0.0.1:{lab_tls.port}/missing", tmp_path / "missing", Mock()
        )
    assert error.value.kind == "http"
    assert error.value.reason == "audioDownloadHttp"
    port = free_port()
    with pytest.raises(AudioError) as error:
        transport.download(f"https://127.0.0.1:{port}/model", tmp_path / "offline", Mock())
    assert error.value.kind == "unavailable"
    assert error.value.reason == "audioDownloadUnavailable"


def test_public_transport_enriches_lookup_and_invalid_json_reasons(
    lab, trusted_tls, monkeypatch, tmp_path
):
    lab.routes = {
        "/invalid": lambda h: LabHandler.send(
            h, 200, b"not json", {"Content-Type": "application/json"}
        )
    }
    base = f"http://127.0.0.1:{lab.port}"
    with pytest.raises(AudioError) as error:
        transport.request(base + "/invalid", public=True, operation="hub", timeout=1)
    assert error.value.kind == "incompatible"
    assert error.value.reason == "audioCatalogInvalid"
    with pytest.raises(AudioError) as error:
        transport.request(base + "/invalid", public=False, operation="list", timeout=1)
    assert error.value.reason is None

    def fail_lookup(host, port, state):
        raise OSError("DNS lookup failed")

    monkeypatch.setattr(transport, "_resolve_addresses", fail_lookup)
    with pytest.raises(AudioError) as error:
        transport.request(
            "https://hub.aivis-project.com/aivm-models/" + UID,
            public=True,
            operation="hub",
            timeout=1,
        )
    assert error.value.kind == "unavailable"
    assert error.value.reason == "audioHubUnavailable"
    with pytest.raises(AudioError) as error:
        transport.request(
            "https://127.0.0.1/aivm_models", public=False, operation="list", timeout=1
        )
    assert error.value.reason is None
    with pytest.raises(AudioError) as error:
        transport.download("https://example.org/model.aivmx", tmp_path / "lookup", Mock())
    assert error.value.kind == "unavailable"
    assert error.value.reason == "audioDownloadUnavailable"


def test_transport_errors_have_russian_primary_and_bounded_server_detail(lab):
    detail_jp = "この音声合成モデルには新しいアップデートはありません。"
    detail_en = "Default model cannot be uninstalled"
    routes = {
        "/jp": _json_route({"detail": detail_jp}, 422),
        "/en": _json_route({"detail": detail_en}, 400),
        "/empty": lambda h: LabHandler.send(h, 404, b""),
        "/invalid": lambda h: LabHandler.send(h, 422, b"<html>not json</html>"),
        "/long": _json_route({"detail": "x" * 2000}, 422),
        "/control": _json_route({"detail": "bad\x00\nmessage"}, 500),
    }
    lab.routes = routes
    base = f"http://127.0.0.1:{lab.port}"
    with pytest.raises(AudioError) as error:
        transport.request(base + "/jp", operation="update")
    message = str(error.value)
    assert error.value.kind == "http"
    assert message.startswith("Движок отклонил обновление модели (HTTP 422)")
    primary, _, detail = message.partition("Сведения сервера: ")
    assert detail_jp not in primary
    assert detail == detail_jp
    with pytest.raises(AudioError) as error:
        transport.request(base + "/en", operation="delete")
    message = str(error.value)
    primary, _, detail = message.partition("Сведения сервера: ")
    assert "удаление модели" in primary
    assert "Default model cannot be uninstalled" not in primary
    assert detail == detail_en
    with pytest.raises(AudioError) as error:
        transport.request(base + "/empty", operation="info")
    assert str(error.value).startswith("Движок не нашёл модель (HTTP 404)")
    assert "Сведения сервера" not in str(error.value)
    with pytest.raises(AudioError) as error:
        transport.request(base + "/invalid", operation="update")
    assert "Сведения сервера" not in str(error.value)
    with pytest.raises(AudioError) as error:
        transport.request(base + "/long", operation="update")
    detail = str(error.value).partition("Сведения сервера: ")[2]
    assert len(detail) <= 500
    with pytest.raises(AudioError) as error:
        transport.request(base + "/control", operation="update")
    detail = str(error.value).partition("Сведения сервера: ")[2]
    assert "\x00" not in detail
    assert "\n" not in detail
    assert "bad message" in detail


def test_transport_overall_deadline_headers_body_and_resource_release(
    trusted_tls, monkeypatch, tmp_path
):
    def slow_headers(handler):
        handler.lab.sleep(0.8)
        LabHandler.send_json(handler, 200, {"ok": True})

    def slow_body(handler):
        LabHandler.send_response(handler, 200)
        LabHandler.send_header(handler, "Content-Type", "application/json")
        LabHandler.send_header(handler, "Content-Length", "1000")
        LabHandler.send_header(handler, "Connection", "close")
        LabHandler.end_headers(handler)
        try:
            for _ in range(40):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                handler.lab.sleep(0.05)
        except OSError:
            handler.lab.disconnected.set()

    def slow_error_body(handler):
        LabHandler.send_response(handler, 500)
        LabHandler.send_header(handler, "Content-Length", "1000")
        LabHandler.send_header(handler, "Connection", "close")
        LabHandler.end_headers(handler)
        try:
            for _ in range(40):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                handler.lab.sleep(0.05)
        except OSError:
            handler.lab.disconnected.set()

    def slow_204(handler):
        handler.lab.sleep(0.5)
        LabHandler.send(handler, 204)

    def slow_download(handler):
        LabHandler.send_response(handler, 200)
        LabHandler.send_header(handler, "Content-Length", "1000")
        LabHandler.send_header(handler, "Connection", "close")
        LabHandler.end_headers(handler)
        try:
            for _ in range(40):
                handler.wfile.write(b"x")
                handler.wfile.flush()
                handler.lab.sleep(0.05)
        except OSError:
            handler.lab.disconnected.set()

    def slow_download_headers(handler):
        handler.lab.sleep(2.0)
        LabHandler.send(handler, 200, b"x" * 1000)

    def no_length(handler):
        handler.send_response(200)
        handler.send_header("Connection", "close")
        handler.end_headers()
        try:
            handler.wfile.write(b"0123456789")
            handler.wfile.flush()
        except OSError:
            handler.lab.disconnected.set()

    routes = {
        "/json": _json_route({"ok": True}),
        "/slow_headers": slow_headers,
        "/slow_body": slow_body,
        "/slow_error": slow_error_body,
        "/slow_204": slow_204,
        "/file": lambda h: LabHandler.send(h, 200, b"payload"),
        "/slow_download": slow_download,
        "/slow_download_headers": slow_download_headers,
        "/no_length": no_length,
    }
    with LabServer(routes, tls=True) as lab:
        base = f"https://127.0.0.1:{lab.port}"
        started: list[bool] = []
        assert transport.request(
            base + "/json", timeout=1.0, on_start=lambda: started.append(True)
        ) == {"ok": True}
        assert started == [True]
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            transport.request(base + "/slow_headers", timeout=0.25)
        assert error.value.kind == "unavailable"
        assert time.monotonic() - before < 0.8
        lab.disconnected.clear()
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            transport.request(base + "/slow_body", timeout=0.25)
        assert error.value.kind == "unavailable"
        assert time.monotonic() - before < 0.8
        assert lab.disconnected.wait(2)
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            transport.request(base + "/slow_error", timeout=0.25)
        assert error.value.kind == "unavailable"
        assert time.monotonic() - before < 0.8
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            transport.request(base + "/slow_204", timeout=0.2)
        assert error.value.kind == "unavailable"
        assert time.monotonic() - before < 0.8

        target = tmp_path / "file"
        transport.download(
            base + "/file",
            target,
            Mock(),
            digest=hashlib.sha256(b"payload").hexdigest(),
            size=7,
        )
        assert target.read_bytes() == b"payload"

        original_budget = transport.DOWNLOAD_BUDGET
        monkeypatch.setattr(transport, "DOWNLOAD_BUDGET", 0.25)
        heavy = tmp_path / "heavy"
        for route, match in (
            ("/slow_download", "ограничение"),
            ("/slow_download_headers", "ограничение"),
        ):
            heavy.unlink(missing_ok=True)
            before = time.monotonic()
            with pytest.raises(AudioError, match=match) as error:
                transport.download(base + route, heavy, Mock())
            assert error.value.kind == "limit"
            assert time.monotonic() - before < 1.5
            assert not heavy.exists()
        monkeypatch.setattr(transport, "DOWNLOAD_BUDGET", original_budget)

        limit_target = tmp_path / "limit"
        with pytest.raises(AudioError, match="ограничение"):
            transport.download(base + "/no_length", limit_target, Mock(), limit=5)
        assert not limit_target.exists()
        with pytest.raises(AudioError, match="размер"):
            transport.download(base + "/file", tmp_path / "size", Mock(), limit=3)


def test_upload_deadline_releases_file_and_connection(tmp_path, monkeypatch):
    def install(handler):
        length = int(handler.headers["Content-Length"])
        if length > 1_000_000:
            handler.lab.received.clear()
            part = handler.rfile.read(1024)
            handler.lab.received.extend(part)
            handler.lab.sleep(0.8)
            try:
                LabHandler.send(handler, 204)
            except OSError:
                handler.lab.disconnected.set()
            return
        handler.lab.received.clear()
        remaining = length
        try:
            while remaining > 0:
                chunk = handler.rfile.read(min(1024, remaining))
                if not chunk:
                    handler.lab.disconnected.set()
                    break
                handler.lab.received.extend(chunk)
                remaining -= len(chunk)
                handler.lab.sleep(0.02)
        except OSError:
            handler.lab.disconnected.set()
        if remaining == 0:
            LabHandler.send(handler, 204)
        else:
            handler.lab.disconnected.set()

    with LabServer({"/aivm_models/install": install}) as lab:
        base = f"http://127.0.0.1:{lab.port}"
        small = tmp_path / "small.aivmx"
        small.write_bytes(aivmx())
        events = []
        transport.upload(base, small, events.append)
        expected = len(aivmx())
        assert events[-1].completed == expected
        assert bytes(lab.received).endswith(b"--\r\n")
        assert bytes(lab.received).count(b'name="file"') == 1

        large = tmp_path / "large.aivmx"
        payload = b"z" * (16 * 1024 * 1024)
        large.write_bytes(payload)
        monkeypatch.setattr(transport, "UPLOAD_BUDGET", 0.3)
        events.clear()
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            transport.upload(base, large, events.append)
        assert error.value.kind == "unavailable"
        assert time.monotonic() - before < 1.2
        assert not events or events[-1].completed < len(payload)
        assert len(lab.received) <= 1024
        assert ("POST", "/aivm_models/install") in lab.requests
        renamed = tmp_path / "released.aivmx"
        large.rename(renamed)
        assert renamed.exists()


def test_upload_cancel_stops_streaming(tmp_path, monkeypatch):
    source = tmp_path / "voice.aivmx"
    source.write_bytes(aivmx())
    cancel = Event()
    endpoint = "http://127.0.0.1:10101"

    def notify(_):
        return None

    def fake_request(url, method="GET", *, body=None, timeout=10, **kwargs):
        assert kwargs["cancel"] is cancel
        assert body is not None
        assert next(body)
        cancel.set()
        next(body)

    monkeypatch.setattr(transport, "request", fake_request)
    with pytest.raises(AudioError) as error:
        transport.upload(endpoint, source, notify, cancel=cancel)
    assert error.value.kind == "closed"


def test_transport_deadline_covers_multipart_api_and_204(lab, monkeypatch):
    def slow_headers(handler):
        handler.lab.sleep(0.6)
        LabHandler.send_json(handler, 200, {"ok": True})

    routes = {
        "/slow_headers": slow_headers,
        "/fast": _json_route({"ok": True}),
        "/slow_204": lambda h: (h.lab.sleep(0.5), LabHandler.send(h, 204)),
        "/bad_json": lambda h: LabHandler.send(h, 200, b"not json"),
    }
    lab.routes = routes
    base = f"http://127.0.0.1:{lab.port}"
    before = time.monotonic()
    with pytest.raises(AudioError) as error:
        transport.request(base + "/slow_headers", timeout=0.2)
    assert error.value.kind == "unavailable"
    assert time.monotonic() - before < 0.8
    before = time.monotonic()
    with pytest.raises(AudioError) as error:
        transport.request(base + "/slow_204", timeout=0.2)
    assert error.value.kind == "unavailable"
    assert time.monotonic() - before < 0.8
    with pytest.raises(AudioError, match="JSON"):
        transport.request(base + "/bad_json", timeout=1.0)
    assert transport.request(base + "/fast", timeout=1.0) == {"ok": True}


def test_probe_ready_wait_single_deadline_with_real_requests(monkeypatch, config):
    def delayed(data, delay):
        def route(handler):
            handler.lab.sleep(delay)
            LabHandler.send_json(handler, 200, data)

        return route

    with LabServer() as lab_server:
        process = _gpu_process(config, port=lab_server.port)
        run = service.Running(
            1, 1.0, "token", str(Path(sys.executable).resolve()), lab_server.port, "cpu", 0
        )
        fast = {
            "/version": _json_route("1.3.1"),
            "/engine_manifest": _json_route({"uuid": runtime.ENGINE_ID}),
            "/supported_devices": _json_route({"cpu": True, "cuda": False, "dml": False}),
        }
        slow = {
            "/version": delayed("1.3.1", 0.15),
            "/engine_manifest": delayed({"uuid": runtime.ENGINE_ID}, 0.15),
            "/supported_devices": delayed({"cpu": True, "cuda": False, "dml": False}, 0.15),
        }
        lab_server.routes = slow
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            service.probe(run.endpoint, 0.3)
        assert error.value.kind == "unavailable"
        assert time.monotonic() - before < 0.8
        lab_server.routes = fast
        assert service.probe(run.endpoint, 2.0)["version"] == "1.3.1"

        monkeypatch.setattr(service.Running, "process", lambda self: process)
        lab_server.routes = slow
        before = time.monotonic()
        with pytest.raises(AudioError) as error:
            service.wait(run, 0.2)
        assert error.value.kind == "timeout"
        assert time.monotonic() - before < 0.8
        lab_server.routes = fast
        assert service.wait(run, 2.0)["state"] == "ready"

        monkeypatch.setattr(service.time, "sleep", lambda s: None)
        monkeypatch.setattr(service, "ready", Mock(side_effect=AudioError("unavailable", "нет")))
        with pytest.raises(AudioError) as error:
            service.wait(run, 0.2)
        assert error.value.kind == "timeout"
        monkeypatch.setattr(
            service, "ready", Mock(side_effect=AudioError("incompatible", "версия"))
        )
        with pytest.raises(AudioError) as error:
            service.wait(run, 1.0)
        assert error.value.kind == "incompatible"
        monkeypatch.setattr(service.Running, "process", lambda self: None)
        with pytest.raises(AudioError) as error:
            service.wait(run, 1.0)
        assert error.value.kind == "crashed"


def test_wait_retries_after_hung_attempt_within_overall_timeout(monkeypatch, config):
    release = Event()
    calls: list[int] = []

    def version_route(handler):
        calls.append(1)
        if len(calls) == 1:
            release.wait(5)
        LabHandler.send_json(handler, 200, "1.3.1")

    routes = {
        "/version": version_route,
        "/engine_manifest": _json_route({"uuid": runtime.ENGINE_ID}),
        "/supported_devices": _json_route({"cpu": True, "cuda": False, "dml": False}),
    }
    with LabServer(routes) as lab:
        process = _gpu_process(config, port=lab.port)
        run = service.Running(
            1, 1.0, "token", str(Path(sys.executable).resolve()), lab.port, "cpu", 0
        )
        monkeypatch.setattr(service.Running, "process", lambda self: process)
        monkeypatch.setattr(service, "ATTEMPT_TIMEOUT", 0.2)
        before = time.monotonic()
        result = service.wait(run, 3.0)
        elapsed = time.monotonic() - before
        release.set()
        assert result["state"] == "ready"
        assert len(calls) >= 2
        assert elapsed < 1.5

        def slow_version(handler):
            handler.lab.sleep(1.5)
            LabHandler.send_json(handler, 200, "1.3.1")

        routes["/version"] = slow_version
        lab.routes = routes
        before = time.monotonic()
        deadline = time.monotonic() + 3.0
        with pytest.raises(AudioError) as error:
            service.probe(run.endpoint, 0.2, deadline=deadline)
        assert error.value.kind == "unavailable"
        assert time.monotonic() - before < 0.8


def test_card_session_only_stops_its_own_launch(config, monkeypatch):
    process = Mock()
    run = Mock(token="owned")
    run.process.return_value = process
    current: list[Mock | None] = [None]
    monkeypatch.setattr(service, "_owned_state", lambda: current[0])

    def launch(*args):
        current[0] = run
        return {"state": "ready"}

    monkeypatch.setattr(service, "start", launch)
    monkeypatch.setattr(service, "_live", lambda *a: {"state": "ready"})
    first = set()
    other = set()
    execute(config, "start", engines=first)
    execute(config, "start", engines=other)
    assert first == {"owned"}
    assert not other
    assert execute(config, "stop", engines=other)["state"] == "unowned"
    run.stop.assert_not_called()
    execute(config, "stop", engines=first)
    run.stop.assert_called_once()
    run.token = "restarted"
    assert execute(config, "stop", engines=first)["state"] == "unowned"
    run.stop.assert_called_once()
