"""Live-приёмка сетевой установки словарей в официальном Anki Desktop.

Сценарий использует незатронутый рабочий профиль: изолированные base и профиль
создаются в отдельном каталоге, дополнение ставится только через штатный менеджер
Anki из поставляемого `.ankiaddon`, затем окно Anki Toolkit устанавливает Kanjium и
JMdict реальными HTTPS-запросами через встроенный Python.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
from contextlib import suppress
from importlib import import_module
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
    ProfileManager = import_module("aqt.profiles").ProfileManager

    manager = ProfileManager(base)
    manager.setupMeta()
    manager.set_update_check(False)
    manager.set_check_for_addon_updates(False)
    manager.setLang("ru_RU")
    manager.create(name)
    manager.addonFolder()
    manager.db.close()


def _sanitized_proxy(value: str) -> str | None:
    if not value:
        return None
    parsed = urlsplit(value if "://" in value else "http://" + value)
    if not parsed.hostname:
        return None
    return f"{parsed.scheme or 'http'}://{parsed.hostname}:{parsed.port or ''}"


def _upstream_proxy(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    for name in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name)
        if value:
            parsed = urlsplit(value if "://" in value else "http://" + value)
            if parsed.scheme == "http" and parsed.hostname:
                return _sanitized_proxy(value)
    if sys.platform == "win32":
        try:
            import winreg
        except ImportError:
            import urllib.request

            return _sanitized_proxy(urllib.request.getproxies().get("https", ""))
        with suppress(OSError):
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            )
            try:
                enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
                server = str(winreg.QueryValueEx(key, "ProxyServer")[0]).strip()
            finally:
                key.Close()
            if enabled and server:
                for part in server.split(";"):
                    protocol, _, address = part.partition("=")
                    if protocol.lower() in {"https", "http"} and address:
                        value = address if "://" in address else "http://" + address
                        return _sanitized_proxy(value)
                if "=" not in server:
                    value = server if "://" in server else "http://" + server
                    return _sanitized_proxy(value)
    return None


class _RecordingProxy:
    """Наблюдаемый HTTP CONNECT-прокси для подтверждения фактического маршрута."""

    def __init__(self, upstream: str | None) -> None:
        self.upstream = upstream
        self.targets: list[str] = []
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
                raise OSError("Неподдерживаемый upstream-прокси")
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
                raise OSError(f"Upstream-прокси отклонил CONNECT: {line[:80]!r}")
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
            self.targets.append(target)
            upstream = self._connect_upstream(target)
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            with client, upstream:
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


def _is_numeric_target(target: str) -> bool:
    try:
        host, port = _split_authority(target)
    except (ValueError, IndexError):
        return False
    if not re.fullmatch(r"[0-9]{1,5}", str(port)):
        return False
    try:
        socket.inet_pton(socket.AF_INET, host)
    except OSError:
        try:
            socket.inet_pton(socket.AF_INET6, host)
        except OSError:
            return False
    return True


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
    upstream: str | None,
) -> dict:
    work = workroot / f"work-{mode}"
    if work.exists():
        shutil.rmtree(work)
    base = work / "base"
    base.mkdir(parents=True)
    temp = work / "tmp"
    temp.mkdir()
    _create_profile(base, PROFILE)
    addon = base / "addons21" / "atk_live"
    addon.mkdir(parents=True)
    shutil.copyfile(DESKTOP / "live_driver.py", addon / "__init__.py")
    output.mkdir(parents=True, exist_ok=True)
    capture = output / f"capture-{mode}"
    capture.mkdir(exist_ok=True)
    observer = _RecordingProxy(upstream) if mode == "proxy" else None
    evidence: dict = {
        "schema": 1,
        "mode": mode,
        "anki_exe": str(executable),
        "candidate": {
            "path": str(candidate),
            "sha256": candidate_sha,
            "version": version,
            "expected_anki": expected_version,
        },
        "profile": {"base": str(base), "name": PROFILE},
        "proxy_route": {
            "observer": f"http://127.0.0.1:{observer.port}" if observer else None,
            "upstream": _sanitized_proxy(upstream or "") if upstream else None,
        },
        "phase_install": {},
        "phase_run": {},
    }
    try:
        result_install = work / "install.json"
        env = _environment(mode, None)
        env["TEMP"] = env["TMP"] = str(temp)
        env["TMPDIR"] = str(temp)
        env.update(
            TOOLKIT_PHASE="install",
            TOOLKIT_ARCHIVE=str(candidate),
            TOOLKIT_RESULT=str(result_install),
            TOOLKIT_INSTALL_LABEL="Установить",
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
        env["TEMP"] = env["TMP"] = str(temp)
        env["TMPDIR"] = str(temp)
        result_run = work / "run.json"
        env.update(
            TOOLKIT_PHASE="run",
            TOOLKIT_ARCHIVE=str(candidate),
            TOOLKIT_RESULT=str(result_run),
            TOOLKIT_INSTALL_LABEL="Установить",
            ANKI_SINGLE_INSTANCE_KEY=uuid4().hex,
        )
        run = _launch(executable, base, PROFILE, env, result_run, timeout * 2, capture / "run")
        evidence["phase_run"] = run
        _assert_ok(run, "сетевая установка словарей")
        payload = run["result"]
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
        if payload.get("runtime", {}).get("executable") != "":
            evidence["runtime_note"] = "sys.executable непустой; embedded-режим отдельно не доказан"
        folder = base / "addons21" / PACKAGE
        _verify_installed_files(candidate, folder)
        module = Path(payload["module"])
        assert module.is_relative_to(folder), module
        assert payload.get("dictionaries", {}).get("kanjium", {}).get("state") == "installed"
        assert payload.get("dictionaries", {}).get("jmdict", {}).get("state") == "installed"
        assert payload.get("lookup", {}).get("pitch_status") == "match"
        assert payload.get("lookup", {}).get("readings_status") == "found"
        if mode == "proxy":
            assert observer is not None
            evidence["proxy_route"].update(
                {
                    "targets": list(observer.targets),
                    "connections": len(observer.targets),
                    "errors": list(observer.errors),
                    "all_targets_numeric": all(
                        _is_numeric_target(target) for target in observer.targets
                    ),
                }
            )
            if not observer.targets:
                raise AssertionError("Live-запросы не прошли через наблюдаемый прокси")
            if not all(_is_numeric_target(target) for target in observer.targets):
                raise AssertionError("CONNECT выполнялся не к проверенному числовому адресу")
            if observer.errors:
                evidence["proxy_route"]["nonfatal_errors"] = list(observer.errors)
        evidence["ok"] = True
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
        if evidence.get("ok") and not keep_workdir:
            shutil.rmtree(work, ignore_errors=True)


def _assert_ok(launch: dict, phase: str) -> None:
    result = launch.get("result")
    if launch.get("exit_code") != 0 or not isinstance(result, dict) or not result.get("ok"):
        raise AssertionError(
            f"Этап «{phase}» завершился неудачно: exit={launch.get('exit_code')}, "
            f"result={json.dumps(result, ensure_ascii=False)[:1500]}, "
            f"stderr={launch.get('stderr', '')[-1000:]}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="каталог кандидата с .ankiaddon и SHA256SUMS")
    parser.add_argument("--anki-exe", help="путь к установленному Anki.exe")
    parser.add_argument("--mode", choices=("direct", "proxy", "both"), default="both")
    parser.add_argument("--output", type=Path, help="каталог результатов live-приёмки")
    parser.add_argument("--workdir", type=Path, help="каталог изолированных base/профилей")
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--keep-workdir", action="store_true")
    parser.add_argument(
        "--upstream-proxy", help="HTTP CONNECT-прокси для цепочки наблюдаемого прокси"
    )
    args = parser.parse_args(argv)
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
    output = (args.output or folder.parent / "live-diagnostics").resolve()
    workroot = (args.workdir or output / "work").resolve()
    output.mkdir(parents=True, exist_ok=True)
    workroot.mkdir(parents=True, exist_ok=True)
    modes = ("direct", "proxy") if args.mode == "both" else (args.mode,)
    candidate_sha = _sha256(candidate)
    with ZipFile(candidate) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    if (manifest["min_point_version"], manifest["max_point_version"]) != bounds:
        raise SystemExit("Границы манифеста .ankiaddon не совпадают с закреплениями проекта")
    upstream = _upstream_proxy(args.upstream_proxy)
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
                upstream=upstream,
            )
            print(
                json.dumps({"mode": mode, "ok": evidence["ok"], "output": str(output)}), flush=True
            )
        except BaseException as error:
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
