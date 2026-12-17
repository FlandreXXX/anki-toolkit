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
    pytest_command = ["uv", "run", "--locked", "--no-build", "--group", "visual", "pytest"]
    tests = command_step(coverage, *pytest_command)
    c8_command = ["frontend/node_modules/.bin/c8", "report"]
    c8 = command_step(coverage, *c8_command)
    validate = command_step(coverage, *shlex.split(PRODUCER_VALIDATOR))
    upload = action_step(coverage, "actions/upload-artifact")
    ordered(coverage, checkout, sync, tests, c8, validate, upload)
    assert not {"ref", "repository", "path"}.intersection(checkout.get("with", {}))

    assert command(sync) == ["uv", "sync", "--locked", "--no-build", "--group", "visual"]
    assert sorted(command(tests)[len(pytest_command) :]) == sorted(
        ["--cov=anki_toolkit", "--cov-branch", "--cov-report=xml"]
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
    run = next(step for step in steps if step.get("name") == "Live-приёмка установленных словарей")
    upload = action_step(live["jobs"]["live"], "actions/upload-artifact")
    command = next(
        line.strip() for line in run["run"].splitlines() if line.strip().startswith("uv run ")
    )
    assert '--workdir "$env:RUNNER_TEMP/live-dictionary-network-work"' in command
    assert upload["with"]["path"] == "diagnostics-live"
