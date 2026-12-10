"""Документация и бейджи соответствуют фактическому проекту.

Документация здесь — утверждения о поведении, а не украшение. Промпт запрещает
обещать полное покрытие Svelte и выдавать неподтверждённые показатели за
фактические, поэтому проверяется именно это: ссылки указывают на реальные файлы,
бейджи — на подтверждённый проект, а заявленные ограничения присутствуют.

Тест не проверяет качество текста: понятность и точность формулировок оценивает
владелец, а не программа.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
README_RU = ROOT / "docs" / "i18n" / "README.ru.md"
CONTRIBUTING = ROOT / "CONTRIBUTING.md"
CONTRIBUTING_RU = ROOT / "docs" / "i18n" / "CONTRIBUTING.ru.md"
VERIFICATION = ROOT / ".codex" / "context" / "07-VERIFICATION.md"

# Подтверждённый публичный проект SonarQube Cloud.
PROJECT_KEY = "FlandreXXX_anki-toolkit"


@pytest.mark.parametrize("document", [README, README_RU])
def test_badges_point_to_the_confirmed_project(document: Path) -> None:
    """Бейджи используют публичный проект и публичные URL, без credentials.

    Значения метрик здесь не задаются: их отдаёт Sonar, и подставленное число
    показывало бы неподтверждённый показатель.
    """
    text = document.read_text(encoding="utf-8")

    for metric in ("alert_status", "coverage"):
        assert (
            f"sonarcloud.io/api/project_badges/measure?project={PROJECT_KEY}&metric={metric}"
            in text
        ), f"Нет бейджа {metric} в {document.name}"

    # В публичной документации не должно быть токенов и параметров авторизации.
    assert "sonarcloud.io/sonar.token" not in text
    assert "SONAR_TOKEN" not in text
    assert "token=" not in text
    # Ссылка ведёт на страницу проекта, а не на несуществующий дашборд.
    assert f"sonarcloud.io/summary/new_code?id={PROJECT_KEY}" in text


@pytest.mark.parametrize("document", [README, README_RU])
def test_badges_stay_in_the_existing_row(document: Path) -> None:
    """Бейджи добавлены в существующий ряд, а не новым блоком.

    Проверяется соседство с CI-бейджем: отдельный ряд ломал бы оформление README.
    """
    lines = document.read_text(encoding="utf-8").splitlines()
    ci = next(index for index, line in enumerate(lines) if line.startswith("[![CI]"))
    neighbours = "\n".join(lines[ci : ci + 4])

    assert "project_badges" in neighbours


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_contributing_documents_the_coverage_commands(document: Path) -> None:
    """Команды покрытия и его проверка описаны с фактическими путями."""
    text = document.read_text(encoding="utf-8")

    assert "--cov=anki_toolkit" in text
    assert "--cov-branch" in text
    assert "--cov-report=xml" in text
    assert "coverage-reports/python-coverage.xml" in text
    assert "--all" in text
    assert "c8" in text
    assert "coverage-reports/frontend/lcov.info" in text
    assert "tests/sonar/reports.py" in text


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_contributing_states_the_real_svelte_limitation(document: Path) -> None:
    """Ограничение Svelte названо прямо, а не обойдено формулировкой.

    Промпт запрещает обещать полное покрытие интерфейса: `.svelte` не анализируется
    и не измеряется. Документ обязан это сказать, иначе он обещает недостижимое.
    """
    text = document.read_text(encoding="utf-8").lower()

    assert ".svelte" in text
    assert "не измеряется" in text or "not measured" in text
    assert "не анализируется" in text or "not analyzed" in text or "does not parse" in text
    # 80 % относятся к новому коду, а не ко всему проекту.
    assert "новом коде" in text or "new code" in text


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_contributing_documents_oidc_and_the_activation_switch(document: Path) -> None:
    """Источник ключей, OIDC, переключатель и откат описаны.

    Без этого включение анализа остаётся невоспроизводимым действием владельца.
    """
    text = document.read_text(encoding="utf-8")

    assert "sonar-project.properties" in text
    assert "OIDC" in text or "id-token" in text
    assert "SONAR_ANALYSIS_ENABLED" in text
    assert "Automatic Analysis" in text
    assert "sonar.python.version" in text or "sonar.python.version" in text


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_contributing_documents_the_fork_path(document: Path) -> None:
    """Сценарий внешнего PR описан как ограничение с безопасным путём.

    Assertion that a fork simply "passes" would be false: the PR receives no OIDC
    token, so no analysis happens.
    """
    text = document.read_text(encoding="utf-8")

    assert "форк" in text or "fork" in text
    assert "id-token" in text or "OIDC" in text


def test_russian_source_is_complete_and_english_matches_its_structure() -> None:
    """Русский первоисточник описывает те же разделы, что английский перевод.

    Языковой контракт требует согласованности затронутых английских материалов с
    русским оригиналом. Проверяется наличие одинаковых по смыслу разделов, а не
    дословное совпадение текста.
    """
    russian = CONTRIBUTING_RU.read_text(encoding="utf-8")
    english = CONTRIBUTING.read_text(encoding="utf-8")

    assert "## Покрытие тестами" in russian
    assert "## Анализ SonarQube Cloud" in russian
    assert "## Test coverage" in english
    assert "## SonarQube Cloud analysis" in english


def test_verification_context_owns_the_new_evidence() -> None:
    """Карта проверок указывает на новых владельцев гарантий.

    Контекст — навигация, поэтому в нём должны быть перечислены проверки покрытия
    и анализа, иначе следующий агент не найдёт их владельца.
    """
    text = VERIFICATION.read_text(encoding="utf-8")

    assert "tests/sonar/reports.py" in text
    assert "test_sonar_config.py" in text
    assert "test_coverage_reports.py" in text
    assert "test_ci_wiring.py" in text
    assert "sonar-project.properties" in text
    # Заявление о том, что задание сканирования уже обязательно, недопустимо.
    assert "не является обязательным" in text or "not a branch-protection requirement" in text


def test_documented_links_resolve() -> None:
    """Ссылки на файлы в затронутых документах указывают на существующие файлы."""
    for document in (CONTRIBUTING, CONTRIBUTING_RU, VERIFICATION):
        text = document.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)#][^)]*)\)", text):
            if target.startswith(("http://", "https://", "#")):
                continue
            resolved = (document.parent / target.split("#")[0]).resolve()
            assert resolved.exists(), f"Мёртвая ссылка в {document.name}: {target}"
