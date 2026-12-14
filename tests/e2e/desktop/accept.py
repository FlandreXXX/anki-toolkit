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

INITIAL_PRIORITY = "user,sample,jmdict"
WRITE_PRIORITY = "jmdict,user,sample"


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
    variant_c = variant(archive, root, "C")
    frames = folder.parent / f"desktop-{old.stem}-{'download' if server else 'local'}-{uuid4().hex}"
    frames.mkdir()
    scenarios = [
        ("clean", old, None, ""),
        ("upgrade", archive, "ru_RU", "" if previous else "A"),
        ("read" if server else "confirm", variant_c, "en_US", ""),
        ("write" if server else "locked", archive, "zh_CN", "C"),
        ("recovery", archive, "en_US", ""),
        ("remove", None, "ru_RU", ""),
    ]
    expected_priority = INITIAL_PRIORITY
    for revision, (scenario, package, locale, probe) in enumerate(scenarios, 1):
        print(root, scenario, package, flush=True)
        if locale:
            profile = import_module("aqt.profiles").ProfileManager(root)
            profile.setupMeta()
            profile.setLang(locale)
            profile.load(name)
            theme = import_module("aqt.theme").Theme
            profile.set_theme(theme.DARK if server else theme.LIGHT)
            profile.save()
            profile.db.close()
        result = root / f"{scenario}.txt"
        env = dict(
            os.environ,
            ANKI_SINGLE_INSTANCE_KEY=uuid4().hex,
            TOOLKIT_VERSION=(
                previous.stem.removeprefix("anki-toolkit-")
                if previous and scenario == "upgrade"
                else expected
            ),
            TOOLKIT_PROBE=probe,
            TOOLKIT_REVISION=str(revision),
            TOOLKIT_FRAME=str(frames / f"{scenario}.png"),
            TOOLKIT_ARCHIVE=str(package) if package else "",
            TOOLKIT_RESULT=str(result),
            TOOLKIT_ID=installed.name,
            TOOLKIT_PRIORITY=expected_priority,
            TOOLKIT_WRITE_PRIORITY=WRITE_PRIORITY,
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
        if package:
            with ZipFile(package) as source:
                actual = {
                    file.relative_to(installed).as_posix()
                    for file in (installed / "vendor").rglob("*")
                    if file.is_file() and "__pycache__" not in file.parts
                }
                assert actual == {n for n in source.namelist() if n.startswith("vendor/")}
                for member in source.namelist():
                    if member.startswith("vendor/") or member == "__init__.py":
                        assert (installed / member).read_bytes() == source.read(member), member
        else:
            assert not installed.exists()
        if scenario == "write":
            expected_priority = WRITE_PRIORITY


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
