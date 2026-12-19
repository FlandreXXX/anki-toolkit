"""Приёмка в отдельном профиле штатного Anki Desktop."""

import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

INITIAL_PRIORITY = "user,sample,jmdict"
WRITE_PRIORITY = "jmdict,user,sample"
NAME = "Проверка"
CHILD_METADATA = "child.json"
CHILD_STAGE = "aqt"
_ECHO_LOCK = Lock()
# Имя файла задано и здесь: скрипт исполняется отдельным процессом до импорта aqt.
LAUNCH = """\
import faulthandler, json, sys
from pathlib import Path


def record(stage, **versions):
    Path("child.json").write_text(
        json.dumps(
            dict(stage=stage, executable=sys.executable, python=sys.version, **versions),
            ensure_ascii=False,
        ),
        "utf8",
    )


_early = open("early-crash.log", "a")
faulthandler.enable(_early)
faulthandler.dump_traceback_later(75)
try:
    record("interpreter")
except OSError:
    pass
import aqt

try:
    from importlib.metadata import version
    from PyQt6.QtCore import qVersion
except Exception:
    pass
else:

    def measured(name):
        try:
            return version(name)
        except Exception:
            return None

    try:
        record("aqt", aqt=measured("aqt"), anki=measured("anki"), qt=qVersion())
    except OSError:
        pass
aqt.run()
"""
PROFILE = Path(__file__).with_name("profile_setup.py").read_text(encoding="utf8")


@dataclass(frozen=True)
class Package:
    archive: Path
    marker: str
    version: str
    bounds: tuple[int, int]


@dataclass(frozen=True)
class Scenario:
    """Шаг приёмки: archive сверяется после запуска, marker ожидается до него."""

    name: str
    archive: Path | None
    locale: str | None
    marker: str
    version: str
    bounds: tuple[int, int]
    host: str


@dataclass(frozen=True)
class RunPlan:
    candidate: Package
    scenarios: tuple[Scenario, ...]
    label: str


@dataclass(frozen=True)
class Case:
    kind: str
    initial: Path | None


def variant(archive: Path, root: Path, label: str, bounds: tuple[int, int] | None = None) -> Path:
    path = root / f"{label}.zip"
    with ZipFile(archive) as source, ZipFile(path, "w") as target:
        for member in source.namelist():
            data = source.read(member)
            if member == "manifest.json" and bounds is not None:
                manifest = json.loads(data)
                manifest["min_point_version"], manifest["max_point_version"] = bounds
                data = json.dumps(manifest, sort_keys=True).encode()
            if member.endswith("/configuration.js"):
                data += f"\n/* {label} */\n".encode()
            target.writestr(member, data)
        target.writestr("probe.txt", label)
    return path


def limits(archive: Path) -> tuple[int, int]:
    with ZipFile(archive) as source:
        manifest = json.loads(source.read("manifest.json"))
    return manifest["min_point_version"], manifest["max_point_version"]


def compatible(archive: Path, host: int) -> bool:
    lower, upper = limits(archive)
    return lower <= host and (upper >= 0 or host <= -upper)


def archive_version(archive: Path) -> str:
    return archive.stem.removeprefix("anki-toolkit-")


def plan_cases(
    previous: list[Path],
    *,
    low: int,
    current: int,
    minimum: bool,
    target_available: bool,
) -> list[Case]:
    cases = [Case("full", None)]
    transition = target_available and low < current
    if minimum and transition:
        cases.extend([Case("recovery", None), Case("continue", None)])
    for archive in sorted(previous):
        lower, upper = limits(archive)
        if minimum:
            if compatible(archive, low):
                cases.append(Case("upgrade", archive))
                if transition and upper < 0 and current > -upper:
                    cases.append(Case("recovery", archive))
        elif compatible(archive, current):
            cases.append(Case("upgrade", archive))
        elif not (transition and low >= lower and upper < 0 and low <= -upper):
            raise ValueError(f"Нет совместимого стенда для {archive}")
    return cases


def profile_argument(
    executable: str | Path,
    root: Path,
    *,
    create: bool = False,
    locale=None,
    theme=None,
    stdout=None,
    stderr=None,
):
    subprocess.run(
        [
            str(executable),
            "-I",
            "-c",
            PROFILE,
            str(root),
            NAME,
            locale or "",
            theme or "",
            "1" if create else "0",
        ],
        check=True,
        timeout=100,
        stdout=stdout,
        stderr=stderr,
    )


def full_sequence(
    initial: Package,
    candidate: Package,
    variant_c: Package,
    *,
    server: bool,
) -> tuple[Scenario, ...]:
    read = "read" if server else "confirm"
    write = "write" if server else "locked"
    bounds = candidate.bounds
    common = (
        Scenario(
            read,
            variant_c.archive,
            "en_US",
            "",
            candidate.version,
            bounds,
            "source",
        ),
        Scenario(
            write,
            candidate.archive,
            "zh_CN",
            "C",
            candidate.version,
            bounds,
            "source",
        ),
        Scenario(
            "recovery",
            candidate.archive,
            "en_US",
            "",
            candidate.version,
            bounds,
            "source",
        ),
        Scenario(
            "remove",
            None,
            "ru_RU",
            "",
            candidate.version,
            bounds,
            "source",
        ),
    )
    return (
        Scenario("clean", initial.archive, None, "", initial.version, initial.bounds, "source"),
        Scenario(
            "upgrade", candidate.archive, "ru_RU", initial.marker, initial.version, bounds, "source"
        ),
        *common,
    )


def recovery_sequence(initial: Package, candidate: Package) -> tuple[Scenario, ...]:
    return (
        Scenario("clean", initial.archive, None, "", initial.version, initial.bounds, "source"),
        Scenario(
            "seed",
            initial.archive,
            "ru_RU",
            initial.marker,
            initial.version,
            initial.bounds,
            "source",
        ),
        Scenario(
            "migrate", candidate.archive, None, "", candidate.version, candidate.bounds, "target"
        ),
        Scenario(
            "continue",
            candidate.archive,
            "en_US",
            "",
            candidate.version,
            candidate.bounds,
            "target",
        ),
    )


def continue_sequence(initial: Package, candidate: Package) -> tuple[Scenario, ...]:
    return (
        Scenario("clean", initial.archive, None, "", initial.version, initial.bounds, "source"),
        Scenario(
            "seed",
            initial.archive,
            "ru_RU",
            initial.marker,
            initial.version,
            initial.bounds,
            "source",
        ),
        Scenario(
            "continue",
            initial.archive,
            "en_US",
            initial.marker,
            candidate.version,
            candidate.bounds,
            "target",
        ),
    )


def upgrade_sequence(initial: Package, candidate: Package) -> tuple[Scenario, ...]:
    return (
        Scenario("clean", initial.archive, None, "", initial.version, initial.bounds, "source"),
        Scenario(
            "upgrade",
            candidate.archive,
            "ru_RU",
            initial.marker,
            initial.version,
            candidate.bounds,
            "source",
        ),
        Scenario(
            "continue",
            candidate.archive,
            "en_US",
            "",
            candidate.version,
            candidate.bounds,
            "source",
        ),
    )


def build_plan(
    case: Case,
    archive: Path,
    root: Path,
    *,
    minimum: bool,
    low: int,
    current: int,
    server: bool,
    candidate_version: str,
) -> RunPlan:
    candidate = Package(archive, "", candidate_version, (low, current))
    if case.initial is not None:
        initial = Package(case.initial, "", archive_version(case.initial), limits(case.initial))
    elif case.kind == "full":
        if minimum:
            path = variant(archive, root, "A")
            initial = Package(path, "A", candidate_version, (low, current))
        else:
            initial = candidate
    elif case.kind == "recovery":
        bounds = (low, -low)
        initial = Package(variant(archive, root, "R", bounds), "R", candidate_version, bounds)
    elif case.kind == "continue":
        bounds = (low, low)
        initial = Package(variant(archive, root, "K", bounds), "K", candidate_version, bounds)
    else:
        raise ValueError(f"Неизвестный сценарий {case.kind}")
    if case.kind == "full":
        variant_c = Package(variant(archive, root, "C"), "C", candidate_version, (low, current))
        scenarios = full_sequence(initial, candidate, variant_c, server=server)
    elif case.kind == "recovery":
        scenarios = recovery_sequence(initial, candidate)
    elif case.kind == "continue":
        scenarios = continue_sequence(initial, candidate)
    elif case.kind == "upgrade":
        scenarios = upgrade_sequence(initial, candidate)
    else:
        raise ValueError(f"Неизвестный сценарий {case.kind}")
    return RunPlan(candidate, scenarios, initial.archive.stem)


def _package_version(name: str) -> str | None:
    try:
        return version(name)
    except Exception:
        return None


def _qt_version() -> str | None:
    try:
        return import_module("PyQt6.QtCore").qVersion()
    except Exception:
        return None


def _child_metadata(root: Path) -> tuple[dict | None, str | None]:
    """Метаданные, записанные самим запущенным Anki, и причина их отсутствия или неполноты."""
    path = root / CHILD_METADATA
    if not path.is_file():
        return None, "дочерний процесс не записал метаданные"
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as error:
        return None, f"дочерние метаданные не читаются: {type(error).__name__}: {error}"
    if not isinstance(data, dict):
        return None, "дочерние метаданные имеют неизвестный формат"
    if data.get("stage") != CHILD_STAGE:
        return data, (
            f"дочерние версии не получены: запись остановилась на этапе {data.get('stage')!r}"
        )
    missing = [name for name in ("aqt", "anki", "qt") if data.get(name) is None]
    if missing:
        return data, "дочерние версии получены не полностью: не измерены " + ", ".join(missing)
    return data, None


def _save_failure(
    directory: Path,
    *,
    plan: RunPlan,
    scenario: Scenario | None,
    revision: int,
    server: bool,
    executable: str,
    phase: str,
    error: BaseException,
    exit_code: int | None,
    root: Path,
    result: Path,
    frame: Path,
) -> None:
    stdout_path = directory / "stdout.txt"
    stderr_path = directory / "stderr.txt"
    errors: dict[str, str] = {}

    def read(name: str, source: Path) -> str | None:
        try:
            return source.read_text("utf-8", errors="replace")
        except FileNotFoundError:
            return None
        except OSError as error:
            errors[name] = f"{type(error).__name__}: {error}"
            return None

    def copy(name: str, source: Path) -> None:
        try:
            shutil.copyfile(source, directory / name)
        except FileNotFoundError:
            pass
        except OSError as error:
            errors[name] = f"{type(error).__name__}: {error}"

    output = "".join(read(path.name, path) or "" for path in (stdout_path, stderr_path))
    observed_host = next(
        (line.strip() for line in output.splitlines() if line.startswith("Starting Anki ")),
        None,
    )
    if isinstance(error, subprocess.TimeoutExpired):
        kind = "timeout"
    elif exit_code is not None and exit_code < 0:
        kind = "signal_exit"
    elif exit_code is not None and exit_code & 0xC0000000 == 0xC0000000:
        kind = "native_exit"
    elif exit_code is not None and exit_code != 0:
        kind = "process_exit"
    elif isinstance(error, OSError) and phase in ("setup", "launch"):
        kind = "launch_error"
    else:
        kind = {"result": "result", "verify": "verification"}.get(phase, "python_error")
    child, child_note = _child_metadata(root)
    result_text = read("result.txt", result)
    metadata = {
        "mode": "server" if server else "local",
        "scenario": scenario.name if scenario else "profile",
        "scenario_host": scenario.host if scenario else "source",
        "plan": plan.label,
        "revision": revision,
        "control": {
            "platform": platform.platform(),
            "python": sys.version,
            "executable": sys.executable,
            "aqt": _package_version("aqt"),
            "anki": _package_version("anki"),
            "qt": _qt_version(),
        },
        "child": child,
        "child_note": child_note,
        "executable": executable,
        "observed_host": observed_host,
        "phase": phase,
        "child_phase": read("phase.txt", root / "phase.txt"),
        "kind": kind,
        "error_type": type(error).__name__,
        "error": str(error),
        "exit_code": exit_code,
        "exit_code_hex": (
            None if exit_code is None or exit_code < 0 else f"0x{exit_code & 0xFFFFFFFF:08X}"
        ),
        "result_exists": result_text is not None,
        "result": result_text,
        "crash_log_exists": (root / "crash.log").is_file(),
        "diagnostic_errors": errors,
    }
    for name, source in (
        ("crash.log", root / "crash.log"),
        ("early-crash.log", root / "early-crash.log"),
        ("phase.txt", root / "phase.txt"),
        ("result.txt", result),
        ("frame.png", frame),
    ):
        copy(name, source)
    (directory / "report.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2), "utf-8"
    )
    for path, stream in ((stdout_path, sys.stdout), (stderr_path, sys.stderr)):
        text = read(path.name, path)
        if text:
            stream.write(text)
            stream.flush()


def run(
    root: Path,
    plan: RunPlan,
    server: bool,
    *,
    source_executable: str,
    target_executable: str | None,
    diagnostics: Path,
) -> None:
    driver = root / "addons21" / "acceptance"
    driver.mkdir(parents=True)
    shutil.copyfile(Path(__file__).with_name("driver.py"), driver / "__init__.py")
    shutil.copyfile(Path(__file__).with_name("web_helpers.py"), driver / "web_helpers.py")
    shutil.copyfile(Path(__file__).parents[2] / "dictionary_fixtures.py", driver / "fixtures.py")
    installed = driver.parent / ("12345678" if server else "anki_toolkit_local")
    frames = plan.candidate.archive.parent / (
        f"desktop-{plan.label}-{'download' if server else 'local'}-{uuid4().hex}"
    )
    frames.mkdir()
    executables = {"source": source_executable, "target": target_executable}

    def clear() -> None:
        # Записи предыдущего сценария не должны попасть в отчёт текущего запуска.
        for name in (CHILD_METADATA, "early-crash.log", "crash.log"):
            (root / name).unlink(missing_ok=True)

    def echo(capture: Path) -> None:
        with _ECHO_LOCK:
            for path, stream in (
                (capture / "stdout.txt", sys.stdout),
                (capture / "stderr.txt", sys.stderr),
            ):
                text = path.read_text("utf-8", errors="replace")
                if text:
                    stream.write(text)
                    stream.flush()

    def save(
        error: BaseException,
        *,
        capture: Path,
        scenario: Scenario | None,
        revision: int,
        executable: str,
        phase: str,
        exit_code: int | None,
        result: Path,
        frame: Path,
    ) -> None:
        try:
            _save_failure(
                capture,
                plan=plan,
                scenario=scenario,
                revision=revision,
                server=server,
                executable=executable,
                phase=phase,
                error=error,
                exit_code=exit_code,
                root=root,
                result=result,
                frame=frame,
            )
        except Exception as diagnostic:
            error.add_note(f"Не удалось сохранить диагностику сбоя: {diagnostic!r}")

    def prepare(
        scenario: Scenario | None,
        revision: int,
        executable: str,
        *,
        result: Path,
        frame: Path,
        create=False,
        locale=None,
        theme=None,
    ) -> None:
        capture = diagnostics / f"capture-{uuid4().hex}"
        capture.mkdir(parents=True)
        (root / "phase.txt").write_text("setup", "utf8")
        clear()
        exit_code: int | None = None
        try:
            with (
                (capture / "stdout.txt").open("wb") as stdout,
                (capture / "stderr.txt").open("wb") as stderr,
            ):
                profile_argument(
                    executable,
                    root,
                    create=create,
                    locale=locale,
                    theme=theme,
                    stdout=stdout,
                    stderr=stderr,
                )
        except BaseException as error:
            if isinstance(error, subprocess.CalledProcessError):
                exit_code = error.returncode
            save(
                error,
                capture=capture,
                scenario=scenario,
                revision=revision,
                executable=executable,
                phase="setup",
                exit_code=exit_code,
                result=result,
                frame=frame,
            )
            raise
        else:
            echo(capture)
            shutil.rmtree(capture)

    prepare(
        None,
        0,
        source_executable,
        result=root / "profile.txt",
        frame=frames / "profile.png",
        create=True,
    )
    expected_priority = INITIAL_PRIORITY
    for revision, scenario in enumerate(plan.scenarios, 1):
        executable = executables[scenario.host]
        if not executable:
            raise ValueError("Не задан исполняемый файл целевого хоста")
        print(root, scenario.name, scenario.archive, executable, flush=True)
        result = root / f"{scenario.name}.txt"
        frame = frames / f"{scenario.name}.png"
        if scenario.locale:
            prepare(
                scenario,
                revision,
                executable,
                result=result,
                frame=frame,
                locale=scenario.locale,
                theme="dark" if server else "light",
            )
        env = dict(
            os.environ,
            ANKI_SINGLE_INSTANCE_KEY=uuid4().hex,
            TOOLKIT_VERSION=scenario.version,
            TOOLKIT_PROBE=scenario.marker,
            TOOLKIT_LIMITS=json.dumps(scenario.bounds),
            TOOLKIT_REVISION=str(revision),
            TOOLKIT_FRAME=str(frame),
            TOOLKIT_ARCHIVE=str(scenario.archive) if scenario.archive else "",
            TOOLKIT_RESULT=str(result),
            TOOLKIT_ID=installed.name,
            TOOLKIT_PRIORITY=expected_priority,
            TOOLKIT_WRITE_PRIORITY=WRITE_PRIORITY,
        )
        capture = diagnostics / f"capture-{uuid4().hex}"
        capture.mkdir(parents=True)
        phase = "launch"
        (root / "phase.txt").write_text("launch", "utf8")
        clear()
        exit_code: int | None = None
        try:
            with (
                (capture / "stdout.txt").open("wb") as stdout,
                (capture / "stderr.txt").open("wb") as stderr,
            ):
                subprocess.run(
                    [executable, "-I", "-u", "-c", LAUNCH, "-b", str(root), "-p", NAME],
                    cwd=root,
                    env=env,
                    check=True,
                    timeout=100,
                    stdout=stdout,
                    stderr=stderr,
                )
            exit_code = 0
            phase = "result"
            report = result.read_text("utf8")
            if report != "ok":
                raise RuntimeError(report)
            phase = "verify"
            if scenario.archive:
                with ZipFile(scenario.archive) as source:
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
        except BaseException as error:
            if exit_code is None and isinstance(error, subprocess.CalledProcessError):
                exit_code = error.returncode
            save(
                error,
                capture=capture,
                scenario=scenario,
                revision=revision,
                executable=executable,
                phase=phase,
                exit_code=exit_code,
                result=result,
                frame=frame,
            )
            raise
        else:
            echo(capture)
            shutil.rmtree(capture)
        if scenario.name == "write":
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


def _run_pair(
    case: Case,
    candidate: Path,
    *,
    minimum: bool,
    low: int,
    current: int,
    candidate_version: str,
    source_executable: str,
    target_executable: str | None,
    diagnostics: Path,
) -> None:
    diagnostics.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        jobs = []
        for remote in (True, False):
            root = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="Приёмка Anki ")))
            plan = build_plan(
                case,
                candidate,
                root,
                minimum=minimum,
                low=low,
                current=current,
                server=remote,
                candidate_version=candidate_version,
            )
            jobs.append((root, plan, remote))
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [
                pool.submit(
                    run,
                    root,
                    plan,
                    remote,
                    source_executable=source_executable,
                    target_executable=target_executable,
                    diagnostics=diagnostics,
                )
                for root, plan, remote in jobs
            ]
            for future in futures:
                future.result()


def main(args):
    if len(args) == 1:
        minimum, target = False, None
    elif len(args) == 3 and args[1] == "--minimum":
        minimum, target = True, args[2]
    else:
        raise SystemExit("Ожидался каталог кандидата или --minimum <интерпретатор>")
    folder = Path(args[0]).resolve()
    diagnostics = folder.parent / "diagnostics"
    sys.path.insert(0, str(Path(".github/scripts").resolve()))
    build = import_module("package_addon")
    build.verify(folder)
    project = build.DESKTOP / "minimum" if minimum else build.DESKTOP
    qt = import_module("PyQt6.QtCore")
    runtime = import_module("anki.buildinfo").version
    print(platform.platform(), sys.version, runtime, version("aqt"), qt.qVersion(), flush=True)
    build.verify_host(project, runtime, version("anki"), version("aqt"))
    low, current = build.bounds()
    (candidate,) = folder.glob("*.ankiaddon")
    assert limits(candidate) == (low, current)
    print(build.sums(folder), flush=True)
    check_compatibility(low, current)
    previous = sorted((folder.parent / "previous").glob("*.ankiaddon"))
    if not minimum:
        if low < current:
            python = Path(sys.executable)
            interpreter = project / "minimum" / ".venv" / python.parent.name / python.name
            subprocess.run(
                [str(interpreter), "-I", __file__, str(folder), "--minimum", sys.executable],
                check=True,
            )
        else:
            print(
                "Минимальная и основная версии Anki совпадают: "
                "межверсионный переход не выполняется",
                flush=True,
            )
    target_available = (target is not None) if minimum else (low < current)
    cases = plan_cases(
        previous,
        low=low,
        current=current,
        minimum=minimum,
        target_available=target_available,
    )
    for case in cases:
        _run_pair(
            case,
            candidate,
            minimum=minimum,
            low=low,
            current=current,
            candidate_version=build.version(),
            source_executable=sys.executable,
            target_executable=target,
            diagnostics=diagnostics,
        )


if __name__ == "__main__":
    main(sys.argv[1:])
