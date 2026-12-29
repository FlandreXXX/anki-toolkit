"""Проверка дистрибутива и атомарная смена активной установки."""

import hashlib
import json
import ntpath
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PureWindowsPath
from threading import Event, Thread
from uuid import uuid4

from .transport import CANCELLED_MESSAGE, CHUNK, AudioError, Notify, Progress, download, request

ENGINE_ID = "1b4a5014-d9fd-11ee-b97d-83c170a68ed3"
REPO = "Aivis-Project/AivisSpeech-Engine"
ENGINE_MAJOR = 1
ENGINE_MINOR = 3
ENGINE_MIN_PATCH = 1
ENGINE_SERIES = f"{ENGINE_MAJOR}.{ENGINE_MINOR}"
ENGINE_MIN_VERSION = f"{ENGINE_SERIES}.{ENGINE_MIN_PATCH}"
ENGINE_REQUIREMENT = f"AivisSpeech Engine {ENGINE_SERIES}.x от {ENGINE_MIN_VERSION}"
_VERSION_RE = re.compile(rf"{ENGINE_MAJOR}\.{ENGINE_MINOR}\.([1-9]\d*)")
RUN = "run.exe" if os.name == "nt" else "run"
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CHECKSUM_SUFFIX = ".sha256"
STAGING_PREFIX = "staging-"
MAX_ARCHIVE = 1024**3
MAX_ARCHIVE_ENTRIES = 50_000
MAX_UNPACKED_SIZE = 4 * 1024**3
ENGINE_HELP_TIMEOUT = 60
ARCHIVER_TIMEOUT = 300


def root() -> Path:
    return Path.home() / ".anki-toolkit" / "audio"


def save(path: Path, data: object) -> None:
    tmp = path.with_name(uuid4().hex)
    try:
        tmp.write_text(json.dumps(data), encoding="utf8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def compatible(version: object) -> bool:
    if not isinstance(version, str):
        return False
    match = _VERSION_RE.fullmatch(version)
    return bool(match and int(match[1]) >= ENGINE_MIN_PATCH)


def pointer(marker_name: str = "current") -> Path | None:
    marker = root() / marker_name
    if not marker.exists():
        return None
    name = json.loads(marker.read_text("utf8"))
    path = root() / name if isinstance(name, str) else None
    if path is None or name != path.name or not valid(path):
        raise AudioError("integrity", "Недействительный указатель установки")
    return path


def active(marker_name: str = "current") -> Path | None:
    path = pointer(marker_name)
    if path is not None and not owned(path):
        if marker_name == "previous":
            return None
        raise AudioError("integrity", "Недействительный указатель установки")
    return path


def locations() -> list[Path]:
    if sys.platform == "win32":
        return [
            Path(os.environ[key]) / sub / "AivisSpeech" / "AivisSpeech-Engine" / RUN
            for key, sub in (("LOCALAPPDATA", "Programs"), ("ProgramFiles", ""))
            if key in os.environ
        ]
    if sys.platform == "darwin":
        return [
            base / "AivisSpeech.app/Contents/Resources/AivisSpeech-Engine" / RUN
            for base in (Path("/Applications"), Path.home() / "Applications")
        ]
    return [
        Path("/opt/AivisSpeech/AivisSpeech-Engine") / RUN,
        Path.home() / ".local/share/AivisSpeech/AivisSpeech-Engine" / RUN,
    ]


def discover(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit)
    if folder := active():
        return folder / RUN
    for path in locations():
        if not path.is_file():
            continue
        try:
            inspect(path)
        except (OSError, ValueError, TypeError, KeyError, AudioError):
            continue
        return path
    return None


def fingerprint(folder: Path, cancel: Event | None = None) -> str:
    digest = hashlib.sha256()
    base = folder.resolve()
    entries = []
    for path in folder.rglob("*"):
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        entries.append(path)
    for path in sorted(entries):
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        if path.is_junction():
            raise AudioError("integrity", "Ссылка за пределы установки")
        target = path.resolve(strict=True)
        if not target.is_relative_to(base):
            raise AudioError("integrity", "Ссылка за пределы установки")
        relative = path.relative_to(folder).as_posix()
        if path.is_symlink():
            digest.update(
                relative.encode()
                + b"\0link\0"
                + target.relative_to(base).as_posix().encode()
                + b"\0"
            )
        elif path.is_file():
            digest.update(relative.encode() + b"\0")
            with path.open("rb") as stream:
                file_hash = hashlib.sha256()
                while chunk := stream.read(CHUNK):
                    if cancel is not None and cancel.is_set():
                        raise AudioError("closed", CANCELLED_MESSAGE)
                    file_hash.update(chunk)
                if cancel is not None and cancel.is_set():
                    raise AudioError("closed", CANCELLED_MESSAGE)
            digest.update(file_hash.digest())
    return digest.hexdigest()


def _engine_manifest(resolved: Path) -> dict[str, str]:
    manifest = json.loads((resolved / "engine_manifest.json").read_text("utf8"))
    if manifest["uuid"] != ENGINE_ID or not compatible(manifest["version"]):
        raise AudioError("incompatible", f"Требуется {ENGINE_REQUIREMENT}")
    return manifest


def _is_managed(resolved: Path) -> bool:
    current = active()
    try:
        previous = pointer("previous")
    except AudioError:
        previous = None
    return (
        (current is not None and resolved == current.resolve())
        or (previous is not None and resolved == previous.resolve())
        or owned(resolved)
    )


def _verify_fingerprint(resolved: Path, cancel: Event | None = None) -> None:
    try:
        expected = resolved.with_suffix(CHECKSUM_SUFFIX).read_text("ascii")
    except (OSError, UnicodeError) as exc:
        raise AudioError(
            "integrity",
            "Файлы движка изменены или отпечаток отсутствует. Повторите audio install",
        ) from exc
    if fingerprint(resolved, cancel) != expected:
        raise AudioError("integrity", "Файлы движка изменены. Повторите audio install")


def _probe(resolved: Path, cancel: Event | None) -> tuple[bytes, int]:
    process = subprocess.Popen(
        ["run", "--help"],
        executable=resolved / RUN,
        cwd=resolved,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=FLAGS,
    )
    deadline = time.monotonic() + ENGINE_HELP_TIMEOUT
    output: list[bytes] = []

    def drain() -> None:
        if process.stdout is not None:
            output.append(process.stdout.read())

    reader = Thread(target=drain, daemon=True)
    reader.start()
    try:
        while process.poll() is None:
            if cancel is not None and cancel.is_set():
                raise AudioError("closed", CANCELLED_MESSAGE)
            if time.monotonic() >= deadline:
                raise AudioError("runtime", "Ошибка доступа к ресурсу (TimeoutExpired)")
            wait = 0.05
            if cancel is not None:
                cancel.wait(wait)
            else:
                time.sleep(wait)
        reader.join(timeout=max(0.0, deadline - time.monotonic()))
        if reader.is_alive():
            raise AudioError("runtime", "Ошибка доступа к ресурсу (TimeoutExpired)")
        return b"".join(output), process.returncode
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        reader.join(timeout=0.5)
        if process.stdout is not None:
            process.stdout.close()


def inspect(
    path: Path | None, *, probe: bool = False, cancel: Event | None = None
) -> dict[str, str]:
    if path is None or not path.is_file() or path.name != RUN or path.is_symlink():
        raise AudioError("missing", f"Укажите {RUN} или выполните audio install")
    resolved = path.parent.resolve()
    manifest = _engine_manifest(resolved)
    managed = _is_managed(resolved)
    if probe:
        if managed:
            _verify_fingerprint(resolved, cancel)
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        output, code = _probe(resolved, cancel)
        if cancel is not None and cancel.is_set():
            raise AudioError("closed", CANCELLED_MESSAGE)
        if code or b"--cpu_num_threads" not in output:
            raise AudioError("dependency", "Проверьте системные библиотеки и архитектуру движка")
    return {
        "executable": str(path),
        "version": manifest["version"],
        "installation": "managed" if managed else "existing",
    }


def target() -> str:
    system = {"Darwin": "macOS"}.get(platform.system(), platform.system())
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine, machine)
    return f"{system}-{arch}"


def layout(listing: str) -> int:
    total = 0
    seen = set()
    links = set()
    for entry in listing.strip().split("\n\n"):
        fields = {
            k: v for k, sep, v in (line.partition(" = ") for line in entry.splitlines()) if sep
        }
        name = fields["Path"]
        path = PureWindowsPath(name)
        if (
            path.anchor
            or "//" in name.replace("\\", "/")
            or ".." in path.parts
            or ":" in name
            or ntpath.isreserved(name)
            or path in seen
            or len(seen) >= MAX_ARCHIVE_ENTRIES
            or path.parts[0] != target()
            or any(p.endswith((" ", ".")) for p in path.parts)
        ):
            raise AudioError("archive", "Недопустимый путь в архиве")
        if (
            "Symbolic Link" in fields
            or "Hard Link" in fields
            or " lr" in fields.get("Attributes", "")
        ):
            links.add(path)
        seen.add(path)
        size = int(fields["Size"])
        if size < 0 or total + size > MAX_UNPACKED_SIZE:
            raise AudioError("archive", "Превышен размер распакованного движка")
        total += size
    if any(link in links for path in seen for link in path.parents):
        raise AudioError("archive", "Запись в каталог через ссылку запрещена")
    return total


def unpack(tool: str, archive: Path) -> Path:
    def run(*args: str) -> str:
        result = subprocess.run(
            ["7z", *args, "-sccUTF-8", archive],
            executable=tool,
            capture_output=True,
            timeout=ARCHIVER_TIMEOUT,
            creationflags=FLAGS,
            stdin=subprocess.DEVNULL,
        )
        if result.returncode:
            raise AudioError("archive", "Ошибка 7-Zip. Проверьте версию и свободное место")
        return result.stdout.decode("utf8").replace("\r\n", "\n")

    required = layout(run("l", "-slt", "-ba"))
    if shutil.disk_usage(archive.parent).free < required:
        raise AudioError("space", "Недостаточно места для распаковки")
    destination = archive.parent / "extracted"
    run("x", "-y", "-bb0", f"-o{destination}")
    extracted = destination / target()
    if extracted.is_symlink() or extracted.is_junction():
        raise AudioError("archive", "Корневой каталог не может быть ссылкой")
    return extracted


def release(folder: Path, notify: Notify) -> Path:
    data = request(
        f"https://api.github.com/repos/{REPO}/releases/latest",
        public=True,
        operation="release",
    )
    tag = data["tag_name"]
    if data["draft"] or data["prerelease"] or not compatible(tag):
        raise AudioError("release", f"Нет проверенной стабильной версии в ветке {ENGINE_SERIES}.x")
    base = f"AivisSpeech-Engine-{target()}-{tag}.7z."
    assets = {a["name"]: a for a in data["assets"]}
    if base + "txt" not in assets:
        raise AudioError("platform", f"Нет сборки {target()}. Укажите совместимый движок")

    def fetch(name: str, limit: int) -> Path:
        asset = assets[name]
        url = asset["browser_download_url"]
        digest = asset["digest"]
        if (
            url != f"https://github.com/{REPO}/releases/download/{tag}/{name}"
            or not digest
            or not re.fullmatch("sha256:[0-9a-f]{64}", digest)
        ):
            raise AudioError("release", "Не подтверждены источник и SHA-256 релиза")
        path = folder / name
        download(url, path, notify, digest=digest[7:], size=asset["size"], limit=limit)
        return path

    names = fetch(base + "txt", 65536).read_text("utf8").splitlines()
    if not names or names != [base + f"{i:03d}" for i in range(1, len(names) + 1)]:
        raise AudioError("release", "Неверный перечень частей")
    remaining = MAX_ARCHIVE
    for name in names:
        remaining -= fetch(name, remaining).stat().st_size
    return folder / names[0]


def valid(folder: Path) -> bool:
    return (
        (folder.parent == root() or folder.parent.resolve() == root().resolve())
        and bool(re.fullmatch("runtime-[0-9a-f]{32}", folder.name))
        and not folder.is_symlink()
        and not folder.is_junction()
    )


def owned(folder: Path) -> bool:
    return valid(folder) and folder.with_suffix(CHECKSUM_SUFFIX).is_file()


def discard(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)
    folder.with_suffix(CHECKSUM_SUFFIX).unlink(missing_ok=True)


def remove(folder: Path) -> None:
    if not owned(folder):
        raise AudioError("ownership", "Каталог не принадлежит Toolkit")
    discard(folder)


def finish_update(*, rollback: bool) -> None:
    previous = active("previous")
    current = active()
    if previous and current:
        if rollback:
            save(root() / "current", previous.name)
        if previous != current:
            remove(current if rollback else previous)
        (root() / "previous").unlink()
    elif not previous and (root() / "previous").exists():
        (root() / "previous").unlink()


def install(notify: Notify) -> dict[str, str]:
    tool = shutil.which("7zz") or shutil.which("7z")
    if not tool:
        raise AudioError("dependency", "Установите 7-Zip и добавьте 7zz или 7z в PATH")
    _cleanup_orphans()
    old = active()
    with tempfile.TemporaryDirectory(dir=root(), prefix=STAGING_PREFIX) as temp:
        archive = release(Path(temp), notify)
        notify(Progress("Распаковка и проверка"))
        folder = unpack(tool, archive)
        signature = fingerprint(folder)
        info = inspect(folder / RUN, probe=True)
        if not archive.name.endswith(f"-{info['version']}.7z.001"):
            raise AudioError("integrity", "Версия манифеста расходится с релизом")
        new = root() / ("runtime-" + uuid4().hex)
        new.with_suffix(CHECKSUM_SUFFIX).write_text(signature, "ascii")
        folder.rename(new)
        previous = active("previous")
        if old and not previous:
            save(root() / "previous", old.name)
        save(root() / "current", new.name)
    if previous and old and previous != old:
        remove(old)
    return inspect(new / RUN)


def _referenced() -> set[str] | None:
    refs = set()
    for name in ("current", "previous"):
        path = root() / name
        if not path.exists():
            continue
        try:
            value = json.loads(path.read_text("utf8"))
        except (OSError, ValueError):
            return None
        if not isinstance(value, str):
            return None
        refs.add(value)
    return refs


def _cleanup_orphans() -> None:
    refs = _referenced()
    if refs is None:
        return
    for entry in root().iterdir():
        staging = entry.name.startswith(STAGING_PREFIX) and entry.is_dir()
        if staging and not entry.is_symlink() and not entry.is_junction():
            shutil.rmtree(entry, ignore_errors=True)
        elif entry.is_dir() and owned(entry) and entry.name not in refs:
            try:
                remove(entry)
            except OSError:
                continue
