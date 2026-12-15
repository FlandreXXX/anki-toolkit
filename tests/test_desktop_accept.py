import importlib.util
import json
import subprocess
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
