"""Контракты рабочего процесса покрытия и сканирования SonarQube Cloud."""

from __future__ import annotations

import re
import shlex
import tomllib
from pathlib import Path

import pytest
import yaml

from tests.sonar.properties import ROOT, parse_properties
from tests.sonar.reports import FRONTEND_REPORT, FRONTEND_SURFACE, PYTHON_EXCLUDED, PYTHON_REPORT

WORKFLOW = ROOT / ".github/workflows/ci.yml"
ROOT_SYNC = shlex.split(
    "uv sync --locked --no-build --group visual --group build "
    "--no-build-isolation-package anki-toolkit"
)
DESKTOP = "tests/e2e/desktop"
AUTH = "SonarSource/sonarqube-auth-action"
SCAN = "SonarSource/sonarqube-scan-action"
VALIDATOR = "python3 -X utf8 tests/sonar/reports.py"
PRODUCER_VALIDATOR = "uv run --no-sync python -X utf8 -m tests.sonar.producer"
# Разрешённые команды сверки в задании с доступом к OIDC.
BINDING_CHECK = r"""
set -eu
expected_organization=$(grep -m1 '^sonar\.organization=' sonar-project.properties | cut -d= -f2-)
expected_key=$(grep -m1 '^sonar\.projectKey=' sonar-project.properties | cut -d= -f2-)
test -n "$ORGANIZATION" && test -n "$PROJECT_KEY"
test "$ORGANIZATION" = "$expected_organization"
test "$PROJECT_KEY" = "$expected_key"
"""
GATE = (
    "vars.SONAR_ANALYSIS_ENABLED == 'true' && "
    "(github.event_name == 'push' || (github.event_name == 'pull_request' && "
    "github.event.pull_request.head.repo.full_name == github.repository))"
)


@pytest.fixture(scope="module")
def workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def action(step: dict) -> str:
    return step.get("uses", "").partition("@")[0]


def action_step(job: dict, identifier: str) -> dict:
    matches = [step for step in job["steps"] if action(step) == identifier]
    assert len(matches) == 1, f"Ожидался один шаг {identifier}."
    return matches[0]


def command(step: dict) -> list[str]:
    script = step.get("run", "").replace("\\\n", "")
    lines = [
        line for line in script.splitlines() if line.strip() and not line.lstrip().startswith("#")
    ]
    return shlex.split(lines[0]) if len(lines) == 1 else []


def command_step(job: dict, *prefix: str) -> dict:
    matches = [step for step in job["steps"] if command(step)[: len(prefix)] == list(prefix)]
    assert len(matches) == 1, f"Ожидалась одна команда {' '.join(prefix)}."
    return matches[0]


def required(step: dict) -> None:
    assert step.get("if") in (None, "${{ success() }}", "success()")
    assert step.get("continue-on-error", False) is False
    assert step.get("working-directory", ".") in (".", "${{ github.workspace }}")
    assert step.get("shell", "bash") == "bash"


def ordered(job: dict, *sequence: dict) -> None:
    indices = [job["steps"].index(step) for step in sequence]
    assert indices == sorted(set(indices)), f"Нарушена последовательность шагов: {indices}"
    for step in sequence:
        required(step)


def test_required_contexts_are_still_produced(workflow: dict) -> None:
    checks = workflow["jobs"]["checks"]
    assert checks["runs-on"] == "${{ matrix.os }}"
    assert set(checks["strategy"]["matrix"]) == {"os"}
    platforms = checks["strategy"]["matrix"]["os"]
    assert platforms == ["ubuntu-latest", "windows-latest"]
    produced = {checks["name"].replace("${{ matrix.os }}", platform) for platform in platforms}
    assert {"Проверки (ubuntu-latest)", "Проверки (windows-latest)"} <= produced
    assert checks["strategy"]["fail-fast"] is False


def test_chromium_runs_both_isolated_pages_and_capture(workflow: dict) -> None:
    checks = workflow["jobs"]["checks"]
    steps = [
        step
        for step in checks["steps"]
        if step.get("env", {}).get("ANKI_TOOLKIT_BROWSER_CHECK") == "1"
    ]
    assert len(steps) == 1
    step = steps[0]
    assert step["if"] == "runner.os == 'Linux'"
    assert not step.get("continue-on-error", False)
    assert command(step) == [
        "uv",
        "run",
        "--no-sync",
        "pytest",
        "-n",
        "auto",
        "tests/test_visual_browser.py",
        "tests/test_visual_capture.py",
    ]


def test_release_chain_waits_only_for_active_platforms(workflow: dict) -> None:
    jobs = workflow["jobs"]
    desktop = jobs["desktop"]
    assert desktop["name"] == "Установка Anki (${{ matrix.os }})"
    assert set(desktop["strategy"]["matrix"]) == {"os"}
    assert desktop["strategy"]["matrix"]["os"] == ["ubuntu-latest", "windows-latest"]
    assert desktop["strategy"]["fail-fast"] is False
    assert desktop["runs-on"] == "${{ matrix.os }}"
    assert desktop["needs"] == ["checks", "previous"]
    assert jobs["release"]["needs"] == ["checks", "coverage", "sonar", "desktop"]
    assert jobs["ankiweb"]["needs"] == ["checks", "release", "previous"]
    publication_guard = (
        "github.event_name == 'push' && github.ref == 'refs/heads/main' && "
        "github.repository == 'FlandreXXX/anki-toolkit'"
    )
    assert " ".join(jobs["release"]["if"].split()) == publication_guard
    assert " ".join(jobs["ankiweb"]["if"].split()) == publication_guard


def test_scanning_is_opt_in_for_trusted_events(workflow: dict) -> None:
    # PyYAML читает незаключённое в кавычки on как логическое значение YAML 1.1.
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict)
    assert set(triggers) == {"push", "pull_request"}
    assert triggers["push"] == {"branches": ["main"]}
    assert triggers["pull_request"] in (None, {})
    condition = " ".join(workflow["jobs"]["sonar"]["if"].split())
    condition = condition.removeprefix("${{").removesuffix("}}").strip()
    assert condition == GATE


def test_scanning_job_runs_after_coverage_on_linux(workflow: dict) -> None:
    scan = workflow["jobs"]["sonar"]
    assert scan["needs"] in ("coverage", ["coverage"])
    assert scan["runs-on"] == "ubuntu-latest"
    coverage = workflow["jobs"]["coverage"]
    assert coverage["runs-on"] == "ubuntu-latest"
    assert not coverage.get("needs")
    assert not coverage.get("strategy")
    required(coverage)
    assert coverage.get("defaults", {}).get("run", {}) in ({}, {"shell": "bash"})
    assert not workflow.get("defaults")


def test_only_scanning_requests_an_oidc_token(workflow: dict) -> None:
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert jobs["sonar"]["permissions"] == {"contents": "read", "id-token": "write"}
    for key, job in jobs.items():
        if key == "sonar":
            continue
        permissions = job.get("permissions", {})
        assert permissions == "read-all" or (
            isinstance(permissions, dict) and permissions.get("id-token") != "write"
        ), key
        assert not {AUTH, SCAN}.intersection(map(action, job["steps"])), key


def test_actions_are_pinned_to_full_shas_and_checkout_is_credential_free(workflow: dict) -> None:
    for name, job in workflow["jobs"].items():
        for step in job["steps"]:
            if uses := step.get("uses"):
                assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", uses), f"Не полный SHA: {uses}"
            if action(step) == "actions/checkout":
                assert step["with"]["persist-credentials"] is False, name


def test_privileged_steps_only_validate_authenticate_and_scan(workflow: dict) -> None:
    job = workflow["jobs"]["sonar"]
    assert set(job) <= {"name", "needs", "runs-on", "if", "permissions", "steps", "timeout-minutes"}
    checkout, download, validate, auth, binding, scan = job["steps"]
    assert list(map(action, job["steps"])) == [
        "actions/checkout",
        "actions/download-artifact",
        "",
        AUTH,
        "",
        SCAN,
    ]
    ordered(job, checkout, download, validate, auth, binding, scan)
    assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}
    assert command(validate) == shlex.split(VALIDATOR)
    assert auth["with"] == {"export-env": False}

    auth_id = auth["id"]
    assert re.fullmatch(r"[a-zA-Z_][\w-]*", auth_id)
    outputs = f"steps.{auth_id}.outputs."
    assert binding["env"] == {
        "ORGANIZATION": f"${{{{ {outputs}organization }}}}",
        "PROJECT_KEY": f"${{{{ {outputs}project-key }}}}",
    }
    assert scan["env"] == {"SONAR_TOKEN": f"${{{{ {outputs}sonar-token }}}}"}
    for step in (checkout, download, validate, auth):
        assert not step.get("env")
    for step in (validate, binding):
        assert not step.get("with")

    lines = binding["run"].splitlines()
    assert [
        line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")
    ] == (BINDING_CHECK.strip().splitlines())
    assert not workflow.get("env")
    for candidate in workflow["jobs"].values():
        assert "SONAR_TOKEN" not in candidate.get("env", {})
        for step in candidate["steps"]:
            if step is not scan:
                assert "SONAR_TOKEN" not in step.get("env", {})


def test_scanning_pins_the_host_and_waits_for_the_quality_gate(workflow: dict) -> None:
    scan = action_step(workflow["jobs"]["sonar"], SCAN)
    assert set(scan["with"]) == {"args"}
    assert sorted(shlex.split(scan["with"]["args"])) == sorted(
        [
            "-Dsonar.host.url=https://sonarcloud.io",
            "-Dsonar.qualitygate.wait=true",
            "-Dsonar.qualitygate.timeout=300",
        ]
    )
    config = parse_properties()
    assert "sonar.host.url" not in config
    assert "sonar.qualitygate.wait" not in config
    assert "sonar.qualitygate.timeout" not in config


def test_coverage_reports_are_transferred_within_the_same_run(workflow: dict) -> None:
    upload = action_step(workflow["jobs"]["coverage"], "actions/upload-artifact")["with"]
    download = action_step(workflow["jobs"]["sonar"], "actions/download-artifact")["with"]
    assert upload["name"] == "coverage-reports-${{ github.run_id }}"
    artifact_root = Path(upload["path"])
    assert artifact_root == Path(download["path"])
    for report in (PYTHON_REPORT, FRONTEND_REPORT):
        assert report != artifact_root
        assert report.is_relative_to(artifact_root)
    assert set(download) == {"name", "path"}
    assert download["name"] == upload["name"]
    assert upload["if-no-files-found"] == "error"
    assert upload["overwrite"] is True
    assert 0 < int(upload["retention-days"]) <= 90


def test_coverage_producers_and_validation_use_the_configured_paths(workflow: dict) -> None:
    coverage = workflow["jobs"]["coverage"]
    checkout = action_step(coverage, "actions/checkout")
    sync = command_step(coverage, "uv", "sync")
    pytest_command = ["uv", "run", "--no-sync", "pytest"]
    tests = command_step(coverage, *pytest_command)
    c8_command = ["frontend/node_modules/.bin/c8", "report"]
    c8 = command_step(coverage, *c8_command)
    validate = command_step(coverage, *shlex.split(PRODUCER_VALIDATOR))
    upload = action_step(coverage, "actions/upload-artifact")
    ordered(coverage, checkout, sync, tests, c8, validate, upload)
    assert not {"ref", "repository", "path"}.intersection(checkout.get("with", {}))

    assert command(sync) == ROOT_SYNC
    assert sorted(command(tests)[len(pytest_command) :]) == sorted(
        ["-n", "auto", "--cov=anki_toolkit", "--cov-branch", "--cov-report=xml"]
    )
    assert command(validate) == shlex.split(PRODUCER_VALIDATOR)

    directory = tests["env"]["NODE_V8_COVERAGE"]
    assert re.fullmatch(r"\$\{\{\s*runner\.temp\s*\}\}/[\w-]+", directory)
    for step in (coverage, *(step for step in coverage["steps"] if step is not tests)):
        assert "NODE_V8_COVERAGE" not in step.get("env", {})
    assert sorted(command(c8)[len(c8_command) :]) == sorted(
        [
            "--all",
            f"--src={FRONTEND_SURFACE.as_posix()}",
            "--reporter=lcovonly",
            f"--temp-directory={directory}",
            f"--report-dir={FRONTEND_REPORT.parent.as_posix()}",
        ]
    )

    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    python_coverage = settings["tool"]["coverage"]
    sonar = parse_properties()
    assert python_coverage["xml"]["output"] == PYTHON_REPORT.as_posix()
    assert python_coverage["run"]["relative_files"] is True
    assert python_coverage["run"]["omit"] == [f"{PYTHON_EXCLUDED.as_posix()}/**"]
    assert sonar["sonar.python.coverage.reportPaths"] == PYTHON_REPORT.as_posix()
    assert sonar["sonar.javascript.lcov.reportPaths"] == FRONTEND_REPORT.as_posix()
    assert FRONTEND_REPORT.name == "lcov.info"


def test_pytest_uses_xdist_eight_locally_and_auto_in_ci(workflow: dict) -> None:
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    addopts = shlex.split(settings["tool"]["pytest"]["ini_options"]["addopts"])
    assert addopts[addopts.index("-n") :] == ["-n", "8"]
    runs = [
        shlex.split(line)
        for job in workflow["jobs"].values()
        for step in job["steps"]
        for line in step.get("run", "").splitlines()
        if line.lstrip().startswith("uv run ") and " pytest" in line
    ]
    assert len(runs) == 4
    for args in runs:
        assert args[args.index("pytest") + 1 : args.index("pytest") + 3] == ["-n", "auto"]


def test_node_version_is_shared_between_checks_and_coverage(workflow: dict) -> None:
    jobs = workflow["jobs"]
    checks = action_step(jobs["checks"], "actions/setup-node")
    coverage = action_step(jobs["coverage"], "actions/setup-node")
    ordered(jobs["coverage"], coverage)
    live = yaml.safe_load(
        WORKFLOW.with_name("live-dictionary-network.yml").read_text(encoding="utf-8")
    )
    desktop = action_step(live["jobs"]["live"], "actions/setup-node")
    for setup in checks, coverage, desktop:
        assert setup["with"]["node-version"]
        assert "node-version-file" not in setup["with"]
        assert setup["with"]["node-version"] == checks["with"]["node-version"]


def test_live_profile_is_outside_uploaded_diagnostics() -> None:
    live = yaml.safe_load(
        WORKFLOW.with_name("live-dictionary-network.yml").read_text(encoding="utf-8")
    )
    steps = live["jobs"]["live"]["steps"]
    run = next(step for step in steps if "tests/e2e/desktop/live.py" in step.get("run", ""))
    upload = action_step(live["jobs"]["live"], "actions/upload-artifact")
    command = next(
        line.strip() for line in run["run"].splitlines() if line.strip().startswith("uv run ")
    )
    assert '--workdir "$env:RUNNER_TEMP/live-dictionary-network-work"' in command
    assert run["env"] == {"MODE": "${{ inputs.mode }}"}
    assert '--mode "$env:MODE"' in command
    assert "${{ inputs." not in command
    assert upload["with"]["path"] == "diagnostics-live"
    (install,) = [step["run"] for step in steps if "msiexec.exe" in step.get("run", "")]
    assert "https://api.github.com/repos/ankitects/anki/releases/tags/$version" in install
    assert "https://github.com/ankitects/anki/releases/download/$version/" in install
    assert install.index("$asset.browser_download_url -cne $url") < install.index(
        "Invoke-WebRequest"
    )
    assert (
        install.index("Get-FileHash -Algorithm SHA256")
        < install.index("$actual -ne $asset.digest.Substring(7)")
        < install.index("Start-Process msiexec.exe")
    )


def test_ci_tool_and_build_dependencies_are_pinned() -> None:
    pin = (ROOT / ".github/requirements.txt").read_text().strip()
    assert re.fullmatch(r"uv==\d+\.\d+\.\d+", pin)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    (backend,) = project["build-system"]["requires"]
    assert re.fullmatch(r"hatchling==\d+\.\d+\.\d+", backend)
    assert backend in project["dependency-groups"]["build"]
    for folder in (ROOT, ROOT / DESKTOP, ROOT / DESKTOP / "minimum"):
        packages = tomllib.loads((folder / "uv.lock").read_text(encoding="utf-8"))["package"]
        for package in packages:
            if package["source"] in ({"editable": "."}, {"virtual": "."}):
                continue
            assert package["source"] == {"registry": "https://pypi.org/simple"}
            assert package["wheels"]
            for wheel in package["wheels"]:
                assert wheel["url"].startswith("https://files.pythonhosted.org/packages/")
                assert re.fullmatch(r"sha256:[0-9a-f]{64}", wheel["hash"])


def check_environment(job: dict, expected: set[str]) -> None:
    setup = action_step(job, "astral-sh/setup-uv")
    assert setup["with"] == {
        "version-file": ".github/requirements.txt",
        "require-checksums": True,
        "enable-cache": False,
    }
    ordered(job, action_step(job, "actions/checkout"), setup)
    prepared: set[str] = set()
    for step in job["steps"]:
        minimum = step.get("env", {}).get("UV_PROJECT_ENVIRONMENT")
        for line in step.get("run", "").splitlines():
            line = line.strip().removeprefix('"${prefix[@]}" ')
            if not line.startswith("uv "):
                continue
            assert job["steps"].index(step) > job["steps"].index(setup)
            args = shlex.split(line)
            project = args[args.index("--project") + 1] if "--project" in args else "."
            if minimum:
                assert minimum == "${{ runner.temp }}/minimum-python"
                assert args[args.index("--python") + 1] == "$minimum"
                project = minimum
            check_uv_command(args, project, prepared)
    assert prepared == expected


def check_uv_command(args: list[str], project: str, prepared: set[str]) -> None:
    if args[1] == "sync":
        if project.startswith(DESKTOP):
            assert args == ["uv", "sync", "--locked", "--no-build", "--project", project]
        else:
            assert args == ROOT_SYNC + (["--python", "$minimum"] if project != "." else [])
        prepared.add(project)
    elif args[1] == "run":
        if "--no-project" in args:
            assert args[2:5] == [
                "--no-project",
                "--python",
                "${{ runner.temp }}/verify-venv",
            ]
        else:
            assert project in prepared
            assert "--no-sync" in args
            assert not {"--with", "--with-editable", "--with-requirements"} & {
                arg.partition("=")[0] for arg in args
            }
    elif args[1] == "build":
        assert "." in prepared
        assert args[2:6] == ["--offline", "--no-build-isolation", "--python", ".venv"]
    elif args[1:3] == ["pip", "sync"]:
        assert {"--no-build", "--require-hashes"} <= set(args)
    elif args[1] in {"export", "lock"}:
        assert "--no-build" in args
        assert "--no-build-isolation-package" in args
        assert args[args.index("--no-build-isolation-package") + 1] == "anki-toolkit"
        if args[1] == "export":
            assert {"--locked", "--offline", "--no-emit-project"} <= set(args)
        else:
            assert "--check" in args
    else:
        assert args[1] == "venv"


def test_preparation_before_execution(workflow: dict) -> None:
    live = yaml.safe_load(WORKFLOW.with_name("live-dictionary-network.yml").read_text("utf8"))
    jobs = workflow["jobs"]
    check_environment(jobs["checks"], {".", "${{ runner.temp }}/minimum-python"})
    check_environment(jobs["coverage"], {"."})
    check_environment(jobs["desktop"], {DESKTOP, DESKTOP + "/minimum"})
    check_environment(live["jobs"]["live"], {".", DESKTOP})


@pytest.mark.parametrize("flag", ["--locked", "--no-build", "--no-sync", "--offline"])
def test_missing_guarantees_are_detected(flag: str) -> None:
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["checks"]
    for step in job["steps"]:
        if flag in step.get("run", ""):
            step["run"] = step["run"].replace(flag + " ", "")
    with pytest.raises(AssertionError):
        check_environment(job, {".", "${{ runner.temp }}/minimum-python"})


def test_late_sync_is_detected() -> None:
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["coverage"]
    sync = command_step(job, "uv", "sync")
    job["steps"].remove(sync)
    job["steps"].append(sync)
    with pytest.raises(AssertionError):
        check_environment(job, {"."})


def test_candidate_and_publication_boundaries(workflow: dict) -> None:
    jobs = workflow["jobs"]
    checks = jobs["checks"]
    assert "env" not in checks
    token_steps = [step for step in checks["steps"] if "GH_TOKEN" in step.get("env", {})]
    assert list(map(command, token_steps)) == [["python3", ".github/scripts/release.py", "check"]]
    node = action_step(jobs["ankiweb"], "actions/setup-node")["with"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", node["node-version"])
    assert node["package-manager-cache"] is False
    for name in ("desktop", "release", "ankiweb"):
        steps = jobs[name]["steps"]
        (download,) = [step for step in steps if step.get("with", {}).get("path") == "candidate"]
        assert download["with"] == {
            "artifact-ids": "${{ needs.checks.outputs.package }}",
            "merge-multiple": True,
            "path": "candidate",
        }
        (verify,) = [step for step in steps if "candidate/SHA256SUMS" in step.get("run", "")]
        assert verify["env"] == {"SUM": "${{ needs.checks.outputs.sum }}"}
        assert command(verify) == shlex.split(
            'test -n "$SUM" && test "$(openssl dgst -sha256 -r candidate/SHA256SUMS '
            """| cut -d' ' -f1)" = "$SUM" """
        )
        assert steps.index(download) < steps.index(verify)
        assert all("uv build" not in step.get("run", "") for step in steps)
