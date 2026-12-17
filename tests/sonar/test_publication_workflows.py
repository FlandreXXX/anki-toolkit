"""Контракты рабочих процессов проверки публикации описания PR.

Разбор структурный: проверяются события и их типы, эффективные права
исполняемого задания, источник checkout, закрепление action, учётные данные и
фактически исполняемый шаг с его окружением. Порядок ключей и блочная или
строчная запись массива на результат не влияют.
"""

from __future__ import annotations

import copy
import re
import shlex

import pytest
import yaml

from tests.sonar.properties import ROOT

CANDIDATE = ROOT / ".github/workflows/pr-body.yml"
TRUSTED = ROOT / ".github/workflows/pr-body-trusted.yml"
VALIDATOR = "python3 .github/scripts/check_coderabbit_comment.py"
CHECKOUT = "actions/checkout"
TOKEN = "${{ github.token }}"
PR_NUMBER = "${{ github.event.pull_request.number }}"
BASE_SHA = "${{ github.event.pull_request.base.sha }}"
EVENTS = {"opened", "edited", "synchronize", "reopened", "ready_for_review"}
READ_ONLY = {"contents": "read", "pull-requests": "read"}
# Ссылки на код кандидата и на секреты недопустимы в доверенном процессе.
FORBIDDEN = ("head.sha", "head.ref", "head.repo", "merge_commit_sha", "refs/pull", "secrets.")
TOP_LEVEL = {"name", "on", True, "permissions", "concurrency", "jobs"}
JOB_KEYS = {"name", "runs-on", "timeout-minutes", "steps", "permissions"}
STEP_KEYS = {"name", "uses", "with", "env", "run"}


def load(path, text: str | None = None) -> dict:
    return yaml.safe_load(text if text is not None else path.read_text(encoding="utf-8"))


def triggers(workflow: dict) -> dict:
    # PyYAML читает незаключённое в кавычки on как логическое значение YAML 1.1.
    value = workflow.get("on", workflow.get(True))
    assert isinstance(value, dict)
    return value


def event_types(workflow: dict) -> set[str]:
    configuration = next(iter(triggers(workflow).values())) or {}
    types = configuration.get("types")
    return set() if types is None else set(types)


def only_job(workflow: dict) -> dict:
    assert isinstance(workflow.get("jobs"), dict)
    assert len(workflow["jobs"]) == 1, "Ожидалось одно исполняемое задание."
    return next(iter(workflow["jobs"].values()))


def action(step: dict) -> str:
    return step.get("uses", "").partition("@")[0]


def actions(job: dict) -> list[str]:
    return [action(step) for step in job["steps"]]


def effective_permissions(workflow: dict, job: dict) -> dict:
    permissions = job.get("permissions", workflow.get("permissions", {}))
    assert isinstance(permissions, dict), "Права должны быть явным набором."
    return permissions


def checkout_step(job: dict) -> dict:
    matches = [step for step in job["steps"] if action(step) == CHECKOUT]
    assert len(matches) == 1, "Ожидался один шаг получения репозитория."
    return matches[0]


def validator_step(job: dict) -> dict:
    matches = [step for step in job["steps"] if action(step) == ""]
    assert len(matches) == 1, "Ожидался один исполняемый шаг."
    return matches[0]


def scalars(value) -> list[str]:
    if isinstance(value, dict):
        return [str(key) for key in value] + [
            item for entry in value.values() for item in scalars(entry)
        ]
    if isinstance(value, list):
        return [item for entry in value for item in scalars(entry)]
    return [str(value)]


def script_lines(step: dict) -> list[str]:
    """Исполняемые строки скрипта без пустых строк и комментариев оболочки."""
    return [
        line.strip()
        for line in step.get("run", "").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def assert_shape(workflow: dict, job: dict) -> None:
    assert set(workflow) <= TOP_LEVEL, set(workflow) - TOP_LEVEL
    assert set(job) <= JOB_KEYS, set(job) - JOB_KEYS
    for step in job["steps"]:
        assert set(step) <= STEP_KEYS, set(step) - STEP_KEYS
        if uses := step.get("uses"):
            assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", uses), f"Не полный SHA: {uses}"


def assert_validator_step(job: dict) -> None:
    step = validator_step(job)
    lines = script_lines(step)
    # Нормализация пробелов склеила бы две отдельные команды в одну строку.
    assert len(lines) == 1, f"Ожидалась одна исполняемая строка: {lines}"
    assert shlex.split(lines[0]) == shlex.split(VALIDATOR), lines[0]
    assert step.get("env") == {"PR_NUMBER": PR_NUMBER, "GITHUB_TOKEN": TOKEN}


def assert_candidate(workflow: dict) -> None:
    assert set(triggers(workflow)) == {"pull_request"}
    assert event_types(workflow) == EVENTS
    job = only_job(workflow)
    assert job["name"] == "Структура PR"
    assert job["runs-on"] == "ubuntu-latest"
    assert effective_permissions(workflow, job) == READ_ONLY
    assert_shape(workflow, job)
    assert actions(job) == [CHECKOUT, ""]
    checkout = checkout_step(job)
    # Кандидат проверяет опубликованное состояние кодом самого PR.
    assert checkout.get("with") == {"persist-credentials": False}
    assert_validator_step(job)


def assert_trusted(workflow: dict) -> None:
    assert set(triggers(workflow)) == {"pull_request_target"}
    assert event_types(workflow) == EVENTS
    job = only_job(workflow)
    assert job["name"] == "Доверенная структура PR"
    assert job["runs-on"] == "ubuntu-latest"
    assert effective_permissions(workflow, job) == READ_ONLY
    assert (
        job.get("if")
        == "github.event.pull_request.base.ref == github.event.repository.default_branch"
    )
    assert_shape(workflow, {key: value for key, value in job.items() if key != "if"})
    assert actions(job) == [CHECKOUT, ""]
    checkout = checkout_step(job)
    # Точный набор параметров: лишний path изменил бы расположение репозитория.
    assert checkout.get("with") == {"ref": BASE_SHA, "persist-credentials": False}
    assert_validator_step(job)
    for value in scalars(workflow):
        for token in FORBIDDEN:
            assert token not in value, f"Доверенный процесс ссылается на {token!r}."


def test_candidate_workflow_checks_published_objects_with_pr_code() -> None:
    assert_candidate(load(CANDIDATE))


def test_trusted_workflow_uses_only_the_exact_base_sha() -> None:
    workflow = load(TRUSTED)
    assert_trusted(workflow)
    del only_job(workflow)["if"]
    with pytest.raises(AssertionError):
        assert_trusted(workflow)


def test_semantics_do_not_depend_on_key_order_or_sequence_style() -> None:
    for path, contract in ((CANDIDATE, assert_candidate), (TRUSTED, assert_trusted)):
        original = load(path)
        reordered = {key: original[key] for key in reversed(list(original))}
        job_name = next(iter(reordered["jobs"]))
        job = reordered["jobs"][job_name]
        reordered["jobs"][job_name] = {key: job[key] for key in reversed(list(job))}
        contract(reordered)
        inline = load(path, text=yaml.safe_dump(original, default_flow_style=True))
        contract(inline)


def test_contract_predicates_reject_tampering() -> None:
    workflow = load(TRUSTED)
    job = only_job(workflow)

    head_ref = copy.deepcopy(workflow)
    only_job(head_ref)["steps"][0]["with"]["ref"] = "${{ github.event.pull_request.head.sha }}"
    with pytest.raises(AssertionError):
        assert_trusted(head_ref)

    write_access = copy.deepcopy(workflow)
    only_job(write_access)["permissions"] = {"contents": "write", "pull-requests": "read"}
    with pytest.raises(AssertionError):
        assert_trusted(write_access)

    extra_step = copy.deepcopy(workflow)
    only_job(extra_step)["steps"].append(
        {"name": "Получить код кандидата", "run": "git fetch origin pull/1/head"}
    )
    with pytest.raises(AssertionError):
        assert_trusted(extra_step)

    credentials = copy.deepcopy(workflow)
    only_job(credentials)["steps"][0]["with"]["persist-credentials"] = True
    with pytest.raises(AssertionError):
        assert_trusted(credentials)

    assert job["steps"][0]["with"]["ref"] == BASE_SHA

    candidate = load(CANDIDATE)
    wrong_command = copy.deepcopy(candidate)
    only_job(wrong_command)["steps"][1]["run"] = "python3 .github/scripts/check_pr_body.py"
    with pytest.raises(AssertionError):
        assert_candidate(wrong_command)

    wrong_token = copy.deepcopy(candidate)
    only_job(wrong_token)["steps"][1]["env"]["GITHUB_TOKEN"] = "${{ secrets.EXTRA }}"
    with pytest.raises(AssertionError):
        assert_candidate(wrong_token)

    split_command = copy.deepcopy(candidate)
    only_job(split_command)["steps"][1]["run"] = (
        "python3\n.github/scripts/check_coderabbit_comment.py\n"
    )
    with pytest.raises(AssertionError):
        assert_candidate(split_command)

    path_override = copy.deepcopy(workflow)
    only_job(path_override)["steps"][0]["with"]["path"] = "sub"
    with pytest.raises(AssertionError):
        assert_trusted(path_override)


@pytest.mark.parametrize("source", ["actions/cache", "actions/download-artifact"])
def test_trusted_job_rejects_restored_inputs(source: str) -> None:
    workflow = load(TRUSTED)
    only_job(workflow)["steps"].insert(1, {"uses": source + "@" + "a" * 40})
    with pytest.raises(AssertionError):
        assert_trusted(workflow)
