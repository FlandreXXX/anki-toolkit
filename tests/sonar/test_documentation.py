"""Документация и бейджи: проверяются факты, а не оформление текста.

Документация здесь — утверждения о поведении, поэтому проверяется то, что можно
проверить: ссылки указывают на существующие файлы и разделы, бейджи адресуют
подтверждённый проект теми параметрами, которые отдаёт Sonar, а заявленные
ограничения анализа следуют из фактической конфигурации.

Конкретные заголовки, порядок слов и совпадение формулировок двух переводов не
проверяются: язык документа меняется при редактуре, отставание перевода разрешено
языковым контрактом, а поиск фразы не доказывает смысла. Понятность и точность
оценивает владелец, а не программа.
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
PROPERTIES = ROOT / "sonar-project.properties"
REPORTS = ROOT / "tests" / "sonar" / "reports.py"

# Подтверждённый публичный проект SonarQube Cloud.
PROJECT_KEY = "FlandreXXX_anki-toolkit"


def config() -> dict[str, str]:
    """Прочитать каноническую конфигурацию анализа."""
    result: dict[str, str] = {}
    for line in PROPERTIES.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        result[key] = value.strip()
    return result


@pytest.mark.parametrize("document", [README, README_RU])
def test_badges_address_the_confirmed_project(document: Path) -> None:
    """Бейджи используют публичный проект и публичные URL, без credentials.

    Значения метрик бейдж отдаёт сам, поэтому подставленное число показывало бы
    неподтверждённый показатель.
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
    # Ключ проекта в бейдже совпадает с канонической конфигурацией.
    assert config()["sonar.projectKey"] == PROJECT_KEY


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_contributing_documents_the_coverage_commands(document: Path) -> None:
    """Команды покрытия описаны с фактическими путями и ключами.

    Команда должна быть исполнимой: ключи и путь отчёта берутся из конфигурации, а
    не из оформления текста.
    """
    text = document.read_text(encoding="utf-8")
    report = config()["sonar.python.coverage.reportPaths"]
    frontend_report = config()["sonar.javascript.lcov.reportPaths"]

    assert "--cov=anki_toolkit" in text
    assert "--cov-branch" in text
    assert "--cov-report=xml" in text
    assert report in text
    assert "--all" in text
    assert frontend_report in text
    # Валидатор назван тем путём, который существует.
    assert REPORTS.relative_to(ROOT).as_posix() in text


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_documented_limitations_follow_the_configuration(document: Path) -> None:
    """Заявленные ограничения совпадают с тем, что исключено и не измеряется.

    `.svelte` не анализируется и не входит в измерения; вывод сборки исключён из
    анализа. Эти утверждения проверяются против конфигурации, а не против
    формулировки.
    """
    text = document.read_text(encoding="utf-8")
    limitations = config()["sonar.exclusions"]

    assert ".svelte" in text
    # Исключённый вывод сборки назван в документации тем же путём.
    excluded = limitations.split(",")[0].strip().removesuffix("/**")
    assert excluded in text, f"Не назван исключённый каталог: {excluded}"


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_contributing_documents_authentication_and_rollback(document: Path) -> None:
    """Источник доступа и порядок действий описаны проверяемыми значениями.

    Без этого включение анализа остаётся невоспроизводимым действием владельца.
    """
    text = document.read_text(encoding="utf-8")

    assert "sonar-project.properties" in text
    # Переключатель и его значение берутся из workflow, а не из текста документа.
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    switch = re.search(r"vars\.(\w+)", workflow)
    assert switch, "В workflow нет переключателя активации."
    assert switch.group(1) in text, f"Переключатель не описан: {switch.group(1)}"
    # Постоянного секрета нет: документация не должна предлагать его как источник.
    assert "id-token" in text or "OIDC" in text


@pytest.mark.parametrize("document", [CONTRIBUTING, CONTRIBUTING_RU])
def test_documented_report_paths_exist_in_configuration(document: Path) -> None:
    """Каждый путь отчёта, названный в документе, объявлен в конфигурации.

    Путь, придуманный в тексте, отправил бы читателя к файлу, которого инструменты
    не создают.
    """
    text = document.read_text(encoding="utf-8")
    declared = {
        config()["sonar.python.coverage.reportPaths"],
        config()["sonar.javascript.lcov.reportPaths"],
    }

    for match in re.findall(r"coverage-reports/[A-Za-z0-9_./-]+", text):
        # Документ может называть как сам файл отчёта, так и каталог, куда его
        # пишет инструмент; выдуманный путь не совпадёт ни с объявленным файлом,
        # ни с его каталогом. Хвостовой слэш снимается: каталог, названный с ним,
        # дал бы двойной слэш в префиксе и ложный отказ на верной ссылке.
        base = match.rstrip("/")
        assert any(item == base or item.startswith(f"{base}/") for item in declared), (
            f"Путь отчёта не объявлен в конфигурации: {match}"
        )


def test_verification_context_names_the_owners_of_the_new_guarantees() -> None:
    """Карта проверок указывает на владельцев гарантий покрытия и анализа.

    Контекст — навигация, поэтому в нём должны быть перечислены проверки, иначе
    следующий агент не найдёт владельца гарантии; конкретные формулировки и
    исторические обстоятельства здесь не закрепляются.
    """
    text = VERIFICATION.read_text(encoding="utf-8")

    for owner in (
        "tests/sonar/reports.py",
        "test_sonar_config.py",
        "test_coverage_reports.py",
        "test_ci_wiring.py",
        "sonar-project.properties",
    ):
        assert owner in text, f"Владелец гарантии не назван: {owner}"


def test_documented_links_resolve() -> None:
    """Ссылки на файлы и разделы в затронутых документах ведут к реальной цели.

    Проверяется существование файла и наличие указанного якоря, а не формулировка
    текста вокруг ссылки.
    """
    for document in (README, README_RU, CONTRIBUTING, CONTRIBUTING_RU, VERIFICATION):
        text = document.read_text(encoding="utf-8")
        for target in re.findall(r"\]\(([^)]+)\)", text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            path, _, anchor = target.partition("#")
            resolved = (document.parent / path).resolve() if path else document
            assert resolved.exists(), f"Мёртвая ссылка в {document.name}: {target}"
            if not anchor or not resolved.is_file() or resolved.suffix != ".md":
                continue
            headings = _anchors(resolved)
            assert anchor in headings, f"Якорь не найден в {resolved.name}: {target}"


def _anchors(path: Path) -> set[str]:
    """Якоря Markdown-файла: явные `<a name>` и заголовки в дефисной форме."""
    text = path.read_text(encoding="utf-8")
    result = set(re.findall(r'<a name="([^"]+)"', text))
    for heading in re.findall(r"(?m)^#{1,6}\s+(.+?)\s*$", text):
        slug = heading.strip().lower()
        slug = re.sub(r"[^\w\s-]", "", slug)
        result.add(re.sub(r"\s+", "-", slug))
    return result
