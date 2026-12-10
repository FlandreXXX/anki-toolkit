"""Топология CI для сканирования: сохранность существующих проверок и границ доверия.

Задание сканирования легко сделать «зелёным» и бесполезным: расширив права матрицы,
потеряв обязательный контекст или позволив сканеру исполняться с токеном в одном
задании с тестами. Проверки ниже описывают именно эти свойства — разбором рабочего
процесса, а не запуском GitHub Actions.

Разбор YAML не заменяет реальный прогон: он подтверждает только заявленную
структуру. Фактическое поведение (публикация check-run, результат Quality Gate)
устанавливается по реальному запуску.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


@pytest.fixture(scope="module")
def workflow() -> dict:
    yaml = pytest.importorskip("yaml", reason="Для разбора рабочего процесса нужен PyYAML.")
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def steps(job: dict) -> list[dict]:
    """Плоский список шагов задания."""
    return job.get("steps", [])


def runs(job: dict) -> str:
    """Все команды задания одной строкой: разрешения проверяются по факту вызова."""
    return "\n".join(step.get("run", "") for step in steps(job))


def test_required_contexts_and_matrix_are_preserved(workflow: dict) -> None:
    """Имена обязательных заданий и матрица не меняются.

    Ruleset `Protect main` требует `Проверки (ubuntu-latest)` и
    `Проверки (windows-latest)`. Переименование задания или удаление ОС из матрицы
    сняло бы обязательную проверку, не изменив ни строчки в ruleset.
    """
    checks = workflow["jobs"]["checks"]

    assert checks["name"] == "Проверки (${{ matrix.os }})"
    assert checks["strategy"]["matrix"]["os"] == [
        "ubuntu-latest",
        "windows-latest",
        "macos-latest",
    ]
    # Неудачная ОС не должна отменять остальные: иначе шумная ошибка скрывает причину.
    assert checks["strategy"]["fail-fast"] is False


def test_concurrency_semantics_are_preserved(workflow: dict) -> None:
    """Повторный прогон не снимает проверки текущего коммита.

    Отмена разрешена только первой попытке: повторный запуск использует ту же
    ссылку pull request и исходный коммит.
    """
    assert workflow["concurrency"]["cancel-in-progress"] == "${{ github.run_attempt == 1 }}"
    assert workflow["concurrency"]["group"] == "${{ github.workflow }}-${{ github.ref }}"


def test_top_level_permissions_stay_read_only(workflow: dict) -> None:
    """Права по умолчанию остаются только на чтение содержимого."""
    assert workflow["permissions"] == {"contents": "read"}


def test_only_the_scanning_job_may_request_an_oidc_token(workflow: dict) -> None:
    """`id-token: write` выдан ровно одному заданию.

    Это главная граница доверия: тесты, сборка и install scripts исполняют код из
    рабочей копии, и ни одно из них не должно иметь права получить токен.
    """
    holders = [
        name
        for name, job in workflow["jobs"].items()
        if (job.get("permissions") or {}).get("id-token") == "write"
    ]

    assert holders == ["sonar"], f"Право на OIDC выдано не только сканированию: {holders}"

    scanning = workflow["jobs"]["sonar"]
    assert scanning["permissions"] == {"contents": "read", "id-token": "write"}


def test_scanning_job_does_not_run_tests_or_build(workflow: dict) -> None:
    """Сканирование не дублирует тестовый прогон и не собирает артефакты.

    Отделение получения токена от исполнения тестов и сборки — прямое требование
    границы доверия, а не удобство.
    """
    command = runs(workflow["jobs"]["sonar"])

    for forbidden in ("pytest", "uv build", "pnpm", "uv sync", "install"):
        assert forbidden not in command, f"Задание сканирования исполняет {forbidden!r}."

    # Оно выполняется после покрытия и только на Linux.
    assert workflow["jobs"]["sonar"]["needs"] == "coverage"
    assert workflow["jobs"]["sonar"]["runs-on"] == "ubuntu-latest"


def test_checkout_for_scanning_is_complete_and_credential_free(workflow: dict) -> None:
    """Полная история нужна для New Code, а сохранённые учётные данные — нет."""
    checkout = next(
        step for step in steps(workflow["jobs"]["sonar"]) if "checkout" in str(step.get("uses"))
    )

    assert checkout["with"]["fetch-depth"] == 0
    assert checkout["with"]["persist-credentials"] is False


def test_scanner_actions_are_pinned_to_full_shas(workflow: dict) -> None:
    """Ссылки на сторонние действия закреплены полным SHA.

    Подвижный тег — исполняемый код, который может быть перенаправлен без участия
    проекта. Версия в комментарии нужна только для удобства чтения.
    """
    pinned = {}
    for job in workflow["jobs"].values():
        for step in steps(job):
            uses = step.get("uses")
            if not uses:
                continue
            reference = uses.partition(" # ")[0]
            _, _, sha = reference.partition("@")
            assert re.fullmatch(r"[0-9a-f]{40}", sha), f"Не полный SHA: {uses}"
            pinned[reference.split("@")[0]] = sha

    assert pinned["SonarSource/sonarqube-auth-action"] == (
        "b372e2c2930aadfcc4f4399446da1e12772709ad"
    )
    assert pinned["SonarSource/sonarqube-scan-action"] == (
        "70bad232163b09d998ea0707ee80c0ec80798c16"
    )


def test_no_long_lived_sonar_secret_is_used(workflow: dict) -> None:
    """Постоянный токен и PAT не используются.

    Допустима единственная форма — временный токен из OIDC-шага, переданный шагу
    сканирования через переменную окружения.
    """
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "secrets.SONAR_TOKEN" not in text
    # Единственное присваивание — шаг сканирования; второе упоминание в тексте
    # допустимо только в комментарии, объясняющем, почему переменная не экспортируется.
    assignments = [
        line.strip()
        for line in text.splitlines()
        if "SONAR_TOKEN" in line and not line.strip().startswith("#")
    ]
    assert assignments == ["SONAR_TOKEN: ${{ steps.auth.outputs.sonar-token }}"], assignments
    # Токен не передаётся через выходы задания, артефакты или отчёты.
    assert "outputs.sonar-token" not in text.replace("steps.auth.outputs.sonar-token", ""), (
        "Временный токен не должен передаваться через выходы задания."
    )


def test_token_is_not_exported_to_later_steps(workflow: dict) -> None:
    """`export-env: false` не оставляет токен в окружении следующих шагов."""
    auth = next(
        step
        for step in steps(workflow["jobs"]["sonar"])
        if "sonarqube-auth-action" in str(step.get("uses"))
    )

    assert auth["with"]["export-env"] is False


def test_scanning_waits_for_the_quality_gate(workflow: dict) -> None:
    """Без ожидания гейта успешная отправка отчёта выдавалась бы за пройденный гейт.

    Ожидание обязано быть ограничено по времени: иначе прогон мог бы висеть.
    """
    scan = next(
        step
        for step in steps(workflow["jobs"]["sonar"])
        if "sonarqube-scan-action" in str(step.get("uses"))
    )
    args = scan["with"]["args"]

    assert "-Dsonar.qualitygate.wait=true" in args
    timeout = re.search(r"-Dsonar\.qualitygate\.timeout=(\d+)", args)
    # Без ограничения времени прогон мог бы висеть на недоступном сервере.
    assert timeout, "Не задан таймаут ожидания Quality Gate."
    assert int(timeout.group(1)) <= 600


def test_activation_switch_and_trust_boundary_are_declared(workflow: dict) -> None:
    """Запуск требует явного включения и доверенного источника.

    Пока Automatic Analysis включён на проекте, сканер валит сборку; поэтому
    запуск закрыт переключателем. PR из форка не получает `id-token: write`, и
    признаком доверия служит репозиторий-источник, а не имя автора.
    """
    condition = workflow["jobs"]["sonar"]["if"]

    assert "vars.SONAR_ANALYSIS_ENABLED == 'true'" in condition
    assert "github.event.pull_request.head.repo.full_name == github.repository" in condition
    # Явного обхода через недоверенные события нет.
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request_target" not in text
    assert "workflow_run" not in text


def test_coverage_reports_are_transferred_within_the_same_run(workflow: dict) -> None:
    """Артефакт покрытия принадлежит этому запуску и этой ревизии."""
    coverage = steps(workflow["jobs"]["coverage"])
    upload = next(step for step in coverage if "upload-artifact" in str(step.get("uses")))
    download = next(
        step
        for step in steps(workflow["jobs"]["sonar"])
        if "download-artifact" in str(step.get("uses"))
    )

    # Имя привязано к запуску, а не к номеру попытки: повторный запуск только
    # упавшего задания не перезапускает проверки, и артефакта с новым номером
    # попытки просто не было бы.
    assert upload["with"]["name"] == "coverage-reports-${{ github.run_id }}"
    assert upload["with"]["path"] == "coverage-reports/"
    # Отсутствие файлов роняет шаг, а не создаёт пустой артефакт.
    assert upload["with"]["if-no-files-found"] == "error"
    assert download["with"]["name"] == "coverage-reports-${{ github.run_id }}"
    # Явный run-id не задаётся: скачивание ограничено текущим запуском.
    assert "run-id" not in download["with"]


def test_coverage_reports_are_verified_in_the_required_job(workflow: dict) -> None:
    """Наличие отчётов проверяется в задании покрытия, а не только на скане.

    pytest-cov не роняет прогон при отсутствии данных: он печатает предупреждение,
    удаляет недописанный файл и завершается успешно. Если проверять это лишь в
    задании сканирования, при выключенном переключателе или для форка гарантия
    покрытия не проверяется вообще.
    """
    coverage = steps(workflow["jobs"]["coverage"])
    verify = next(
        step for step in coverage if "Проверка отчётов о покрытии" in str(step.get("name"))
    )

    assert "test -s coverage-reports/python-coverage.xml" in verify["run"]
    assert "test -s coverage-reports/frontend/lcov.info" in verify["run"]

    # Проверка стоит после создания обоих отчётов.
    names = [str(step.get("name", "")) for step in coverage]
    verified = names.index(str(verify["name"]))
    python_report = names.index("Тесты с покрытием (pytest)")
    frontend_report = names.index("Отчёт о покрытии интерфейса (c8)")
    assert python_report < verified
    assert frontend_report < verified


def test_coverage_run_produces_both_reports(workflow: dict) -> None:
    """Покрытие снимается существующим прогоном, а не отдельным набором тестов.

    Проверяется фактическая команда: покрытие Python по производственному пакету
    с ветвями, и LCOV по существующему Node-сценарию через c8.
    """
    coverage = steps(workflow["jobs"]["coverage"])
    tests = next(step for step in coverage if "покрытием" in str(step.get("name")))
    command = tests["run"]

    assert "--cov=anki_toolkit" in command, "Покрытие должно считаться по пакету, а не по тестам."
    assert "--cov-branch" in command
    assert "--cov-report=xml" in command
    assert tests["env"]["NODE_V8_COVERAGE"].startswith("${{ runner.temp }}")

    # LCOV создаётся отдельным шагом: иначе c8 записал бы в тот же каталог
    # собственное покрытие, и отчёт смешал бы данные двух процессов.
    frontend = next(step for step in coverage if "c8" in str(step.get("run", "")))
    assert "--reporter=lcovonly" in frontend["run"]
    assert "--all" in frontend["run"], "Без --all непокрытые файлы исчезают из отчёта."
    assert "--src=frontend/src" in frontend["run"], (
        "LCOV должен содержать проект-относительные пути."
    )
    assert "env" not in frontend, "c8 не должен работать с включённым NODE_V8_COVERAGE."
    assert '--temp-directory="${{ runner.temp }}/v8-coverage"' in frontend["run"]

    # Установка зависимостей не исполняет setup-скрипты пакетов: окружение уже
    # закреплено в uv.lock, а исполнение чужого кода при установке — лишний риск.
    sync = next(step for step in coverage if "uv sync" in str(step.get("run", "")))
    assert "--locked" in sync["run"]
    assert "--no-build" in sync["run"], "uv sync должен идти с --no-build."


def test_coverage_job_does_not_depend_on_optional_platforms(workflow: dict) -> None:
    """Сканирование не зависит от macOS и других необязательных платформ.

    Ruleset `Protect main` требует только ubuntu и windows. Ожидание macOS
    однажды задержало анализ на сорок минут, поэтому покрытие вынесено в отдельное
    Linux-задание, а сканирование зависит именно от него.
    """
    coverage = workflow["jobs"]["coverage"]

    assert coverage["runs-on"] == "${{ matrix.os }}"
    assert coverage["strategy"]["matrix"]["os"] == ["ubuntu-latest"]
    assert workflow["jobs"]["sonar"]["needs"] == "coverage"

    # Матрица проверок сохраняет все три ОС: это её собственный контракт.
    assert workflow["jobs"]["checks"]["strategy"]["matrix"]["os"] == [
        "ubuntu-latest",
        "windows-latest",
        "macos-latest",
    ]


def test_reports_are_validated_before_scanning(workflow: dict) -> None:
    """Валидатор отчётов выполняется до получения токена и до сканирования."""
    names = [str(step.get("name", "")) for step in steps(workflow["jobs"]["sonar"])]
    validator = next(index for index, name in enumerate(names) if "пригодности отчётов" in name)
    token = next(index for index, name in enumerate(names) if "токена" in name)
    scan = next(index for index, name in enumerate(names) if "Сканирование" in name)

    assert validator < token < scan
