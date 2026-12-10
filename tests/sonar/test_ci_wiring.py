"""Топология CI для сканирования: сохранность проверок и границы доверия.

Задание сканирования легко сделать «зелёным» и бесполезным: расширив права
матрицы, потеряв обязательный контекст или позволив сканеру исполняться с токеном
в одном задании с тестами. Проверки ниже описывают именно эти свойства — разбором
рабочего процесса, а не запуском GitHub Actions.

Разбор YAML не заменяет реальный прогон: он подтверждает только заявленную
структуру. Фактическое поведение — публикация check-run, результат Quality Gate,
повторная попытка — устанавливается по реальному запуску.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"

# Обязательные контексты ruleset `Protect main`. Значения принадлежат внешней
# настройке, поэтому проверяется их сохранность, а не происхождение.
REQUIRED_CONTEXTS = ["Проверки (ubuntu-latest)", "Проверки (windows-latest)"]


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


def commands(job: dict) -> list[str]:
    """Команды задания по отдельности: запрет проверяется на уровне команды.

    Поиск подстроки по склеенному тексту давал бы ложные совпадения в путях и
    комментариях, а разбиение на команды показывает, что именно исполняется.
    """
    result: list[str] = []
    for step in steps(job):
        for line in str(step.get("run", "")).splitlines():
            stripped = line.strip()
            if stripped and not stripped.startswith("#"):
                result.append(stripped)
    return result


def job_names(workflow: dict) -> dict[str, str]:
    """Задание → фактическое имя контекста с подставленной матрицей.

    Новый контекст появляется на GitHub только при фиксированном имени задания;
    для матрицы имя содержит `matrix`, поэтому фактические контексты выводятся из
    значений матрицы.
    """
    names: dict[str, str] = {}
    for key, job in workflow["jobs"].items():
        name = str(job.get("name", key))
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        values = matrix.get("os")
        if isinstance(values, list) and len(values) > 0:
            for value in values:
                names[f"{key}:{value}"] = name.replace("${{ matrix.os }}", str(value))
        else:
            names[key] = name
    return names


def test_required_contexts_are_still_produced(workflow: dict) -> None:
    """Обязательные контексты ruleset продолжают создаваться этим workflow.

    Переименование задания или удаление ОС из матрицы сняло бы обязательную
    проверку, не изменив ни строчки в ruleset.
    """
    produced = set(job_names(workflow).values())

    for context in REQUIRED_CONTEXTS:
        assert context in produced, f"Обязательный контекст больше не создаётся: {context}"

    checks = workflow["jobs"]["checks"]
    assert checks["strategy"]["matrix"]["os"] == [
        "ubuntu-latest",
        "windows-latest",
        "macos-latest",
    ]
    # Неудачная ОС не должна отменять остальные: иначе шумная ошибка скрывает причину.
    assert checks["strategy"]["fail-fast"] is False


def test_top_level_permissions_stay_read_only(workflow: dict) -> None:
    """Права по умолчанию остаются только на чтение содержимого."""
    assert workflow["permissions"] == {"contents": "read"}


def test_only_one_job_requests_an_oidc_token(workflow: dict) -> None:
    """`id-token: write` выдан ровно одному заданию.

    Это главная граница доверия: тесты и сборка исполняют код из рабочей копии, и
    ни одно из них не должно иметь права получить токен.
    """
    holders = [
        name
        for name, job in workflow["jobs"].items()
        if (job.get("permissions") or {}).get("id-token") == "write"
    ]

    assert len(holders) == 1, f"Право на OIDC выдано нескольким заданиям: {holders}"
    scanning = workflow["jobs"][holders[0]]
    assert scanning["permissions"] == {"contents": "read", "id-token": "write"}


def test_scanning_job_does_not_run_tests_or_build(workflow: dict) -> None:
    """Сканирование не дублирует тестовый прогон и не устанавливает зависимости.

    Отделение получения токена от исполнения кода рабочей копии — прямое требование
    границы доверия. Проверяются исполняемые команды шагов, а не подстроки в
    тексте: комментарий или путь не являются исполнением.
    """
    job = next(
        job
        for job in workflow["jobs"].values()
        if any("sonarqube-scan-action" in str(step.get("uses", "")) for step in steps(job))
    )
    forbidden = ("pytest", "uv sync", "uv run", "uv build", "pnpm", "npm", "pip install")
    for command in commands(job):
        for tool in forbidden:
            assert tool not in command, f"Задание сканирования исполняет {tool!r}: {command}"


def test_scanning_job_runs_after_coverage_on_one_platform(workflow: dict) -> None:
    """Сканирование зависит от задания покрытия и не ждёт необязательных платформ.

    Зависимость именно от покрытия, а не от матрицы проверок: macOS не входит в
    обязательные контексты, и ожидание необязательной платформы задерживало анализ.
    """
    job = next(
        job
        for job in workflow["jobs"].values()
        if any("sonarqube-scan-action" in str(step.get("uses", "")) for step in steps(job))
    )
    producers = [
        name
        for name, candidate in workflow["jobs"].items()
        if any("upload-artifact" in str(step.get("uses", "")) for step in steps(candidate))
    ]

    assert len(producers) == 1, f"Отчёты публикует не одно задание: {producers}"
    assert job["needs"] == producers[0]
    assert job["runs-on"] == "ubuntu-latest"
    # Производитель отчётов выполняется ровно на одной платформе. Форма записи
    # значения не важна: матрица из одного элемента и фиксированное значение
    # означают одно и то же.
    producer = workflow["jobs"][producers[0]]
    matrix = (producer.get("strategy") or {}).get("matrix") or {}
    platforms = matrix.get("os") or [producer["runs-on"]]
    assert platforms == ["ubuntu-latest"], platforms


def test_checkout_is_credential_free(workflow: dict) -> None:
    """Сохранённые учётные данные не нужны ни одному заданию."""
    for name, job in workflow["jobs"].items():
        for step in steps(job):
            if "checkout" not in str(step.get("uses", "")):
                continue
            assert step["with"]["persist-credentials"] is False, name


def test_actions_are_pinned_to_full_shas(workflow: dict) -> None:
    """Сторонние действия закреплены полным SHA, а не подвижным тегом.

    Подвижный тег — исполняемый код, который может быть перенаправлен без участия
    проекта. Конкретные версии здесь не фиксируются: их законное обновление, в том
    числе ботом, не должно ломать проверку.
    """
    official = {"actions/checkout", "actions/setup-node", "actions/upload-artifact"}

    for job in workflow["jobs"].values():
        for step in steps(job):
            uses = step.get("uses")
            if not uses:
                continue
            reference = str(uses).partition(" # ")[0]
            name, _, sha = reference.partition("@")
            assert re.fullmatch(r"[0-9a-f]{40}", sha), f"Не полный SHA: {uses}"
            if name not in official:
                continue
            # Официальные действия тоже закрепляются: тег допускается только в
            # комментарии для чтения.
            assert sha, f"Официальное действие без закрепления: {uses}"


def test_no_long_lived_sonar_secret_is_used(workflow: dict) -> None:
    """Постоянный токен и PAT не используются.

    Допустима единственная форма — временный токен из OIDC-шага, переданный шагу
    сканирования через переменную окружения.
    """
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "secrets.SONAR_TOKEN" not in text
    assignments = [
        line.strip()
        for line in text.splitlines()
        if "SONAR_TOKEN" in line and not line.strip().startswith("#")
    ]
    assert len(assignments) == 1, assignments
    assert "steps." in assignments[0], assignments
    assert "outputs." in assignments[0], assignments
    assert "outputs.sonar-token" not in text.replace(assignments[0], ""), (
        "Временный токен не должен передаваться через выходы задания."
    )


def test_token_is_not_exported_to_later_steps(workflow: dict) -> None:
    """Токен не остаётся в окружении шагов после сканирования."""
    auth = next(
        step
        for job in workflow["jobs"].values()
        for step in steps(job)
        if "sonarqube-auth-action" in str(step.get("uses", ""))
    )

    assert auth["with"]["export-env"] is False


def test_scanning_waits_for_the_quality_gate(workflow: dict) -> None:
    """Без ожидания гейта успешная отправка отчёта выдавалась бы за пройденный гейт.

    Ожидание обязано быть ограничено по времени: иначе прогон мог бы висеть, а
    нулевой таймаут не давал бы гейту времени на расчёт.
    """
    scan = next(
        step
        for job in workflow["jobs"].values()
        for step in steps(job)
        if "sonarqube-scan-action" in str(step.get("uses", ""))
    )
    args = str(scan["with"]["args"])

    assert "-Dsonar.qualitygate.wait=true" in args
    timeout = re.search(r"-Dsonar\.qualitygate\.timeout=(\d+)", args)
    assert timeout, "Не задан таймаут ожидания Quality Gate."
    assert int(timeout.group(1)) > 0, "Нулевой таймаут не даёт гейту времени на расчёт."


def test_publication_runs_are_attributed_to_the_trusted_repository(workflow: dict) -> None:
    """Запуск сканирования не открывается событиям, обходящим проверку источника.

    `pull_request_target` исполняет код базовой ветки с правами репозитория, а
    `workflow_run` отрывает данные от проверяемой ревизии. Оба обхода запрещены
    независимо от того, как именно записано условие допуска.
    """
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "pull_request_target" not in text
    assert "workflow_run" not in text

    job = next(
        job
        for job in workflow["jobs"].values()
        if any("sonarqube-scan-action" in str(step.get("uses", "")) for step in steps(job))
    )
    assert job.get("if"), "У задания сканирования нет условия допуска: оно исполнится всегда."


def test_scanning_is_opt_in(workflow: dict) -> None:
    """Запуск закрыт явным переключателем владельца.

    Пока Automatic Analysis включён на проекте, запуск сканера валит сборку;
    отсутствие задания — состояние «анализ не выполнен», а не пройденный гейт.
    """
    job = next(
        job
        for job in workflow["jobs"].values()
        if any("sonarqube-scan-action" in str(step.get("uses", "")) for step in steps(job))
    )

    assert "vars." in str(job["if"]), "Запуск не закрыт переключателем репозитория."


def test_coverage_reports_are_transferred_within_the_same_run(workflow: dict) -> None:
    """Артефакт покрытия принадлежит этому запуску и этой ревизии."""
    coverage = next(
        job
        for job in workflow["jobs"].values()
        if any("upload-artifact" in str(step.get("uses", "")) for step in steps(job))
    )
    upload = next(step for step in steps(coverage) if "upload-artifact" in str(step.get("uses")))
    download = next(
        step
        for job in workflow["jobs"].values()
        for step in steps(job)
        if "download-artifact" in str(step.get("uses", ""))
    )

    # Имя привязано к запуску, поэтому данные другого запуска или ревизии в него
    # попасть не могут. Явный run-id при скачивании не задаётся.
    assert "run_id" in str(upload["with"]["name"]), "Имя артефакта не привязано к запуску."
    assert upload["with"]["path"].strip("/") == "coverage-reports"
    # Отсутствие файлов роняет шаг, а не создаёт пустой артефакт.
    assert upload["with"]["if-no-files-found"] == "error"
    # Полный повтор запускает производителя заново под тем же именем: без
    # перезаписи загрузка упала бы с конфликтом имени, а сканирование могло бы
    # получить отчёт предыдущей попытки.
    assert upload["with"]["overwrite"] is True, (
        "Повторный запуск производителя не сможет заменить артефакт того же запуска."
    )
    assert download["with"]["name"] == upload["with"]["name"]
    assert "run-id" not in download["with"]
    # Артефакт живёт ограниченное время: устаревшие отчёты не должны переиспользоваться.
    assert 0 < int(upload["with"]["retention-days"]) <= 90


def test_reports_are_validated_before_publication_and_before_scanning(workflow: dict) -> None:
    """Полная проверка отчётов выполняется при производстве, а не только на скане.

    `pytest-cov` без данных завершается успешно и удаляет отчёт, поэтому проверка
    только на сканировании ничего не гарантирует: задание может быть выключено
    переключателем или пропущено для форка.
    """
    producer = next(
        job
        for job in workflow["jobs"].values()
        if any("upload-artifact" in str(step.get("uses", "")) for step in steps(job))
    )
    consumer = next(
        job
        for job in workflow["jobs"].values()
        if any("download-artifact" in str(step.get("uses", "")) for step in steps(job))
    )

    # Проверка отчётов — исполнение валидатора, а не наличие файла: шаг с `-s`
    # подтверждает только непустоту и не разбирает измерения.
    def validator_index(job: dict) -> int:
        return next(
            index
            for index, step in enumerate(steps(job))
            if "reports.py" in str(step.get("run", ""))
        )

    upload = next(
        index
        for index, step in enumerate(steps(producer))
        if "upload-artifact" in str(step.get("uses", ""))
    )
    assert validator_index(producer) < upload, "Проверка стоит после публикации отчётов."

    scan = next(
        index
        for index, step in enumerate(steps(consumer))
        if "sonarqube-scan-action" in str(step.get("uses", ""))
    )
    assert validator_index(consumer) < scan, "Проверка стоит после сканирования."


def test_coverage_run_produces_both_reports_with_the_measured_surface(workflow: dict) -> None:
    """Покрытие снимается существующим прогоном, а не отдельным набором тестов.

    Проверяется фактическая команда: покрытие Python по производственному пакету с
    ветвями и LCOV по существующему Node-сценарию через c8, который публикует
    проект-относительные пути и полный состав источников.
    """
    coverage = next(
        job
        for job in workflow["jobs"].values()
        if any("upload-artifact" in str(step.get("uses", "")) for step in steps(job))
    )
    text = runs(coverage)

    assert "--cov=anki_toolkit" in text, "Покрытие должно считаться по пакету, а не по тестам."
    assert "--cov-branch" in text
    assert "--cov-report=xml" in text
    assert "--reporter=lcovonly" in text
    assert "--all" in text, "Без --all непокрытые файлы исчезают из отчёта."
    assert "--src=frontend/src" in text, "LCOV должен содержать проект-относительные пути."

    # Каталог V8-данных лежит вне репозитория: накопленные данные не должны
    # смешиваться с новым измерением и попадать в рабочую копию.
    for step in steps(coverage):
        directory = (step.get("env") or {}).get("NODE_V8_COVERAGE")
        if directory:
            assert "runner.temp" in str(directory) or "matrix" in str(directory), directory
    # c8 не должен исполняться с включённой переменной: он сам написан на Node и
    # записал бы в тот же каталог собственное покрытие.
    c8_step = next(step for step in steps(coverage) if "c8" in str(step.get("run", "")))
    assert "NODE_V8_COVERAGE" not in (c8_step.get("env") or {}), (
        "c8 не должен работать с включённым NODE_V8_COVERAGE."
    )


def test_installation_does_not_execute_package_code(workflow: dict) -> None:
    """Установка зависимостей не запускает setup-скрипты пакетов.

    Это ограничение риска, а не запрет на сборку проекта: окружение уже
    закреплено в `uv.lock`, поэтому исполнять чужой код при установке не нужно.
    """
    text = runs(
        workflow["jobs"][
            next(
                name
                for name, job in workflow["jobs"].items()
                if any("upload-artifact" in str(step.get("uses", "")) for step in steps(job))
            )
        ]
    )

    sync = [line for line in text.splitlines() if "uv sync" in line]
    assert sync, "В задании покрытия нет синхронизации окружения."
    for line in sync:
        assert "--locked" in line, line
    assert "--no-build" in text, "Установка должна идти с --no-build."
