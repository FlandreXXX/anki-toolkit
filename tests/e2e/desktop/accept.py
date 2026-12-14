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


def run(folder: Path, root: Path, server: bool, expected: str) -> None:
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
    previous = folder.parent / "previous"
    old = next(previous.glob("*.ankiaddon"), archive)
    with ZipFile(archive) as source, ZipFile(root / "C.zip", "w") as target:
        for member in source.namelist():
            target.writestr(member, source.read(member))
        target.writestr("probe.txt", "C")
    for step, package in enumerate((old, archive, root / "C.zip", archive)):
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
            TOOLKIT_FRAME=str(folder.parent / f"desktop-{server}-{step}.png"),
            TOOLKIT_ARCHIVE=str(package),
            TOOLKIT_RESULT=str(result),
            TOOLKIT_ID="12345678" if server else "anki_toolkit_local",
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


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(Path(".github/scripts").resolve()))
    build = import_module("package_addon")
    build.verify(folder)
    assert list(map(int, version("aqt").split("."))) == list(map(int, build.desktop().split(".")))
    print(platform.platform(), platform.machine(), sys.version, version("aqt"), build.sums(folder))
    for remote in (True, False):
        with tempfile.TemporaryDirectory(prefix="Приёмка Anki ") as directory:
            run(folder, Path(directory), remote, build.version())
