"""Приёмка в отдельном профиле штатного Anki Desktop."""

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile


def variant(archive: Path, root: Path, label: str) -> Path:
    path = root / f"{label}.zip"
    with ZipFile(archive) as source, ZipFile(path, "w") as target:
        for member in source.namelist():
            data = source.read(member)
            if member.endswith("/configuration.js"):
                data += f"\n/* {label} */\n".encode()
            target.writestr(member, data)
        target.writestr("probe.txt", label)
    return path


def run(folder: Path, root: Path, server: bool, expected: str, previous: Path | None) -> None:
    name = "Проверка"
    manager = import_module("aqt.profiles").ProfileManager(root)
    manager.setupMeta()
    manager.set_update_check(False)
    manager.set_check_for_addon_updates(False)
    manager.setLang("ru_RU")
    manager.create(name)
    driver = Path(manager.addonFolder()) / "acceptance"
    driver.mkdir()
    manager.db.close()
    shutil.copyfile(Path(__file__).with_name("driver.py"), driver / "__init__.py")
    shutil.copyfile(Path(__file__).parents[2] / "dictionary_fixtures.py", driver / "fixtures.py")
    (archive,) = folder.glob("*.ankiaddon")
    old = previous or variant(archive, root, "A")
    installed = driver.parent / ("12345678" if server else "anki_toolkit_local")
    for step, package in enumerate((old, archive, variant(archive, root, "C"), archive)):
        print(root, step, package.name, flush=True)
        if step:
            profile = import_module("aqt.profiles").ProfileManager(root)
            profile.setupMeta()
            profile.setLang(("ru_RU", "en_US", "zh_CN")[step - 1])
            profile.load(name)
            theme = import_module("aqt.theme").Theme
            profile.set_theme(theme.DARK if server else theme.LIGHT)
            profile.save()
            profile.db.close()
        result = root / f"{step}.txt"
        env = dict(
            os.environ,
            ANKI_SINGLE_INSTANCE_KEY=uuid4().hex,
            TOOLKIT_VERSION=expected,
            TOOLKIT_PROBE="A" if step == 1 and not previous else "C" if step == 3 else "",
            TOOLKIT_FRAME=str(folder.parent / f"desktop-{server}-{step}.png"),
            TOOLKIT_ARCHIVE=str(package),
            TOOLKIT_RESULT=str(result),
            TOOLKIT_ID=installed.name,
        )
        startup = "import faulthandler,aqt; faulthandler.dump_traceback_later(75); aqt.run()"
        subprocess.run(
            [sys.executable, "-I", "-u", "-c", startup, "-b", str(root), "-p", name],
            cwd=root,
            env=env,
            check=True,
            timeout=100,
        )
        report = result.read_text("utf8")
        if report != "ok":
            raise RuntimeError(report)
        if step < 3:
            with ZipFile(package) as source:
                for member in source.namelist():
                    if member.startswith("vendor/") or member == "__init__.py":
                        assert (installed / member).read_bytes() == source.read(member), member
        else:
            assert not installed.exists()


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(Path(".github/scripts").resolve()))
    build = import_module("package_addon")
    build.verify(folder)
    assert list(map(int, version("aqt").split("."))) == list(map(int, build.desktop().split(".")))
    print(platform.platform(), platform.machine(), sys.version, version("aqt"), build.sums(folder))
    predecessors = sorted((folder.parent / "previous").glob("*.ankiaddon"))
    for previous in predecessors or [None]:
        for remote in (True, False):
            with tempfile.TemporaryDirectory(prefix="Приёмка Anki ") as directory:
                run(folder, Path(directory), remote, build.version(), previous)
