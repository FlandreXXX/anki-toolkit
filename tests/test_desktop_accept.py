import importlib.util
import json
import subprocess
import sys
import threading
from pathlib import Path
from zipfile import ZipFile

import pytest


def load_accept():
    path = Path(__file__).parent / "e2e/desktop/accept.py"
    spec = importlib.util.spec_from_file_location("desktop_accept", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


accept = load_accept()


def make_archive(path: Path, low: int, high: int) -> Path:
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "package": "anki_toolkit_local",
                    "name": "Anki Toolkit",
                    "mod": 0,
                    "min_point_version": low,
                    "max_point_version": high,
                    "conflicts": [],
                }
            ),
        )
        archive.writestr("__init__.py", "")
        archive.writestr("vendor/anki_toolkit/configuration.js", "")
    return path


def test_permanent_cross_host_scenarios_do_not_depend_on_history(tmp_path):
    assert accept.plan_cases(
        [], low=260905, current=261100, minimum=True, target_available=True
    ) == [
        accept.Case("full", None),
        accept.Case("recovery", None),
        accept.Case("continue", None),
    ]
    assert accept.plan_cases(
        [], low=260905, current=261100, minimum=False, target_available=True
    ) == [accept.Case("full", None)]


def test_equal_versions_do_not_imitate_a_cross_host_transition():
    assert accept.plan_cases(
        [], low=261100, current=261100, minimum=True, target_available=True
    ) == [accept.Case("full", None)]


def test_real_predecessor_transition_is_additional_to_controlled_scenarios(tmp_path):
    previous = make_archive(tmp_path / "anki-toolkit-0.0.1.ankiaddon", 260905, -260905)
    minimum = accept.plan_cases(
        [previous], low=260905, current=261100, minimum=True, target_available=True
    )
    assert accept.Case("upgrade", previous) in minimum
    assert accept.Case("recovery", previous) in minimum
    assert accept.Case("recovery", None) in minimum
    assert accept.Case("continue", None) in minimum
    assert accept.plan_cases(
        [previous], low=260905, current=261100, minimum=False, target_available=True
    ) == [accept.Case("full", None)]
    unsupported = make_archive(tmp_path / "old.ankiaddon", 270100, 270100)
    with pytest.raises(ValueError, match="Нет совместимого стенда"):
        accept.plan_cases(
            [unsupported],
            low=260905,
            current=261100,
            minimum=False,
            target_available=True,
        )


def test_controlled_variants_keep_candidate_and_use_stand_bounds(tmp_path):
    candidate = make_archive(tmp_path / "candidate.ankiaddon", 260905, 261100)
    original = candidate.read_bytes()
    root = tmp_path / "root"
    root.mkdir()
    recovery = accept.build_plan(
        accept.Case("recovery", None),
        candidate,
        root,
        minimum=True,
        low=260905,
        current=261100,
        server=True,
        candidate_version="1.2.3",
    )
    continued = accept.build_plan(
        accept.Case("continue", None),
        candidate,
        root,
        minimum=True,
        low=260905,
        current=261100,
        server=False,
        candidate_version="1.2.3",
    )
    assert candidate.read_bytes() == original
    assert accept.limits(recovery.scenarios[0].archive) == (260905, -260905)
    assert accept.limits(continued.scenarios[0].archive) == (260905, 260905)
    assert recovery.scenarios[1].bounds == recovery.scenarios[0].bounds
    assert continued.scenarios[1].bounds == continued.scenarios[0].bounds
    assert recovery.scenarios[1].host == "source"
    assert recovery.scenarios[2].host == "target"
    assert recovery.scenarios[-1].host == "target"
    assert continued.scenarios[-1].host == "target"
    assert continued.scenarios[-1].marker == continued.scenarios[1].marker == "K"


def _plan_for_run(tmp_path: Path):
    candidate = make_archive(tmp_path / "candidate.ankiaddon", 260905, 261100)
    root = tmp_path / "root"
    root.mkdir()
    plan = accept.build_plan(
        accept.Case("full", None),
        candidate,
        root,
        minimum=True,
        low=260905,
        current=261100,
        server=True,
        candidate_version="1.2.3",
    )
    return root, plan


def test_native_launch_failure_keeps_diagnostics_and_raises(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    diagnostics = tmp_path / "diagnostics"
    error = subprocess.CalledProcessError(0xC0000005, ["anki"])
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(accept.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["kind"] == "native_exit"
    assert payload["exit_code"] == 0xC0000005
    assert payload["exit_code_hex"] == "0xC0000005"
    assert payload["scenario"] == "clean"
    assert payload["mode"] == "server"
    assert payload["phase"] == "launch"
    assert payload["child_phase"] == "launch"
    assert payload["diagnostic_errors"] == {}
    assert (report.parent / "phase.txt").read_text("utf-8") == "launch"


def test_reported_python_error_is_not_treated_as_success(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    diagnostics = tmp_path / "diagnostics"
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def fail_after_report(command, *, cwd, **kwargs):
        (Path(cwd) / "clean.txt").write_text("Python traceback", "utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(accept.subprocess, "run", fail_after_report)
    with pytest.raises(RuntimeError, match="Python traceback"):
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["kind"] == "result"
    assert payload["phase"] == "result"
    assert payload["result"] == "Python traceback"
    assert (report.parent / "result.txt").read_text("utf-8") == "Python traceback"


def test_successful_run_echoes_output_and_removes_capture(tmp_path, monkeypatch, capsys):
    candidate = make_archive(tmp_path / "candidate.ankiaddon", 260905, 261100)
    root = tmp_path / "root"
    root.mkdir()
    plan = accept.RunPlan(
        accept.Package(candidate, "", "1.2.3", (260905, 261100)),
        (accept.Scenario("remove", None, None, "", "1.2.3", (260905, 261100), "source"),),
        "test",
    )
    diagnostics = tmp_path / "diagnostics"
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def succeed(command, *, cwd, stdout, stderr, **kwargs):
        stdout.write(b"stdout line\n")
        stderr.write(b"stderr line\n")
        (Path(cwd) / "remove.txt").write_text("ok", "utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(accept.subprocess, "run", succeed)
    accept.run(
        root,
        plan,
        True,
        source_executable="python",
        target_executable=None,
        diagnostics=diagnostics,
    )
    captured = capsys.readouterr()
    assert "stdout line" in captured.out
    assert "stderr line" in captured.err
    assert not list(diagnostics.iterdir())


def _failed_run(root, plan, diagnostics, monkeypatch, error, **act):
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def fail(command, **kwargs):
        act.get("before", lambda **_: None)(**kwargs)
        raise error

    monkeypatch.setattr(accept.subprocess, "run", fail)
    expected = type(error)
    server = act.get("server", True)
    source = str(act.get("source", "python"))
    target = act.get("target")
    with pytest.raises(expected) as raised:
        accept.run(
            root,
            plan,
            server,
            source_executable=source,
            target_executable=target,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    return report, json.loads(report.read_text("utf-8"))


def test_ordinary_nonzero_exit_is_reported_as_process_exit(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    error = subprocess.CalledProcessError(1, ["anki"])
    report, payload = _failed_run(root, plan, tmp_path / "diagnostics", monkeypatch, error)
    assert payload["kind"] == "process_exit"
    assert payload["exit_code"] == 1
    assert payload["exit_code_hex"] == "0x00000001"
    assert payload["error_type"] == "CalledProcessError"
    assert payload["phase"] == "launch"
    assert payload["scenario"] == "clean"
    assert report.parent.name.startswith("capture-")


def test_timeout_keeps_partial_logs_without_inventing_exit_code(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    error = subprocess.TimeoutExpired(["anki"], 100)

    def before(stdout, **_):
        stdout.write(b"partial output\n")

    report, payload = _failed_run(
        root, plan, tmp_path / "diagnostics", monkeypatch, error, before=before
    )
    assert payload["kind"] == "timeout"
    assert payload["exit_code"] is None
    assert payload["exit_code_hex"] is None
    assert payload["error_type"] == "TimeoutExpired"
    assert (report.parent / "stdout.txt").read_text("utf-8") == "partial output\n"


def test_installed_archive_mismatch_is_reported_as_verification(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    installed = root / "addons21" / "12345678"
    (installed / "vendor" / "anki_toolkit").mkdir(parents=True)
    (installed / "__init__.py").write_text("", "utf-8")
    (installed / "vendor" / "anki_toolkit" / "configuration.js").write_text("подмена", "utf-8")
    diagnostics = tmp_path / "diagnostics"
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def succeed(command, *, env, **kwargs):
        Path(env["TOOLKIT_RESULT"]).write_text("ok", "utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(accept.subprocess, "run", succeed)
    with pytest.raises(AssertionError, match=r"configuration\.js"):
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["kind"] == "verification"
    assert payload["phase"] == "verify"
    assert payload["error_type"] == "AssertionError"
    assert payload["result"] == "ok"
    assert (report.parent / "result.txt").read_text("utf-8") == "ok"


def test_diagnostics_failure_keeps_primary_error_and_collected_materials(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    error = subprocess.CalledProcessError(0xC0000005, ["anki"])
    diagnostics = tmp_path / "diagnostics"
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def fail(command, *, cwd, **kwargs):
        (Path(cwd) / "crash.log").write_text("падение", "utf-8")
        raise error

    monkeypatch.setattr(accept.subprocess, "run", fail)
    original = Path.write_text

    def broken_write(self, *args, **kwargs):
        if self.name == "report.json":
            raise PermissionError(13, "Отказано в доступе", str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", broken_write)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    notes = raised.value.__notes__ or []
    assert any("диагностик" in note for note in notes), notes
    (capture,) = diagnostics.glob("capture-*")
    assert (capture / "crash.log").read_text("utf-8") == "падение"
    assert not (capture / "report.json").exists()


def test_incomplete_diagnostics_are_marked_and_keep_available_materials(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    error = subprocess.CalledProcessError(0xC0000005, ["anki"])
    diagnostics = tmp_path / "diagnostics"
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def fail(command, *, cwd, env, **kwargs):
        (Path(cwd) / "crash.log").write_text("падение", "utf-8")
        # Каталог на месте снимка экрана: копирование этой части отчёта невозможно.
        Path(env["TOOLKIT_FRAME"]).mkdir()
        Path(env["TOOLKIT_RESULT"]).write_text("частичный отчёт", "utf-8")
        raise error

    monkeypatch.setattr(accept.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["kind"] == "native_exit"
    assert set(payload["diagnostic_errors"]) == {"frame.png"}
    assert payload["result"] == "частичный отчёт"
    assert (report.parent / "result.txt").read_text("utf-8") == "частичный отчёт"
    assert (report.parent / "crash.log").read_text("utf-8") == "падение"


def _cross_host_plan(tmp_path):
    candidate = make_archive(tmp_path / "candidate.ankiaddon", 260905, 261100)
    root = tmp_path / "root"
    root.mkdir()
    plan = accept.RunPlan(
        accept.Package(candidate, "", "1.2.3", (260905, 261100)),
        (
            accept.Scenario("seed", None, None, "", "1.2.3", (260905, 261100), "source"),
            accept.Scenario("continue", None, None, "", "1.2.3", (260905, 261100), "target"),
        ),
        "test",
    )
    return root, plan


def child_record(executable, aqt):
    return json.dumps(
        {
            "stage": "aqt",
            "executable": executable,
            "python": f"3.13.9 ({executable})",
            "aqt": aqt,
            "anki": aqt,
            "qt": "6.11.2",
        }
    )


def test_child_metadata_belongs_to_the_interpreter_selected_for_the_scenario(tmp_path, monkeypatch):
    root, plan = _cross_host_plan(tmp_path)
    diagnostics = tmp_path / "diagnostics"
    error = subprocess.CalledProcessError(0xC0000005, ["target"])
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def launch(command, *, cwd, env, **kwargs):
        (Path(cwd) / "child.json").write_text(
            child_record(
                "/target/python" if env["TOOLKIT_REVISION"] == "2" else "/source/python",
                "26.11" if env["TOOLKIT_REVISION"] == "2" else "26.09.5",
            ),
            "utf-8",
        )
        if env["TOOLKIT_REVISION"] == "2":
            raise error
        Path(env["TOOLKIT_RESULT"]).write_text("ok", "utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(accept.subprocess, "run", launch)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="/source/python",
            target_executable="/target/python",
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["scenario"] == "continue"
    assert payload["scenario_host"] == "target"
    assert payload["executable"] == "/target/python"
    assert payload["child"]["executable"] == "/target/python"
    assert payload["child"]["aqt"] == "26.11"
    assert payload["child_note"] is None
    assert payload["control"]["executable"] == sys.executable
    assert payload["control"]["python"] == sys.version


def test_missing_child_record_is_unknown_and_not_a_stale_scenario_record(tmp_path, monkeypatch):
    root, plan = _cross_host_plan(tmp_path)
    diagnostics = tmp_path / "diagnostics"
    error = subprocess.CalledProcessError(0xC0000005, ["target"])
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def launch(command, *, cwd, env, **kwargs):
        if env["TOOLKIT_REVISION"] == "2":
            raise error
        (Path(cwd) / "child.json").write_text(child_record("/source/python", "26.09.5"), "utf-8")
        Path(env["TOOLKIT_RESULT"]).write_text("ok", "utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(accept.subprocess, "run", launch)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="/source/python",
            target_executable="/target/python",
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["child"] is None
    assert "не записал" in payload["child_note"]
    assert payload["control"]["executable"] == sys.executable


def test_launch_records_interpreter_before_importing_anki(tmp_path):
    # Заглушка модуля aqt останавливает запуск сразу после первой записи метаданных.
    code = "import sys; sys.modules['aqt'] = None\n" + accept.LAUNCH
    result = subprocess.run(
        [sys.executable, "-I", "-u", "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=100,
    )
    assert result.returncode != 0
    payload = json.loads((tmp_path / accept.CHILD_METADATA).read_text("utf-8"))
    assert payload["stage"] == "interpreter"
    assert Path(payload["executable"]).resolve() == Path(sys.executable).resolve()
    assert payload["python"] == sys.version


def test_incomplete_child_record_reports_unknown_without_substitution(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    error = subprocess.CalledProcessError(0xC0000005, ["anki"])
    diagnostics = tmp_path / "diagnostics"
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def launch(command, *, cwd, **kwargs):
        (Path(cwd) / accept.CHILD_METADATA).write_text(
            json.dumps(
                {
                    "stage": "interpreter",
                    "executable": "/child/python",
                    "python": "3.13.9",
                    "aqt": None,
                    "anki": None,
                    "qt": None,
                }
            ),
            "utf-8",
        )
        raise error

    monkeypatch.setattr(accept.subprocess, "run", launch)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["child"]["stage"] == "interpreter"
    assert payload["child"]["executable"] == "/child/python"
    assert payload["child"]["aqt"] is None
    assert payload["child"]["qt"] is None
    assert "не получены" in payload["child_note"]


def test_complete_child_stage_with_unmeasured_version_names_the_gap(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    error = subprocess.CalledProcessError(0xC0000005, ["anki"])
    diagnostics = tmp_path / "diagnostics"
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def launch(command, *, cwd, **kwargs):
        (Path(cwd) / accept.CHILD_METADATA).write_text(
            json.dumps(
                {
                    "stage": "aqt",
                    "executable": "/child/python",
                    "python": "3.13.9",
                    "aqt": None,
                    "anki": "26.11",
                    "qt": "6.11.2",
                }
            ),
            "utf-8",
        )
        raise error

    monkeypatch.setattr(accept.subprocess, "run", launch)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["child"]["aqt"] is None
    assert payload["child"]["anki"] == "26.11"
    assert "не измерены" in payload["child_note"]
    assert "aqt" in payload["child_note"]
    assert "anki" not in payload["child_note"]


def test_previous_scenario_diagnostics_do_not_leak_into_the_next_report(tmp_path, monkeypatch):
    root, plan = _cross_host_plan(tmp_path)
    diagnostics = tmp_path / "diagnostics"
    error = subprocess.CalledProcessError(0xC0000005, ["target"])
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def launch(command, *, cwd, env, **kwargs):
        if env["TOOLKIT_REVISION"] == "2":
            raise error
        (Path(cwd) / "early-crash.log").write_text("ранний сбой seed", "utf-8")
        (Path(cwd) / "crash.log").write_text("падение seed", "utf-8")
        Path(env["TOOLKIT_RESULT"]).write_text("ok", "utf-8")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(accept.subprocess, "run", launch)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="/source/python",
            target_executable="/target/python",
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["scenario"] == "continue"
    assert payload["crash_log_exists"] is False
    assert not (report.parent / "early-crash.log").exists()
    assert not (report.parent / "crash.log").exists()


def test_posix_signal_termination_is_not_reported_as_native_crash(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    error = subprocess.CalledProcessError(-15, ["anki"])
    _, payload = _failed_run(root, plan, tmp_path / "diagnostics", monkeypatch, error)
    assert payload["kind"] == "signal_exit"
    assert payload["exit_code"] == -15
    assert payload["exit_code_hex"] is None
    assert payload["phase"] == "launch"


def test_startup_error_is_reported_separately_from_python_errors(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    diagnostics = tmp_path / "diagnostics"
    error = FileNotFoundError(2, "Не найден исполняемый файл", "missing-python")
    monkeypatch.setattr(accept, "profile_argument", lambda *args, **kwargs: None)

    def fail(command, **kwargs):
        raise error

    monkeypatch.setattr(accept.subprocess, "run", fail)
    with pytest.raises(FileNotFoundError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["kind"] == "launch_error"
    assert payload["phase"] == "launch"
    assert payload["exit_code"] is None
    assert payload["error_type"] == "FileNotFoundError"


def test_profile_creation_failure_keeps_diagnostics(tmp_path, monkeypatch):
    root, plan = _plan_for_run(tmp_path)
    diagnostics = tmp_path / "diagnostics"
    error = subprocess.CalledProcessError(1, ["anki", "-I", "-c", "profile"])

    def fail(command, *, stdout=None, stderr=None, **kwargs):
        if stdout is not None:
            stdout.write(b"setup line\n")
        if stderr is not None:
            stderr.write(b"setup error\n")
        raise error

    monkeypatch.setattr(accept.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["scenario"] == "profile"
    assert payload["phase"] == "setup"
    assert payload["kind"] == "process_exit"
    assert payload["exit_code"] == 1
    assert (report.parent / "stdout.txt").read_text("utf-8") == "setup line\n"
    assert (report.parent / "stderr.txt").read_text("utf-8") == "setup error\n"


def test_locale_setup_failure_is_reported_for_the_scenario(tmp_path, monkeypatch):
    candidate = make_archive(tmp_path / "candidate.ankiaddon", 260905, 261100)
    root = tmp_path / "root"
    root.mkdir()
    plan = accept.RunPlan(
        accept.Package(candidate, "", "1.2.3", (260905, 261100)),
        (accept.Scenario("continue", None, "en_US", "", "1.2.3", (260905, 261100), "source"),),
        "test",
    )
    diagnostics = tmp_path / "diagnostics"
    error = subprocess.CalledProcessError(1, ["anki", "-I", "-c", "profile"])

    def fail(command, *, stdout=None, stderr=None, **kwargs):
        if "en_US" in command:
            raise error
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(accept.subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        accept.run(
            root,
            plan,
            True,
            source_executable="python",
            target_executable=None,
            diagnostics=diagnostics,
        )
    assert raised.value is error
    (report,) = diagnostics.glob("capture-*/report.json")
    payload = json.loads(report.read_text("utf-8"))
    assert payload["scenario"] == "continue"
    assert payload["phase"] == "setup"
    assert payload["scenario_host"] == "source"


def test_modes_run_concurrently_in_isolated_profiles(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    candidate = make_archive(tmp_path / "candidate.ankiaddon", 260905, 261100)
    profiles: list[tuple[Path, str | None]] = []
    launches: list[tuple[Path, str, str, str]] = []
    roots: set[Path] = set()
    modes: list[bool] = []
    barrier = threading.Barrier(2)
    lock = threading.Lock()

    def profile(executable, root, *, locale, theme, **_options):
        with lock:
            profiles.append((root, theme))

    def launch(command, *, cwd, env, **_options):
        first = False
        with lock:
            if cwd not in roots:
                roots.add(cwd)
                first = True
            launches.append(
                (cwd, env["TOOLKIT_ID"], env["TOOLKIT_FRAME"], env["ANKI_SINGLE_INSTANCE_KEY"])
            )
        if first:
            barrier.wait(timeout=5)
        Path(env["TOOLKIT_RESULT"]).write_text("ok", "utf8")
        with ZipFile(env["TOOLKIT_ARCHIVE"]) as archive:
            archive.extractall(cwd / "addons21" / env["TOOLKIT_ID"])
        return subprocess.CompletedProcess(command, 0)

    original_run = accept.run

    def run(root, plan, server, **options):
        modes.append(server)
        return original_run(root, plan, server, **options)

    monkeypatch.setattr(accept, "profile_argument", profile)
    monkeypatch.setattr(accept, "run", run)
    monkeypatch.setattr(accept.subprocess, "run", launch)
    diagnostics = tmp_path / "diagnostics"
    accept._run_pair(
        accept.Case("upgrade", candidate),
        candidate,
        minimum=False,
        low=260905,
        current=261100,
        candidate_version="1.2.3",
        source_executable="python",
        target_executable=None,
        diagnostics=diagnostics,
    )
    assert set(modes) == {True, False}
    assert len(roots) == 2
    assert {root for root, _ in profiles} == roots
    assert {"dark", "light"} <= {theme for _, theme in profiles}
    assert {installed for _, installed, _, _ in launches} == {
        "12345678",
        "anki_toolkit_local",
    }
    assert len({frame for _, _, frame, _ in launches}) == len(launches) == 6
    assert len({Path(frame).parent for _, _, frame, _ in launches}) == 2
    assert len({key for _, _, _, key in launches}) == len(launches)
    assert all(not root.exists() for root in roots)
    assert diagnostics.is_dir()
