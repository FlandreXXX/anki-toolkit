"""Live-приёмка сетевой установки словарей в официальном Anki Desktop.

Сценарий не затрагивает рабочий профиль. изолированные base и профиль
создаются в отдельном каталоге, дополнение ставится только через штатный менеджер
Anki из поставляемого `.ankiaddon`, затем окно Anki Toolkit устанавливает Kanjium и
JMdict реальными HTTPS-запросами через встроенный Python.
"""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from contextlib import suppress
from importlib import import_module
from ipaddress import ip_address
from pathlib import Path
from select import select
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
DESKTOP = Path(__file__).resolve().parent
PACKAGE = "anki_toolkit_local"
PROFILE = "atk_live"
PROXY_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


def _package_module():
    sys.path.insert(0, str(ROOT / ".github" / "scripts"))
    return import_module("package_addon")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _accept_module():
    if __package__:
        return import_module(f"{__package__}.accept")
    sys.path.insert(0, str(DESKTOP))
    try:
        return import_module("accept")
    finally:
        sys.path.remove(str(DESKTOP))


def _find_anki(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise FileNotFoundError(f"Не найден исполняемый файл Anki: {path}")
        return path
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Anki" / "Anki.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Anki" / "Anki.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Anki" / "Anki.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("Не найден установленный Anki.exe; укажите --anki-exe")


def _create_profile(base: Path, name: str) -> None:
    subprocess.run(
        [sys.executable, "-I", str(DESKTOP / "profile_setup.py"), str(base), name, "", "", "1"],
        check=True,
        timeout=100,
    )


def _work_directory(requested: Path | None) -> Path:
    if requested is not None:
        return requested.resolve()
    return Path(tempfile.mkdtemp(prefix="anki-toolkit-live-work-"))


def _upstream_proxy(explicit: str | None) -> str | None:
    sys.path.insert(0, str(ROOT / "src"))
    try:
        policy = import_module("anki_toolkit.dictionaries.proxy")
    finally:
        sys.path.pop(0)
    proxy = policy._parse(explicit) if explicit is not None else policy.configured()
    if proxy is None:
        return None
    if proxy.scheme != "http" or proxy.username is not None:
        raise ValueError("Для внешнего прокси поддерживается только HTTP без аутентификации")
    host = f"[{proxy.host}]" if ":" in proxy.host else proxy.host
    return f"http://{host}:{proxy.port}"


class _RecordingProxy:
    """Наблюдаемый HTTP CONNECT-прокси для подтверждения фактического маршрута."""

    def __init__(self, upstream: str | None) -> None:
        self.upstream = upstream
        self.targets: list[str] = []
        self.tunnels: list[tuple[int, str]] = []
        self.errors: list[str] = []
        self.stop = threading.Event()
        self._sockets: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(16)
        self._listener.settimeout(0.05)
        self.port = self._listener.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while not self.stop.is_set():
            try:
                conn, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            self._sockets.append(conn)
            worker = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            self._threads.append(worker)
            worker.start()

    def _connect_upstream(self, target: str) -> socket.socket:
        if self.upstream:
            parsed = urlsplit(
                self.upstream if "://" in self.upstream else "http://" + self.upstream
            )
            if parsed.scheme not in {"http"} or not parsed.hostname:
                raise OSError("Не поддерживается этот тип внешнего прокси")
            upstream = socket.create_connection((parsed.hostname, parsed.port or 80), timeout=10)
            authority = target
            upstream.sendall(
                f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode("ascii")
            )
            response = bytearray()
            while b"\r\n\r\n" not in response and len(response) < 8192:
                chunk = upstream.recv(4096)
                if not chunk:
                    break
                response.extend(chunk)
            line = bytes(response).split(b"\r\n", 1)[0]
            status = line.split(b" ", 2)
            if len(status) < 2 or not status[1].isdigit() or status[1] != b"200":
                upstream.close()
                raise OSError("Внешний прокси отклонил CONNECT")
            return upstream
        host, port = _split_authority(target)
        return socket.create_connection((host, port), timeout=10)

    def _handle(self, client: socket.socket) -> None:
        try:
            client.settimeout(10)
            data = bytearray()
            while b"\r\n\r\n" not in data and len(data) < 8192:
                chunk = client.recv(4096)
                if not chunk:
                    return
                data.extend(chunk)
            head = bytes(data).split(b"\r\n\r\n", 1)[0].decode("latin1")
            first = head.split("\r\n", 1)[0]
            method, target, _ = first.split(" ", 2)
            if method != "CONNECT":
                self.errors.append(f"Неожиданный метод прокси: {method}")
                client.sendall(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n")
                return
            if not _is_public_https_target(target):
                raise OSError("CONNECT должен вести к публичному HTTPS-адресу")
            self.targets.append(target)
            upstream = self._connect_upstream(target)
            with client, upstream:
                self.tunnels.append((client.getpeername()[1], target))
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                while not self.stop.is_set():
                    readable, _, _ = select([client, upstream], [], [], 0.05)
                    for source in readable:
                        try:
                            chunk = source.recv(65536)
                        except OSError:
                            return
                        if not chunk:
                            return
                        destination = upstream if source is client else client
                        try:
                            destination.sendall(chunk)
                        except OSError:
                            return
        except OSError as error:
            self.errors.append(f"{type(error).__name__}: {error}")
        finally:
            with suppress(OSError):
                client.close()

    def close(self) -> None:
        self.stop.set()
        with suppress(OSError):
            self._listener.close()
        for item in self._sockets:
            with suppress(OSError):
                item.close()
        self.thread.join(2)
        for worker in self._threads:
            worker.join(1)


def _split_authority(authority: str) -> tuple[str, int]:
    if authority.startswith("["):
        host, _, rest = authority[1:].partition("]")
        return host, int(rest.removeprefix(":"))
    host, _, port = authority.rpartition(":")
    return host, int(port)


def _is_public_https_target(target: str) -> bool:
    try:
        host, port = _split_authority(target)
    except (ValueError, IndexError):
        return False
    if not re.fullmatch(r"(?:\[[0-9A-Fa-f:.]+\]|[0-9.]+):[0-9]{1,5}", target):
        return False
    try:
        address = ip_address(host)
    except ValueError:
        return False
    return (
        port == 443
        and address.is_global
        and not getattr(address, "is_site_local", False)
        and not address.is_multicast
        and not address.is_reserved
        and getattr(address, "ipv4_mapped", None) is None
    )


def _environment(mode: str, observer: _RecordingProxy | None) -> dict[str, str]:
    env = dict(os.environ)
    for name in PROXY_VARIABLES:
        env.pop(name, None)
    if mode == "direct":
        env["NO_PROXY"] = "*"
        env["no_proxy"] = "*"
    elif observer is not None:
        url = f"http://127.0.0.1:{observer.port}"
        env["HTTPS_PROXY"] = url
        env["https_proxy"] = url
        env["ALL_PROXY"] = url
        env["all_proxy"] = url
        env["NO_PROXY"] = "127.0.0.1,localhost"
        env["no_proxy"] = "127.0.0.1,localhost"
    return env


def _launch(
    executable: Path,
    base: Path,
    profile: str,
    env: dict[str, str],
    result: Path,
    timeout: float,
    capture: Path,
) -> dict:
    capture.mkdir(parents=True, exist_ok=True)
    with (
        (capture / "stdout.txt").open("wb") as stdout,
        (capture / "stderr.txt").open("wb") as stderr,
    ):
        process = subprocess.Popen(
            [str(executable), "-b", str(base), "-p", profile],
            cwd=base,
            env=env,
            stdout=stdout,
            stderr=stderr,
        )
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(10)
            raise
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(10)
            raise
    payload = None
    if result.is_file():
        try:
            payload = json.loads(result.read_text("utf8"))
        except (OSError, ValueError) as error:
            payload = {"ok": False, "parse_error": f"{type(error).__name__}: {error}"}
    return {
        "exit_code": code,
        "result": payload,
        "stdout": (capture / "stdout.txt").read_text("utf8", errors="replace")[-4000:],
        "stderr": (capture / "stderr.txt").read_text("utf8", errors="replace")[-4000:],
    }


def frequency_session(
    executable: Path,
    base: Path,
    candidate: Path,
    output: Path,
    phase: str,
    inputs: dict[str, Path],
    locale: str = "ru_RU",
    theme: str = "dark",
    batch_sizes: tuple[int, ...] = (),
    timeout: float = 600,
) -> dict:
    """Изолированная локальная приёмка с подтверждёнными пользователем TSV."""
    if phase not in ("install", "frequency", "restart", "network"):
        raise ValueError("Неизвестный этап приёмки.")
    accept = _accept_module()
    marker = base / ".frequency-test"
    if phase == "install":
        if any(base.iterdir()):
            raise ValueError("Для установки требуется пустой каталог.")
        marker.write_text(_sha256(candidate), encoding="ascii")
    elif marker.read_text(encoding="ascii") != _sha256(candidate):
        raise ValueError("Профиль не соответствует проверяемой сборке.")
    if phase != "install" and set(inputs) != {"bccwj-suw", "cejc-suw", "tatoeba-jpn"}:
        raise ValueError("Для проверки нужны три источника.")
    accept.profile_argument(
        sys.executable, base, create=phase == "install", locale=locale, theme=theme
    )
    addon = base / "addons21" / "atk_live"
    addon.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(DESKTOP / "live_driver.py", addon / "__init__.py")
    shutil.copyfile(DESKTOP / "web_helpers.py", addon / "web_helpers.py")
    report = output / f"{phase}-{locale}-{theme}.json"
    report.unlink(missing_ok=True)
    temp = base / "tmp"
    temp.mkdir(exist_ok=True)
    env = dict(
        os.environ,
        ANKI_SINGLE_INSTANCE_KEY=uuid4().hex,
        TOOLKIT_ARCHIVE=str(candidate),
        TOOLKIT_RESULT=str(report),
        TOOLKIT_PHASE=phase,
        TOOLKIT_BATCH_SIZES=json.dumps(batch_sizes),
        TOOLKIT_CORPORA=json.dumps({k: str(v) for k, v in inputs.items()}),
        TEMP=str(temp),
        TMP=str(temp),
        TMPDIR=str(temp),
    )
    launch = _launch(
        executable,
        base,
        accept.NAME,
        env,
        report,
        timeout * 12 if batch_sizes else timeout,
        output / f"capture-{phase}",
    )
    result = launch["result"]
    if launch["exit_code"] != 0 or not isinstance(result, dict):
        raise RuntimeError(
            f"Anki завершилась без отчёта (код {launch['exit_code']}): {launch['stderr'][-1000:]}"
        )
    if not result["ok"]:
        raise RuntimeError(result["traceback"])
    return result


def _verify_installed_files(archive: Path, folder: Path) -> None:
    def installed_files() -> set[str]:
        return {
            item.relative_to(folder).as_posix()
            for item in (folder / "vendor").rglob("*")
            if item.is_file() and "__pycache__" not in item.parts
        }

    with ZipFile(archive) as source:
        expected = {name for name in source.namelist() if name.startswith("vendor/")}
        assert installed_files() == expected, "Состав установленного vendor расходится с .ankiaddon"
        for member in source.namelist():
            if member.startswith("vendor/") or member == "__init__.py":
                assert (folder / member).read_bytes() == source.read(member), member


def _verify_routes(routes: list[dict], observer: _RecordingProxy | None) -> None:
    required = {
        "install:kanjium",
        "install:jmdict",
        "check:kanjium",
        "check:jmdict",
        "update:kanjium",
        "update:jmdict",
        "repeat",
    }
    missing = required.difference(row["action"] for row in routes)
    if missing:
        raise AssertionError(f"Нет соединений для операций {sorted(missing)}")
    tunnels = list(observer.tunnels) if observer else []
    for route in routes:
        if observer:
            if (route["peer"], route["peer_port"]) != ("127.0.0.1", observer.port):
                raise AssertionError("Соединение прошло мимо наблюдаемого прокси")
            validated = {ip_address(address) for address in route["validated"]}
            target = route.get("tunnel_target")
            if not isinstance(target, str) or not _is_public_https_target(target):
                raise AssertionError("Нет соответствующего публичного HTTPS CONNECT")
            host, port = _split_authority(target)
            if port != route["port"] or ip_address(host) not in validated:
                raise AssertionError("CONNECT не соответствует проверенному ответу DNS")
            target_index = next(
                (
                    index
                    for index, (local_port, candidate) in enumerate(tunnels)
                    if local_port == route["local_port"] and candidate == target
                ),
                None,
            )
            if target_index is None:
                raise AssertionError("Нет соответствующего публичного HTTPS CONNECT")
            tunnels.pop(target_index)
            route["target"] = target
            peer = host
        elif not ip_address(route["peer"]).is_global or route["peer_port"] != route["port"]:
            raise AssertionError("Не подтверждено прямое соединение")
        else:
            peer = route["peer"]
        if ip_address(peer) not in map(ip_address, route["validated"]):
            raise AssertionError("Адрес соединения не входит в проверенный ответ DNS")


def _verify_embedded_regression(payload: dict) -> None:
    embedded = payload.get("embedded_regression")
    if not isinstance(embedded, dict) or not isinstance(embedded.get("variants"), dict):
        raise AssertionError("Live-отчёт не содержит проверки без пригодного интерпретатора")
    runtime = payload.get("runtime", {})
    routes = payload.get("routes", [])
    actions = {route.get("action") for route in routes if isinstance(route, dict)}
    for name in ("empty", "missing", "unusable"):
        variant = embedded["variants"].get(name)
        if (
            not isinstance(variant, dict)
            or not variant.get("ok")
            or not variant.get("addresses")
            or f"embedded:{name}" not in actions
        ):
            raise AssertionError(f"Не подтверждена работа без интерпретатора: {name}")
        if runtime.get("platform") == "win32":
            system_dns = variant.get("system_dns")
            if not isinstance(system_dns, list) or not any(
                isinstance(row, dict) and _hostname(str(row.get("host", ""))) for row in system_dns
            ):
                raise AssertionError(f"Не подтверждён системный resolver: {name}")


def _verify_progress_phases(action: str, observed: object) -> None:
    order = ("download", "validate", "import")
    if (
        not isinstance(observed, list)
        or not observed
        or observed[-1] != "import"
        or observed != [phase for phase in order if phase in observed]
    ):
        raise AssertionError(f"Непоследовательные фазы индексации {action}: {observed}")


def _hostname(host: str) -> bool:
    name = host.rstrip(".")
    if not name or ":" in name or all(char in "0123456789." for char in name):
        return False
    try:
        ip_address(name)
    except ValueError:
        return "." in name
    return False


def _run_mode(
    *,
    executable: Path,
    candidate: Path,
    candidate_sha: str,
    version: str,
    expected_version: int,
    mode: str,
    output: Path,
    workroot: Path,
    timeout: float,
    keep_workdir: bool,
    upstream_proxy: str | None,
) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    work: Path | None = None
    observer: _RecordingProxy | None = None
    evidence: dict = {
        "schema": 1,
        "mode": mode,
        "stage": "prepare",
        "anki_exe": str(executable),
        "candidate": {
            "path": str(candidate),
            "sha256": candidate_sha,
            "version": version,
            "expected_anki": expected_version,
        },
        "profile": {"base": None, "name": PROFILE},
        "proxy_route": {
            "observer": None,
            "upstream": None,
        },
        "phase_install": {},
        "phase_run": {},
    }
    try:
        evidence["stage"] = "upstream"
        upstream = _upstream_proxy(upstream_proxy) if mode == "proxy" else None
        evidence["proxy_route"]["upstream"] = upstream
        evidence["stage"] = "prepare"
        work = Path(tempfile.mkdtemp(prefix=mode + "-", dir=workroot))
        base = work / "base"
        evidence["profile"]["base"] = str(base)
        base.mkdir(parents=True)
        temp = work / "tmp"
        temp.mkdir()
        evidence["stage"] = "profile"
        _create_profile(base, PROFILE)
        addon = base / "addons21" / "atk_live"
        addon.mkdir(parents=True)
        evidence["stage"] = "addon"
        shutil.copyfile(DESKTOP / "live_driver.py", addon / "__init__.py")
        shutil.copyfile(DESKTOP / "web_helpers.py", addon / "web_helpers.py")
        capture = output / f"capture-{mode}"
        capture.mkdir(exist_ok=True)
        if mode == "proxy":
            evidence["stage"] = "observer"
            observer = _RecordingProxy(upstream)
            evidence["proxy_route"]["observer"] = f"http://127.0.0.1:{observer.port}"
        evidence["stage"] = "install"
        result_install = work / "install.json"
        env = _environment(mode, None)
        env["TEMP"] = env["TMP"] = str(temp)
        env["TMPDIR"] = str(temp)
        env.update(
            TOOLKIT_PHASE="install",
            TOOLKIT_ARCHIVE=str(candidate),
            TOOLKIT_RESULT=str(result_install),
            ANKI_SINGLE_INSTANCE_KEY=uuid4().hex,
        )
        install = _launch(
            executable, base, PROFILE, env, result_install, timeout, capture / "install"
        )
        evidence["phase_install"] = install
        _assert_ok(install, "установка дополнения")
        assert install["result"].get("archive_sha256") == candidate_sha

        if mode == "proxy":
            assert observer is not None
            env = _environment(mode, observer)
        else:
            env = _environment(mode, None)
        evidence["stage"] = "run"
        env["TEMP"] = env["TMP"] = str(temp)
        env["TMPDIR"] = str(temp)
        result_run = work / "run.json"
        env.update(
            TOOLKIT_PHASE="run",
            TOOLKIT_ARCHIVE=str(candidate),
            TOOLKIT_RESULT=str(result_run),
            ANKI_SINGLE_INSTANCE_KEY=uuid4().hex,
        )
        run = _launch(executable, base, PROFILE, env, result_run, timeout * 2, capture / "run")
        evidence["phase_run"] = run
        _assert_ok(run, "сетевая установка словарей")
        payload = run["result"]
        evidence["stage"] = "verify"
        # Через пять секунд без обслуживания очереди сообщений Windows считает окно зависшим.
        if payload["qt_max_gap_ms"] >= 5000:
            raise AssertionError(f"Окно Anki не отвечало {payload['qt_max_gap_ms']} мс")
        runtime = payload.get("runtime", {})
        assert runtime.get("aqt") is not None and runtime.get("anki") is not None
        for name in ("aqt", "anki"):
            actual = runtime.get(name)
            if not isinstance(actual, str) or actual.count(".") < 1:
                raise AssertionError(f"Не удалось определить версию {name}: {actual!r}")
            point = _package_module().point(actual)
            if point != expected_version:
                raise AssertionError(
                    f"Версия {name} {actual} расходится с закреплением {expected_version}"
                )
        _verify_embedded_regression(payload)
        phases = payload.get("progress_phases", {})
        for action in ("install:kanjium", "install:jmdict"):
            observed = phases.get(action, []) if isinstance(phases, dict) else []
            _verify_progress_phases(action, observed)
        folder = base / "addons21" / PACKAGE
        _verify_installed_files(candidate, folder)
        module = Path(payload["module"])
        assert module.is_relative_to(folder), module
        assert payload.get("dictionaries", {}).get("kanjium", {}).get("state") == "installed"
        assert payload.get("dictionaries", {}).get("jmdict", {}).get("state") == "installed"
        assert payload.get("lookup", {}).get("pitch_status") == "match"
        assert payload.get("lookup", {}).get("readings_status") == "found"
        _verify_routes(payload["routes"], observer)
        if mode == "proxy":
            assert observer is not None
            evidence["proxy_route"].update(
                {
                    "targets": list(observer.targets),
                    "connections": len(observer.targets),
                    "errors": list(observer.errors),
                    "all_targets_public_https": all(
                        _is_public_https_target(target) for target in observer.targets
                    ),
                }
            )
            if not observer.targets:
                raise AssertionError("Live-запросы не прошли через наблюдаемый прокси")
            if not all(_is_public_https_target(target) for target in observer.targets):
                raise AssertionError("CONNECT выполнялся не к публичному HTTPS-адресу")
            if observer.errors:
                evidence["proxy_route"]["nonfatal_errors"] = list(observer.errors)
        evidence["ok"] = True
        evidence["stage"] = "complete"
        return evidence
    except BaseException as error:
        evidence["ok"] = False
        evidence["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        if observer is not None:
            observer.close()
            if not evidence["proxy_route"].get("targets"):
                evidence["proxy_route"]["targets"] = list(observer.targets)
                evidence["proxy_route"]["errors"] = list(observer.errors)
        (output / f"live-{mode}.json").write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2), "utf8"
        )
        if evidence.get("ok") and not keep_workdir and work is not None:
            shutil.rmtree(work, ignore_errors=True)


def _assert_ok(launch: dict, phase: str) -> None:
    result = launch.get("result")
    if launch.get("exit_code") != 0 or not isinstance(result, dict) or not result.get("ok"):
        raise AssertionError(
            f"Этап «{phase}» завершился неудачно: exit={launch.get('exit_code')}, "
            f"result={json.dumps(result, ensure_ascii=False)[:1500]}, "
            f"stderr={launch.get('stderr', '')[-1000:]}"
        )


class _Parser(argparse.ArgumentParser):
    def format_help(self, *args, **kwargs):
        return super().format_help(*args, **kwargs).replace("usage: ", "использование: ", 1)

    def error(self, message):
        option = next(
            (key for key in self._option_string_actions if message.startswith(f"argument {key}:")),
            None,
        )
        detail = (
            f"проверьте значение {option}"
            if option
            else "проверьте каталог кандидата и ключи запуска"
        )
        self.exit(2, f"Ошибка аргументов: {detail}. Справка: --help\n")


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description=__doc__, add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help", help="показать справку и выйти")
    parser._positionals.title = "позиции"
    parser._optionals.title = "ключи"
    parser.add_argument(
        "folder",
        type=Path,
        help="каталог кандидата с .ankiaddon, .whl, .tar.gz и SHA256SUMS",
    )
    parser.add_argument("--anki-exe", help="путь к установленному Anki.exe")
    parser.add_argument(
        "--mode",
        choices=("direct", "proxy", "both"),
        default="both",
        help="маршрут проверки: напрямую, через прокси или оба",
    )
    parser.add_argument("--output", type=Path, help="каталог результатов live-приёмки")
    parser.add_argument("--workdir", type=Path, help="каталог изолированных base/профилей")
    parser.add_argument(
        "--timeout",
        type=float,
        default=300,
        help="время ожидания установки в секундах, для прогона — вдвое больше",
    )
    parser.add_argument(
        "--keep-workdir", action="store_true", help="сохранить временный профиль после успеха"
    )
    parser.add_argument("--upstream-proxy", help="внешний HTTP CONNECT-прокси без аутентификации")
    parser.add_argument(
        "--frequency",
        action="store_true",
        help="выполнить частотную приёмку в изолированном Anki",
    )
    parser.add_argument(
        "--corpora",
        type=Path,
        nargs=3,
        metavar=("BCCWJ", "CEJC", "TATOEBA"),
        help="проверенные TSV BCCWJ1, CEJC и японской выгрузки Tatoeba",
    )
    parser.add_argument(
        "--network",
        action="store_true",
        help="в частотной приёмке дополнительно скачать корпуса с официальных серверов",
    )
    parser.add_argument(
        "--locale",
        choices=("ru_RU", "en_US", "zh_CN"),
        default="ru_RU",
        help="язык интерфейса для частотной приёмки",
    )
    parser.add_argument(
        "--theme",
        choices=("light", "dark"),
        default="dark",
        help="тема Anki для частотной приёмки",
    )
    parser.add_argument(
        "--batch-sizes",
        nargs="+",
        type=int,
        default=[],
        help="Объёмы замеров в изолированной частотной приёмке",
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("argument --timeout:")
    folder = args.folder.resolve()
    package_addon = _package_module()
    package_addon.verify(folder)
    (candidate,) = folder.glob("*.ankiaddon")
    version = package_addon.version()
    bounds = package_addon.bounds()
    expected = package_addon.desktop(DESKTOP)
    try:
        import_module("aqt")
    except ImportError as error:
        raise SystemExit(
            "live.py запускается из окружения tests/e2e/desktop "
            "(aqt для создания изолированного профиля)."
        ) from error
    from importlib.metadata import version as metadata_version

    if package_addon.point(metadata_version("aqt")) != expected:
        raise SystemExit(
            f"Окружение live.py содержит aqt {metadata_version('aqt')}, "
            f"ожидается закрепление {expected}"
        )
    executable = _find_anki(args.anki_exe)
    output = (args.output or folder.parent / "live-diagnostics").resolve() / uuid4().hex[:12]
    workroot = _work_directory(args.workdir)
    output.mkdir(parents=True)
    workroot.mkdir(parents=True, exist_ok=True)
    if args.frequency:
        if not args.corpora:
            parser.error("argument --frequency: укажите --corpora BCCWJ CEJC TATOEBA")
        paths = [path.resolve() for path in args.corpora]
        if any(not path.is_file() for path in paths):
            parser.error("argument --corpora: файл не найден")
        inputs: dict[str, Path] = {}
        for key, path in zip(("bccwj-suw", "cejc-suw", "tatoeba-jpn"), paths, strict=True):
            inputs[key] = path
        bases: list[Path] = []
        succeeded = False
        try:
            local = workroot / ("frequency-" + uuid4().hex[:12])
            local.mkdir(parents=True)
            bases.append(local)
            local_out = output / "local"
            local_out.mkdir()
            for phase in ("install", "frequency", "restart"):
                result = frequency_session(
                    executable,
                    local,
                    candidate,
                    local_out,
                    phase,
                    {} if phase == "install" else inputs,
                    args.locale,
                    args.theme,
                    tuple(args.batch_sizes) if phase == "frequency" else (),
                    timeout=args.timeout,
                )
                print(
                    json.dumps(
                        {"phase": phase, "ok": True, "result": result},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            if args.network:
                network = workroot / ("frequency-network-" + uuid4().hex[:12])
                network.mkdir(parents=True)
                bases.append(network)
                network_out = output / "network"
                network_out.mkdir()
                frequency_session(
                    executable,
                    network,
                    candidate,
                    network_out,
                    "install",
                    {},
                    args.locale,
                    args.theme,
                    timeout=args.timeout,
                )
                result = frequency_session(
                    executable,
                    network,
                    candidate,
                    network_out,
                    "network",
                    inputs,
                    args.locale,
                    args.theme,
                    timeout=args.timeout,
                )
                print(
                    json.dumps(
                        {"phase": "network", "ok": True, "result": result},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
            print(json.dumps({"mode": "frequency", "ok": True, "output": str(output)}))
            succeeded = True
            return 0
        except Exception as error:
            print(
                json.dumps(
                    {"mode": "frequency", "ok": False, "error": f"{type(error).__name__}: {error}"},
                    ensure_ascii=False,
                ),
                flush=True,
            )
            return 1
        finally:
            if succeeded and not args.keep_workdir:
                for base in bases:
                    shutil.rmtree(base, ignore_errors=True)
    modes = ("direct", "proxy") if args.mode == "both" else (args.mode,)
    candidate_sha = _sha256(candidate)
    with ZipFile(candidate) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    if (manifest["min_point_version"], manifest["max_point_version"]) != bounds:
        raise SystemExit("Границы манифеста .ankiaddon не совпадают с закреплениями проекта")
    exit_code = 0
    for mode in modes:
        try:
            evidence = _run_mode(
                executable=executable,
                candidate=candidate,
                candidate_sha=candidate_sha,
                version=version,
                expected_version=expected,
                mode=mode,
                output=output,
                workroot=workroot,
                timeout=args.timeout,
                keep_workdir=args.keep_workdir,
                upstream_proxy=args.upstream_proxy,
            )
            print(
                json.dumps({"mode": mode, "ok": evidence["ok"], "output": str(output)}), flush=True
            )
        except Exception as error:
            exit_code = 1
            print(
                json.dumps(
                    {"mode": mode, "ok": False, "error": f"{type(error).__name__}: {error}"},
                    ensure_ascii=False,
                ),
                flush=True,
            )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
