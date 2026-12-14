"""Приёмка в отдельном профиле штатного Anki Desktop."""

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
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


def limits(archive: Path) -> tuple[int, int]:
    with ZipFile(archive) as source:
        manifest = json.loads(source.read("manifest.json"))
    return manifest["min_point_version"], manifest["max_point_version"]


def run(folder: Path, root: Path, server: bool, previous: Path | None, target: str | None) -> None:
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
    old = previous or (variant(archive, root, "A") if minimum else archive)
    installed = driver.parent / ("12345678" if server else "anki_toolkit_local")
    variant_c = variant(archive, root, "C")
    frames = folder.parent / f"desktop-{old.stem}-{'download' if server else 'local'}-{uuid4().hex}"
    frames.mkdir()
    scenarios = [
        ("clean", old, None, ""),
        ("upgrade", archive, "ru_RU", "A" if old.suffix == ".zip" else ""),
        ("read" if server else "confirm", variant_c, "en_US", ""),
        ("write" if server else "locked", archive, "zh_CN", "C"),
        ("recovery", archive, "en_US", ""),
        ("remove", None, "ru_RU", ""),
    ]
    if target:
        scenarios[1:2] = [("seed", old, "ru_RU", ""), ("migrate", archive, None, "")]
    executable = sys.executable
    expected_priority = INITIAL_PRIORITY
    for revision, (scenario, package, locale, probe) in enumerate(scenarios, 1):
        if scenario == "migrate" and target:
            executable = target
        print(root, scenario, package, executable, flush=True)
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
                if previous and scenario in {"upgrade", "seed"}
                else build.version()
            ),
            TOOLKIT_PROBE=probe,
            TOOLKIT_LIMITS=json.dumps(
                limits(old) if previous and scenario == "clean" else build.bounds()
            ),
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
            [executable, "-I", "-u", "-c", startup, "-b", str(root), "-p", name],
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


def check_compatibility(low: int, current: int) -> None:
    addons = import_module("aqt.addons")
    meta = SimpleNamespace(min_version=low, max_version=current)
    for host in (low - 1, low, current, current + 1):
        with patch.object(addons, "_current_version", host):
            assert addons.AddonMeta.compatible(meta) == (host >= low)
    meta.max_version = -current
    with patch.object(addons, "_current_version", current + 1):
        assert not addons.AddonMeta.compatible(meta)


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(Path(".github/scripts").resolve()))
    build = import_module("package_addon")
    build.verify(folder)
    minimum = len(sys.argv) == 3
    project = build.DESKTOP / "minimum" if minimum else build.DESKTOP
    qt = import_module("PyQt6.QtCore")
    runtime = import_module("anki.buildinfo").version
    print(platform.platform(), sys.version, runtime, version("aqt"), qt.qVersion(), flush=True)
    expected = build.verify_host(project, runtime, version("anki"), version("aqt"))
    low, current = build.bounds()
    (candidate,) = folder.glob("*.ankiaddon")
    assert limits(candidate) == (low, current)
    print(build.sums(folder), flush=True)
    check_compatibility(low, current)
    if not minimum:
        python = Path(sys.executable)
        interpreter = project / "minimum" / ".venv" / python.parent.name / python.name
        subprocess.run(
            [str(interpreter), "-I", __file__, str(folder), sys.executable],
            check=True,
        )
    cases: list[tuple[Path | None, str | None]] = [(None, None)]
    for previous in sorted((folder.parent / "previous").glob("*.ankiaddon")):
        lower, upper = limits(previous)
        if lower <= expected and (upper >= 0 or expected <= -upper):
            cases.append((previous, None))
            if minimum and upper < 0 and current > -upper:
                cases.append((previous, sys.argv[2]))
        elif not minimum and not (low >= lower and upper < 0 and low <= -upper):
            raise ValueError(f"Нет совместимого стенда для {previous}")
    for previous, target in cases:
        for remote in (True, False):
            with tempfile.TemporaryDirectory(prefix="Приёмка Anki ") as directory:
                run(folder, Path(directory), remote, previous, target)
