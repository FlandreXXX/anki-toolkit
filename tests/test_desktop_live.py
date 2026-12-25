"""Проверки вспомогательной логики live-приёмки сети в официальном Anki."""

import importlib.metadata
import importlib.util
import json
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from zipfile import ZipFile

import pytest

from anki_toolkit.dictionaries import DictionaryError


def load_live():
    path = Path(__file__).parent / "e2e/desktop/live.py"
    spec = importlib.util.spec_from_file_location("desktop_live", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


live = load_live()


def test_frequency_session_rejects_unknown_phase(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Неизвестный этап"):
        live.frequency_session(
            tmp_path / "Anki.exe",
            tmp_path / "base",
            tmp_path / "candidate",
            tmp_path,
            "other",
            {},
        )


def test_frequency_session_launches_selected_anki(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidate = tmp_path / "candidate.ankiaddon"
    candidate.write_bytes(b"candidate")
    base = tmp_path / "base"
    base.mkdir()
    output = tmp_path / "output"
    output.mkdir()
    executable = tmp_path / "Anki.exe"
    calls: list[tuple[Path, Path, str, Path]] = []

    monkeypatch.setattr(
        live,
        "_accept_module",
        lambda: SimpleNamespace(profile_argument=lambda *args, **kwargs: None, NAME="live"),
    )
    monkeypatch.setattr(live.shutil, "copyfile", lambda *args: None)

    def launch(exe, launch_base, profile, env, result, timeout, capture):
        calls.append((exe, launch_base, profile, result))
        result.write_text(json.dumps({"ok": True}), encoding="utf8")
        return {"exit_code": 0, "result": {"ok": True}, "stdout": "", "stderr": ""}

    monkeypatch.setattr(live, "_launch", launch)
    result = live.frequency_session(
        executable, base, candidate, output, "install", {}, "ru_RU", "dark"
    )
    assert result == {"ok": True}
    assert calls == [(executable, base, "live", output / "install-ru_RU-dark.json")]


@pytest.mark.parametrize(
    ("launch", "expected_result"),
    [
        (
            {
                "exit_code": 0,
                "result": {"ok": False, "parse_error": "JSONDecodeError: Expecting value"},
                "stdout": "",
                "stderr": "ошибка разбора",
            },
            '{"ok": false, "parse_error": "JSONDecodeError: Expecting value"}',
        ),
        (
            {"exit_code": 1, "result": {"ok": True}, "stdout": "", "stderr": "сбой запуска"},
            '{"ok": true}',
        ),
        (
            {"exit_code": 0, "result": None, "stdout": "", "stderr": "нет отчёта"},
            "null",
        ),
    ],
    ids=["невалидный-json", "ненулевой-код", "нет-отчёта"],
)
def test_frequency_session_failure_reports_result_and_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    launch: dict,
    expected_result: str,
) -> None:
    candidate = tmp_path / "candidate.ankiaddon"
    candidate.write_bytes(b"candidate")
    base = tmp_path / "base"
    base.mkdir()
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setattr(
        live,
        "_accept_module",
        lambda: SimpleNamespace(profile_argument=lambda *args, **kwargs: None, NAME="live"),
    )
    monkeypatch.setattr(live.shutil, "copyfile", lambda *args: None)
    monkeypatch.setattr(live, "_launch", lambda *args: launch)

    with pytest.raises(AssertionError) as failure:
        live.frequency_session(
            tmp_path / "Anki.exe",
            base,
            candidate,
            output,
            "install",
            {},
            "ru_RU",
            "dark",
        )
    message = str(failure.value)
    assert "частотная приёмка" in message
    assert expected_result in message
    assert launch["stderr"] in message


@pytest.mark.parametrize("custom_timeout", [None, 45.0])
def test_frequency_session_timeout_reaches_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, custom_timeout: float | None
) -> None:
    candidate = tmp_path / "candidate.ankiaddon"
    candidate.write_bytes(b"candidate")
    base = tmp_path / "base"
    base.mkdir()
    output = tmp_path / "output"
    output.mkdir()
    executable = tmp_path / "Anki.exe"
    monkeypatch.setattr(
        live,
        "_accept_module",
        lambda: SimpleNamespace(profile_argument=lambda *args, **kwargs: None, NAME="live"),
    )
    monkeypatch.setattr(live.shutil, "copyfile", lambda *args: None)
    limits: list[float] = []

    def launch(exe, launch_base, profile, env, result, limit, capture):
        limits.append(limit)
        result.write_text(json.dumps({"ok": True}), encoding="utf8")
        return {"exit_code": 0, "result": {"ok": True}, "stdout": "", "stderr": ""}

    monkeypatch.setattr(live, "_launch", launch)
    inputs = {name: tmp_path / f"{name}.tsv" for name in ("bccwj-suw", "cejc-suw", "tatoeba-jpn")}

    def run(phase: str, batch_sizes: tuple[int, ...] = ()) -> None:
        kwargs = {} if custom_timeout is None else {"timeout": custom_timeout}
        live.frequency_session(
            executable,
            base,
            candidate,
            output,
            phase,
            {} if phase == "install" else inputs,
            "ru_RU",
            "dark",
            batch_sizes,
            **kwargs,
        )

    timeout = 600.0 if custom_timeout is None else custom_timeout
    run("install")
    run("frequency", (10,))
    run("restart")
    run("frequency")
    assert limits == [timeout, timeout * 12, timeout, timeout]


def test_live_main_frequency_forwards_timeout_to_every_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _configure_live_main(monkeypatch, tmp_path, lambda **kwargs: {"ok": True})
    corpora = [tmp_path / f"{name}.tsv" for name in ("bccwj", "cejc", "tatoeba")]
    for path in corpora:
        path.write_text("", encoding="utf8")
    calls: list[tuple[tuple, dict]] = []

    def record(*args, **kwargs):
        calls.append((args, kwargs))
        return {"ok": True}

    monkeypatch.setattr(live, "frequency_session", record)
    code = live.main(
        [
            str(folder),
            "--frequency",
            "--corpora",
            *map(str, corpora),
            "--batch-sizes",
            "12",
            "34",
            "--network",
            "--timeout",
            "42.5",
            "--workdir",
            str(tmp_path / "work"),
            "--output",
            str(tmp_path / "out"),
        ]
    )
    assert code == 0
    assert [call[0][4] for call in calls] == [
        "install",
        "frequency",
        "restart",
        "install",
        "network",
    ]
    assert all(call[1] == {"timeout": 42.5} for call in calls)
    assert calls[1][0][8] == (12, 34)
    assert calls[0][0][8] == ()
    assert calls[2][0][8] == ()
    assert len(calls[3][0]) == 8
    assert len(calls[4][0]) == 8


def load_live_driver(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    package_name = "desktop_live_driver_test"
    package = ModuleType(package_name)
    package.__path__ = []
    helpers = ModuleType(f"{package_name}.web_helpers")

    def wait_until(predicate, seconds=20):
        deadline = time.monotonic() + seconds
        while not predicate():
            if time.monotonic() >= deadline:
                raise TimeoutError("Истекло время ожидания теста")
            time.sleep(0.001)

    helpers.__dict__["wait_until"] = wait_until
    helpers.__dict__["evaluate"] = lambda *_: None
    qt = ModuleType("aqt.qt")
    qt.__dict__["QTimer"] = object()
    aqt = ModuleType("aqt")
    aqt.__dict__["qt"] = qt
    aqt.__dict__["mw"] = SimpleNamespace(taskman=None)
    aqt.__dict__["gui_hooks"] = SimpleNamespace(profile_did_open=[])
    monkeypatch.setitem(sys.modules, package_name, package)
    monkeypatch.setitem(sys.modules, f"{package_name}.web_helpers", helpers)
    monkeypatch.setitem(sys.modules, "aqt", aqt)
    monkeypatch.setitem(sys.modules, "aqt.qt", qt)
    monkeypatch.setenv("TOOLKIT_PHASE", "run")
    monkeypatch.setenv("TOOLKIT_ARCHIVE", str(tmp_path / "candidate.ankiaddon"))
    monkeypatch.setenv("TOOLKIT_RESULT", str(tmp_path / "result.json"))
    path = Path(__file__).parent / "e2e/desktop/live_driver.py"
    spec = importlib.util.spec_from_file_location(f"{package_name}.live_driver", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, aqt


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("8.8.8.8:443", True),
        ("[2606:4700:4700::1111]:443", True),
        ("[fec0::1]:443", False),
        ("192.0.2.1:443", False),
        ("127.0.0.1:443", False),
        ("169.254.1.1:443", False),
        ("[::ffff:8.8.8.8]:443", False),
        ("8.8.8.8:80", False),
        ("8.8.8.8:65536", False),
        ("api.github.com:443", False),
        ("127.0.0.1", False),
        ("127.0.0.1:ноль", False),
    ],
)
def test_live_proxy_target_must_be_public_https(target: str, expected: bool) -> None:
    assert live._is_public_https_target(target) is expected


@pytest.mark.parametrize("upstream", [None, "http://127.0.0.1:8080"])
def test_live_proxy_rejects_private_connect_before_outbound(upstream: str | None) -> None:
    class Client:
        closed = False

        def settimeout(self, _timeout: float) -> None:
            pass

        def recv(self, _size: int) -> bytes:
            return b"CONNECT 127.0.0.1:443 HTTP/1.1\r\nHost: 127.0.0.1:443\r\n\r\n"

        def close(self) -> None:
            self.closed = True

    proxy = object.__new__(live._RecordingProxy)
    proxy.upstream = upstream
    proxy.targets = []
    proxy.tunnels = []
    proxy.errors = []
    proxy.stop = threading.Event()
    proxy._connect_upstream = lambda _target: pytest.fail("Запрещён CONNECT до назначения")
    client = Client()
    proxy._handle(client)
    assert client.closed
    assert proxy.targets == []
    assert proxy.errors
    assert "публичному HTTPS-адресу" in proxy.errors[0]


@pytest.mark.parametrize(
    "value", ["http://user:secret@127.0.0.1:8080", "socks5://proxy", "http://secret:bad@host:bad"]
)
def test_live_proxy_rejects_unsupported_upstream(value: str) -> None:
    with pytest.raises((ValueError, DictionaryError)) as failure:
        live._upstream_proxy(value)
    assert "secret" not in str(failure.value)
    assert live._upstream_proxy("http://[2001:db8::1]:8080") == "http://[2001:db8::1]:8080"


def test_live_direct_and_proxy_environment_are_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:8080")
    monkeypatch.setenv("NO_PROXY", "example.invalid")
    direct = live._environment("direct", None)
    assert "HTTPS_PROXY" not in direct
    assert "NO_PROXY" in direct
    assert direct["NO_PROXY"] == "*"
    assert direct["no_proxy"] == "*"
    observer = SimpleNamespace(port=12345)
    proxied = live._environment("proxy", observer)
    assert proxied["HTTPS_PROXY"] == proxied["https_proxy"] == "http://127.0.0.1:12345"
    assert proxied["NO_PROXY"] == proxied["no_proxy"] == "127.0.0.1,localhost"
    assert "secret" not in str(proxied)


def test_live_upstream_prefers_http_environment_without_leaking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@127.0.0.1:8080")
    with pytest.raises(ValueError, match="без аутентификации"):
        live._upstream_proxy(None)
    assert live._upstream_proxy("http://explicit:8080") == "http://explicit:8080"


def test_live_default_work_directory_is_separate_from_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "diagnostics"
    workroot = tmp_path / "runner-temp"
    monkeypatch.setattr(live.tempfile, "mkdtemp", lambda **_: str(workroot))
    result = live._work_directory(None)
    assert result == workroot
    assert not result.is_relative_to(output)


def test_live_routes_detect_partial_bypass() -> None:
    actions = [
        "install:kanjium",
        "install:jmdict",
        "check:kanjium",
        "check:jmdict",
        "update:kanjium",
        "update:jmdict",
        "repeat",
    ]
    addresses = [
        "8.8.8.8",
        "1.1.1.1",
        "9.9.9.9",
        "208.67.222.222",
        "8.26.56.26",
        "94.140.14.14",
        "76.76.2.0",
    ]
    rows = [
        dict(
            validated=[address],
            tunnel_target=f"{address}:443",
            action=action,
            peer="127.0.0.1",
            peer_port=8080,
            local_port=12345 if i < 2 else i,
            port=443,
        )
        for i, (action, address) in enumerate(zip(actions, addresses, strict=True))
    ]
    observer = SimpleNamespace(
        port=8080,
        tunnels=[
            (12345, "1.1.1.1:443"),
            (12345, "8.8.8.8:443"),
            *[
                (row["local_port"], f"{address}:443")
                for row, address in zip(rows[2:], addresses[2:], strict=True)
            ],
        ],
    )
    live._verify_routes(rows, observer)
    assert rows[0]["target"] == "8.8.8.8:443"
    assert rows[1]["target"] == "1.1.1.1:443"
    crossed = [dict(row) for row in rows]
    crossed[0]["tunnel_target"] = "1.1.1.1:443"
    with pytest.raises(AssertionError, match="проверенному ответу DNS"):
        live._verify_routes(crossed, observer)
    with pytest.raises(AssertionError, match="Нет соединений"):
        live._verify_routes(rows[:-1], observer)
    rows.append({**rows[1], "peer": "8.8.8.8"})
    with pytest.raises(AssertionError, match="мимо"):
        live._verify_routes(rows, observer)


@pytest.mark.parametrize("fail_at_missing", [False, True])
def test_embedded_missing_executable_is_absent_and_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail_at_missing: bool
) -> None:
    driver, _ = load_live_driver(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "executable", "original-python")
    current = SimpleNamespace(action="automatic")
    observed = []

    def fetch(_url, body, _limit, _operation):
        observed.append(
            (current.action, hasattr(sys, "executable"), getattr(sys, "executable", None))
        )
        if fail_at_missing and current.action == "embedded:missing":
            raise RuntimeError("missing probe failed")
        body.write(b"ok")

    network = SimpleNamespace(
        Operation=lambda: None,
        PublicTransport=lambda: SimpleNamespace(fetch=fetch),
    )
    routes = []
    system_dns = []

    if fail_at_missing:
        with pytest.raises(RuntimeError, match="missing probe failed"):
            driver._embedded_regression(network, routes, system_dns, current)
    else:
        driver._embedded_regression(network, routes, system_dns, current)

    expected = [
        ("embedded:empty", True, ""),
        ("embedded:missing", False, None),
    ]
    if not fail_at_missing:
        expected.append(
            (
                "embedded:unusable",
                True,
                str(driver.RESULT.with_name("missing-python")),
            )
        )
    assert observed == expected
    assert sys.executable == "original-python"


@pytest.mark.parametrize(
    ("observed", "valid"),
    [
        (["import"], True),
        (["download", "import"], True),
        (["validate", "import"], True),
        (["download", "validate", "import"], True),
        (["validate", "download", "import"], False),
        (["download", "import", "validate"], False),
        (["download", "download", "import"], False),
    ],
)
def test_live_progress_phases_follow_operation_order(observed: list[str], valid: bool) -> None:
    if valid:
        live._verify_progress_phases("install:kanjium", observed)
    else:
        with pytest.raises(AssertionError, match="Непоследовательные фазы"):
            live._verify_progress_phases("install:kanjium", observed)


def test_live_help_and_errors_are_localized(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as result:
        live.main(["--help"])
    assert result.value.code == 0
    help_text = capsys.readouterr().out
    assert "использование:" in help_text
    assert "ключи:" in help_text
    for candidate_file in (".ankiaddon", ".whl", ".tar.gz", "SHA256SUMS"):
        assert candidate_file in help_text
    for args in ([], [".", "--mode", "bad"], [".", "--timeout", "bad"]):
        with pytest.raises(SystemExit) as result:
            live.main(args)
        assert result.value.code == 2
        assert "Ошибка аргументов" in capsys.readouterr().err


@pytest.mark.parametrize("timeout_during_terminate", [False, True])
def test_live_launch_terminates_and_reaps_after_interrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, timeout_during_terminate: bool
) -> None:
    class Process:
        def __init__(self) -> None:
            self.wait_calls = 0
            self.terminated = False
            self.killed = False

        def wait(self, timeout: float | None = None) -> int:
            self.wait_calls += 1
            if self.wait_calls == 1:
                raise KeyboardInterrupt
            if timeout_during_terminate and self.wait_calls == 2:
                raise subprocess.TimeoutExpired("anki", 10 if timeout is None else timeout)
            return -9 if self.killed else -15

        def terminate(self) -> None:
            self.terminated = True

        def kill(self) -> None:
            self.killed = True

    process = Process()
    monkeypatch.setattr(live.subprocess, "Popen", lambda *_args, **_kwargs: process)
    with pytest.raises(KeyboardInterrupt):
        live._launch(
            executable=tmp_path / "Anki.exe",
            base=tmp_path,
            profile="live",
            env={},
            result=tmp_path / "result.json",
            timeout=30,
            capture=tmp_path / "capture",
        )
    assert process.terminated
    assert process.killed is timeout_during_terminate
    assert process.wait_calls == (3 if timeout_during_terminate else 2)


def _configure_live_main(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run_mode) -> Path:
    folder = tmp_path / "candidate"
    folder.mkdir()
    archive = folder / "anki-toolkit.ankiaddon"
    with ZipFile(archive, "w") as candidate:
        candidate.writestr(
            "manifest.json", json.dumps({"min_point_version": 1, "max_point_version": 2})
        )
    package = SimpleNamespace(
        verify=lambda _folder: None,
        version=lambda: "1.0",
        bounds=lambda: (1, 2),
        desktop=lambda _root: 2,
        point=lambda _value: 2,
    )
    monkeypatch.setattr(live, "_package_module", lambda: package)
    monkeypatch.setattr(live, "import_module", lambda _name: object())
    monkeypatch.setattr(live, "_find_anki", lambda _path: tmp_path / "Anki.exe")
    monkeypatch.setattr(importlib.metadata, "version", lambda _name: "26.11.0")
    monkeypatch.setattr(live, "_run_mode", run_mode)
    return folder


def test_live_main_continues_after_ordinary_mode_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modes = []

    def run_mode(**arguments):
        modes.append(arguments["mode"])
        if arguments["mode"] == "direct":
            raise RuntimeError("ошибка режима")
        return {"ok": True}

    folder = _configure_live_main(monkeypatch, tmp_path, run_mode)
    assert live.main([str(folder), "--workdir", str(tmp_path / "work")]) == 1
    assert modes == ["direct", "proxy"]


def test_live_main_propagates_keyboard_interrupt_without_starting_next_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    modes = []

    def run_mode(**arguments):
        modes.append(arguments["mode"])
        raise KeyboardInterrupt

    folder = _configure_live_main(monkeypatch, tmp_path, run_mode)
    with pytest.raises(KeyboardInterrupt):
        live.main([str(folder), "--workdir", str(tmp_path / "work")])
    assert modes == ["direct"]


def test_live_driver_current_scenario_requires_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver, _aqt = load_live_driver(monkeypatch, tmp_path)
    assert driver._update_scenario("current", {"status": "unchanged"}) == "current-verified"
    with pytest.raises(AssertionError):
        driver._update_scenario("current", None)
    with pytest.raises(AssertionError):
        driver._update_scenario("current", {"status": "installed"})


def test_live_driver_embedded_probe_runs_in_background_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver, aqt = load_live_driver(monkeypatch, tmp_path)

    class Task:
        def __init__(self, function) -> None:
            self.completed = threading.Event()
            self.value = None
            self.error = None

            def execute() -> None:
                try:
                    self.value = function()
                except BaseException as error:
                    self.error = error
                finally:
                    self.completed.set()

            threading.Thread(target=execute).start()

        def done(self) -> bool:
            return self.completed.is_set()

        def result(self):
            if not self.completed.wait(5):
                raise TimeoutError("Фоновая задача не завершилась")
            if self.error is not None:
                raise self.error
            return self.value

    def run_in_background(function, *, uses_collection):
        assert uses_collection is False
        return Task(function)

    aqt.mw.taskman = SimpleNamespace(run_in_background=run_in_background)

    class TimedMixin:
        pass

    class TimedSocket(TimedMixin):
        pass

    context = SimpleNamespace(
        _ctx=SimpleNamespace(
            minimum_version=ssl.TLSVersion.TLSv1_2,
            sslsocket_class=TimedSocket,
        ),
        check_hostname=True,
        verify_mode=ssl.CERT_REQUIRED,
    )
    network = SimpleNamespace(
        _PublicHTTPS=SimpleNamespace(connect=lambda _connection: None),
        _TimedMixin=TimedMixin,
        _tls_context=lambda: context,
        _system_query=lambda *_args: [],
        _public_addresses=lambda *_args: [],
        _tunnel=lambda *_args: None,
        _authority=lambda target, port: f"{target}:{port}",
    )
    toolkit = SimpleNamespace(
        __file__="C:/Anki/addons21/anki_toolkit/__init__.py", __version__="1.0"
    )
    monkeypatch.setattr(driver, "_verify_tls_waits", lambda *_args: None)
    monkeypatch.setattr(driver, "_exercise", lambda *_args: {"exercise": True})
    probe_threads = []

    def embedded_probe(*_args):
        probe_threads.append(threading.get_ident())
        return {"ok": True}

    monkeypatch.setattr(driver, "_embedded_regression", embedded_probe)
    monkeypatch.setattr(
        driver,
        "import_module",
        lambda name: toolkit if name == "anki_toolkit" else network,
    )
    caller_thread = threading.get_ident()
    result = driver._run_dialog(object(), [])
    assert result["embedded_regression"] == {"ok": True}
    assert probe_threads
    assert probe_threads[0] != caller_thread


def test_live_driver_preserves_worker_tracebacks_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver, _ = load_live_driver(monkeypatch, tmp_path)
    worker_error = {
        "error": "OSError: DNS завершился ошибкой",
        "traceback": "Стек вызовов фоновой операции",
    }
    result = {}

    def fail(worker_errors):
        worker_errors.append(worker_error)
        raise RuntimeError("network operation failed")

    monkeypatch.setattr(driver, "_run", fail)
    monkeypatch.setattr(driver, "_write", result.update)
    monkeypatch.setattr(driver, "QTimer", SimpleNamespace(singleShot=lambda *_args: None))
    driver.start()
    assert result["worker_errors"] == [worker_error]
    assert "network operation failed" in result["traceback"]


def test_live_attempt_preserves_existing_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    previous = tmp_path / "work-direct"
    previous.mkdir()
    marker = previous / "old.txt"
    marker.write_text("данные", encoding="utf8")
    attempts = []

    def interrupt(base, name):
        attempts.append(base)
        raise RuntimeError("прервано")

    monkeypatch.setattr(live, "_create_profile", interrupt)
    for _ in range(2):
        with pytest.raises(RuntimeError, match="прервано"):
            live._run_mode(
                executable=tmp_path,
                candidate=tmp_path,
                candidate_sha="",
                version="",
                expected_version=0,
                mode="direct",
                output=tmp_path,
                workroot=tmp_path,
                timeout=1,
                keep_workdir=False,
                upstream_proxy=None,
            )
    assert marker.read_text(encoding="utf8") == "данные"
    assert len(set(attempts)) == 2
    assert all(path.exists() for path in attempts)
    report = json.loads((tmp_path / "live-direct.json").read_text("utf8"))
    assert report["ok"] is False
    assert report["stage"] == "profile"
    assert "прервано" in report["error"]
    assert report["profile"]["base"] in attempt_paths(tmp_path)


def attempt_paths(root: Path) -> set[str]:
    return {str(path / "base") for path in root.iterdir() if path.is_dir()}


def test_live_hostname_requires_domain_name() -> None:
    assert live._hostname("dictionary.example.")
    assert live._hostname("source.example")
    assert not live._hostname("127.0.0.1")
    assert not live._hostname("::1")
    assert not live._hostname("localhost")


def test_live_embedded_regression_requires_each_variant() -> None:
    routes = [{"action": f"embedded:{name}"} for name in ("empty", "missing", "unusable")]
    row = {
        "ok": True,
        "addresses": ["192.0.2.1"],
        "system_dns": [{"host": "api.github.com.", "addresses": ["192.0.2.1"]}],
    }
    payload = {
        "runtime": {"platform": "win32", "executable": "C:/Python/python.exe"},
        "routes": routes,
        "embedded_regression": {
            "variants": {name: row for name in ("empty", "missing", "unusable")}
        },
    }
    live._verify_embedded_regression(payload)
    incomplete = {
        **payload,
        "embedded_regression": {"variants": {"empty": row, "missing": row}},
    }
    with pytest.raises(AssertionError, match="unusable"):
        live._verify_embedded_regression(incomplete)
    no_resolver = {name: {**row, "system_dns": []} for name in ("empty", "missing", "unusable")}
    with pytest.raises(AssertionError, match="системный resolver"):
        live._verify_embedded_regression(
            {**payload, "embedded_regression": {"variants": no_resolver}}
        )


def test_live_upstream_failure_writes_report(tmp_path: Path) -> None:
    with pytest.raises((DictionaryError, ValueError)):
        live._run_mode(
            executable=tmp_path,
            candidate=tmp_path,
            candidate_sha="",
            version="",
            expected_version=0,
            mode="proxy",
            output=tmp_path,
            workroot=tmp_path,
            timeout=1,
            keep_workdir=False,
            upstream_proxy="http://user:secret@host:bad",
        )
    text = (tmp_path / "live-proxy.json").read_text("utf8")
    report = json.loads(text)
    assert report["ok"] is False
    assert report["stage"] == "upstream"
    assert report["profile"]["base"] is None
    assert report["proxy_route"]["upstream"] is None
    assert "secret" not in text


def test_live_upstream_uses_shared_proxy_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from anki_toolkit.dictionaries import proxy as proxy_policy

    for name in live.PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    settings = proxy_policy._windows_policy("https=manual:8443", "", detect=True)
    monkeypatch.setattr(proxy_policy, "_settings", lambda *_args, **_kwargs: settings)
    assert live._upstream_proxy(None) == "http://manual:8443"


def test_live_tls_waits_use_production_connection_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anki_toolkit.dictionaries import network

    driver, _ = load_live_driver(monkeypatch, tmp_path)
    wrapped: list[bool] = []
    original = network._wrap_tls_socket

    def track(*args, **kwargs):
        wrapped.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(network, "_wrap_tls_socket", track)
    driver._verify_tls_waits(network)
    assert wrapped == [True, True]


def test_live_driver_measure_queries_cycles_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver, _ = load_live_driver(monkeypatch, tmp_path)
    assert driver._measure_queries(["а", "б"], ("x",), 7) == [
        "x",
        "б",
        "а",
        "x",
        "а",
        "б",
        "x",
    ]
    assert driver._measure_queries(["а"], ("x", "y"), 8) == [
        "x",
        "а",
        "а",
        "y",
        "а",
        "а",
        "x",
        "а",
    ]


def test_live_driver_measure_queries_rejects_empty_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver, _ = load_live_driver(monkeypatch, tmp_path)
    with pytest.raises(ValueError, match="не содержит слов"):
        driver._measure_queries([], ("x",), 3)
