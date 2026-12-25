"""Локальная установка проверенных колёс для Python внутри Anki."""

import logging
import os
import platform
import shutil
import sys
import sysconfig
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory, TemporaryFile, mkdtemp
from threading import Lock
from typing import Any
from zipfile import ZipFile

from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind, Operation
from anki_toolkit.dictionaries.network import PublicTransport

SUDACHIPY_VERSION = "0.7.0"
SUDACHIDICT_VERSION = "20261015"
_VERSIONS = (SUDACHIPY_VERSION, SUDACHIDICT_VERSION)
_WHEELS = {
    "core": (
        "https://files.pythonhosted.org/packages/3d/6a/9dddc36e33ff7f86e394315a77b90d0f41bfd161e011d77a8397662d53e0/"
        f"sudachidict_core-{SUDACHIDICT_VERSION}-py3-none-any.whl",
        "6d7774b518e64c88a0578975d569590b3dae3b3c834f166486aa611879ee9d98",
        76937301,
    ),
    "darwin": (
        "https://files.pythonhosted.org/packages/44/aa/47edbec02618803ac8ef8f1561b233760bbd266fb040ba9d4d577a5f1773/"
        f"sudachipy-{SUDACHIPY_VERSION}-cp310-abi3-macosx_10_12_universal2.whl",
        "6be34e856c99498e990904f7155e1a102f675cf5edfdaf7a396f26d71ce4b333",
        3147103,
    ),
    "aarch64": (
        "https://files.pythonhosted.org/packages/9f/12/5455c3e4afea272c1ef0995c489dc9c2a6ead2a6d980822a53ae879a2042/"
        f"sudachipy-{SUDACHIPY_VERSION}-cp310-abi3-manylinux_2_28_aarch64.whl",
        "68be139f5d7f053eba16fd3f792e4ef0c6bfed81a1b63e68b4544c7159296034",
        1720464,
    ),
    "x86_64": (
        "https://files.pythonhosted.org/packages/1d/2d/b2c2511b3627032e81ef1626d6bce4506efacc7b698ca0e70cf6b4345e86/"
        f"sudachipy-{SUDACHIPY_VERSION}-cp310-abi3-manylinux_2_28_x86_64.whl",
        "dfc90631aa2276d2165e1995bc94b56c9f5bc27b875f43fb7d67e4a3b7346d4f",
        1758941,
    ),
    "win32": (
        "https://files.pythonhosted.org/packages/e9/a1/03e40b0eadbdd48ed47aef7aaf27d4703f5cc225750872af1a26de08ec2b/"
        f"sudachipy-{SUDACHIPY_VERSION}-cp310-abi3-win_amd64.whl",
        "8d0429db2d02d408daa7dccd062a6d8c2984a07f8e448b49a3ea694377617658",
        1515929,
    ),
}
_LOCK = Lock()
_LOG = logging.getLogger(__name__)


def _platform() -> str:
    machine = platform.machine().lower()
    if (
        sys.implementation.name == "cpython"
        and not sysconfig.get_config_var("Py_GIL_DISABLED")
        and sys.maxsize > 2**32
    ):
        if sys.platform == "win32" and machine in ("amd64", "x86_64"):
            return "win32"
        if sys.platform == "darwin" and machine in ("arm64", "x86_64"):
            return "darwin"
        if sys.platform == "linux" and machine in ("aarch64", "x86_64"):
            return machine
    raise DictionaryError(
        ErrorKind.STORAGE_UNAVAILABLE,
        "Для этой сборки Anki нет совместимого компонента Sudachi.",
        "sudachi",
    )


def _root() -> Path:
    return (
        Path(__file__).resolve().parents[3]
        / "user_files"
        / f"sudachi-{SUDACHIPY_VERSION}-{SUDACHIDICT_VERSION}-{_platform()}"
    )


def installed() -> bool:
    return (_root() / _DICTIONARY).is_file()


_DICTIONARY = Path("sudachidict_core/resources/system.dic")


def _discard(path: Path) -> None:
    try:
        shutil.rmtree(path)
    except OSError:
        _LOG.exception("Не удалось удалить временный каталог Sudachi %s.", path)


def _fail(error: OSError) -> None:
    raise error


def _files(stage: Path) -> list[tuple[Path, Path]]:
    files = []
    for directory, _, names in os.walk(stage, onerror=_fail):
        for name in names:
            path = Path(directory) / name
            if S_ISREG(path.stat().st_mode):
                files.append((path, path.relative_to(stage)))
    return files


def _move_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)


def _publish_files(stage: Path, root: Path, operation: Operation) -> None:
    for path, relative in _files(stage):
        operation.check()
        if relative != _DICTIONARY:
            _move_file(path, root / relative)
    operation.check()
    _move_file(stage / _DICTIONARY, root / _DICTIONARY)


def _publish(stage: Path, root: Path, operation: Operation) -> None:
    try:
        stage.rename(root)
    except PermissionError as exc:
        if getattr(exc, "winerror", None) != 5:
            raise
        # Windows может запрещать перенос каталога. Готовность публикуем последним файлом.
        root.mkdir()
        try:
            _publish_files(stage, root, operation)
        except BaseException:
            _discard(root)
            raise


def _restore(root: Path, backup: Path, holder: Path) -> bool:
    if not backup.exists():
        return False
    if root.exists():
        try:
            shutil.rmtree(root)
        except OSError:
            _LOG.exception("Не удалось удалить частичную публикацию Sudachi в %s.", root)
            try:
                root.rename(holder / "failed")
            except OSError:
                _LOG.exception(
                    "Не удалось восстановить прежний Sudachi: путь %s занят; копия сохранена в %s.",
                    root,
                    backup,
                )
                return True
    try:
        backup.rename(root)
    except OSError:
        _LOG.exception(
            "Не удалось восстановить прежний Sudachi в %s; копия сохранена в %s.",
            root,
            backup,
        )
        return True
    return False


def install(operation: Operation) -> None:
    root = _root()
    try:
        root.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK, TemporaryDirectory(dir=root.parent, ignore_cleanup_errors=True) as temp:
            stage = Path(temp) / "packages"
            for key in (_platform(), "core"):
                url, digest, size = _WHEELS[key]
                with TemporaryFile("w+b") as output:
                    PublicTransport().fetch(url, output, size, operation)
                    output.seek(0)
                    checksum = sha256()
                    while chunk := output.read(1024 * 1024):
                        operation.check()
                        checksum.update(chunk)
                    if checksum.hexdigest() != digest:
                        raise DictionaryError(
                            ErrorKind.INTEGRITY, "SHA-256 компонента Sudachi не совпадает."
                        )
                    with ZipFile(output) as wheel:
                        for member in wheel.infolist():
                            operation.check()
                            wheel.extract(member, stage)
            operation.check()
            holder = Path(mkdtemp(prefix=f".{root.name}-backup-", dir=root.parent))
            backup = holder / "old"
            preserved = False
            try:
                if root.exists():
                    root.rename(backup)
                try:
                    _publish(stage, root, operation)
                except BaseException:
                    preserved = _restore(root, backup, holder)
                    raise
            finally:
                if not preserved:
                    _discard(holder)
    except OSError as error:
        raise DictionaryError(
            ErrorKind.STORAGE_UNAVAILABLE,
            "Не удалось переустановить Sudachi. Перезапустите Anki и повторите.",
            "sudachi",
        ) from error


def _load(root: Path) -> None:
    for name in ("sudachipy", "sudachidict_core"):
        existing = sys.modules.get(name)
        if existing and not Path(existing.__file__ or "").is_relative_to(root):
            raise DictionaryError(
                ErrorKind.CONFLICT, "Другое дополнение уже загрузило Sudachi.", "sudachi"
            )
    sys.path.insert(0, str(root))
    try:
        for name in ("sudachipy", "sudachidict_core"):
            import_module(name)
    finally:
        sys.path.remove(str(root))


def analyze(
    service: DictionaryService, args: dict[str, Any], operation: Operation
) -> dict[str, Any]:
    if (
        not {"text"}
        <= args.keys()
        <= {"text", "unit", "reading", "pos", "sublemma", "exact_sublemma", "lemma"}
    ):
        raise ValueError("Проверьте параметры запроса.")
    with series(service, operation) as analyzer:
        from anki_toolkit.modules.frequency import Request

        result = analyzer.analyze(Request(**args))
        operation.check()
        return asdict(result)


@contextmanager
def series(service: DictionaryService, operation: Operation) -> Iterator[Any]:
    with _LOCK:
        operation.check()
        root = _root()
        if not (root / _DICTIONARY).is_file():
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE, "Установите компонент Sudachi.", "sudachi"
            )
        try:
            _load(root)
            from anki_toolkit.modules.frequency import Analyzer

            with service.frequency_snapshot() as view:
                yield Analyzer(view, operation, versions=_VERSIONS)
        except (ImportError, OSError) as error:
            raise DictionaryError(
                ErrorKind.STORAGE_UNAVAILABLE,
                "Не удалось загрузить Sudachi. Переустановите компонент.",
                "sudachi",
            ) from error
