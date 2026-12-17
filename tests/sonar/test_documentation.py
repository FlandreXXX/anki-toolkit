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

from tests.sonar.properties import ROOT, parse_properties

README = ROOT / "README.md"
README_RU = ROOT / "docs" / "i18n" / "README.ru.md"
README_ZH = ROOT / "docs" / "i18n" / "README.zh-CN.md"
README_ASSETS = ROOT / "docs" / "assets" / "readme" / "README.md"
CONTRIBUTING = ROOT / "CONTRIBUTING.md"
CONTRIBUTING_RU = ROOT / "docs" / "i18n" / "CONTRIBUTING.ru.md"
SECURITY = ROOT / "SECURITY.md"
SECURITY_RU = ROOT / "docs" / "i18n" / "SECURITY.ru.md"
SECURITY_ZH = ROOT / "docs" / "i18n" / "SECURITY.zh-CN.md"
DONATE = ROOT / "DONATE.md"
DONATE_RU = ROOT / "docs" / "i18n" / "DONATE.ru.md"
DONATE_ZH = ROOT / "docs" / "i18n" / "DONATE.zh-CN.md"
VERIFICATION = ROOT / ".codex" / "context" / "07-VERIFICATION.md"
REPORTS = ROOT / "tests" / "sonar" / "reports.py"
DONATION_DOCUMENTS = (DONATE, DONATE_RU, DONATE_ZH)
DONATION_ROW = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*`([^`]+)`\s*\|\s*$", re.MULTILINE)

# Подтверждённый публичный проект SonarQube Cloud.
PROJECT_KEY = "FlandreXXX_anki-toolkit"


@pytest.mark.parametrize("document", [README, README_RU])
def test_badges_have_a_consistent_public_target(document: Path) -> None:
    text = document.read_text(encoding="utf-8")
    badges = re.findall(
        r"sonarcloud\.io/api/project_badges/measure\?project=([\w.-]+)&metric=(\w+)", text
    )
    targets = {project for project, _ in badges}
    assert len(targets) == 1
    assert {"alert_status", "coverage"} <= {metric for _, metric in badges}
    project = targets.pop()

    assert "sonarcloud.io/sonar.token" not in text
    assert "SONAR_TOKEN" not in text
    assert "token=" not in text
    assert f"sonarcloud.io/summary/new_code?id={project}" in text
    if document == README_RU:
        assert project == parse_properties()["sonar.projectKey"] == PROJECT_KEY


def test_contributing_documents_the_coverage_commands() -> None:
    """Команды покрытия описаны с фактическими путями и ключами.

    Команда должна быть исполнимой: ключи и путь отчёта берутся из конфигурации, а
    не из оформления текста.
    """
    text = CONTRIBUTING_RU.read_text(encoding="utf-8")
    report = parse_properties()["sonar.python.coverage.reportPaths"]
    frontend_report = parse_properties()["sonar.javascript.lcov.reportPaths"]

    assert "--cov=anki_toolkit" in text
    assert "--cov-branch" in text
    assert "--cov-report=xml" in text
    assert report in text
    assert "--all" in text
    assert frontend_report in text
    # Валидатор назван тем путём, который существует.
    assert REPORTS.relative_to(ROOT).as_posix() in text


def test_documented_limitations_follow_the_configuration() -> None:
    """Заявленные ограничения совпадают с тем, что исключено и не измеряется.

    `.svelte` не анализируется и не входит в измерения; вывод сборки исключён из
    анализа. Эти утверждения проверяются против конфигурации, а не против
    формулировки.
    """
    text = CONTRIBUTING_RU.read_text(encoding="utf-8")
    exclusions = parse_properties()["sonar.exclusions"]

    assert ".svelte" in text
    # Исключённый вывод сборки назван в документации тем же путём.
    for pattern in exclusions.split(","):
        excluded = pattern.strip().removesuffix("/**")
        assert excluded in text, f"Не назван исключённый каталог: {excluded}"


def test_contributing_documents_authentication_and_rollback() -> None:
    """Источник доступа и порядок действий описаны проверяемыми значениями.

    Без этого включение анализа остаётся невоспроизводимым действием владельца.
    """
    text = CONTRIBUTING_RU.read_text(encoding="utf-8")

    assert "sonar-project.properties" in text
    # Переключатель и его значение берутся из workflow, а не из текста документа.
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    switch = re.search(r"vars\.(\w+)", workflow)
    assert switch, "В workflow нет переключателя активации."
    assert switch.group(1) in text, f"Переключатель не описан: {switch.group(1)}"
    # Постоянного секрета нет: документация не должна предлагать его как источник.
    assert "id-token" in text or "OIDC" in text


def test_documented_report_paths_exist_in_configuration() -> None:
    """Каждый путь отчёта, названный в документе, объявлен в конфигурации.

    Путь, придуманный в тексте, отправил бы читателя к файлу, которого инструменты
    не создают.
    """
    text = CONTRIBUTING_RU.read_text(encoding="utf-8")
    declared = {
        parse_properties()["sonar.python.coverage.reportPaths"],
        parse_properties()["sonar.javascript.lcov.reportPaths"],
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


def test_contributing_translation_does_not_recommend_a_permanent_token() -> None:
    text = CONTRIBUTING.read_text(encoding="utf-8")
    assert not re.search(r"secrets\.\w*SONAR|token=", text, re.IGNORECASE)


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

    Проверяются Markdown-ссылки и HTML-атрибуты src, srcset и href (обе темы
    изображений README); наличие файла и указанного якоря, а не формулировка
    текста вокруг ссылки.
    """
    for document in (
        README,
        README_RU,
        README_ZH,
        README_ASSETS,
        CONTRIBUTING,
        CONTRIBUTING_RU,
        SECURITY,
        SECURITY_RU,
        SECURITY_ZH,
        DONATE,
        DONATE_RU,
        DONATE_ZH,
        VERIFICATION,
    ):
        text = document.read_text(encoding="utf-8")
        for target in _relative_targets(text):
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            path, _, anchor = target.partition("#")
            resolved = (document.parent / path).resolve() if path else document
            assert resolved.exists(), f"Мёртвая ссылка в {document.name}: {target}"
            if not anchor or not resolved.is_file() or resolved.suffix != ".md":
                continue
            headings = _anchors(resolved)
            assert anchor in headings, f"Якорь не найден в {resolved.name}: {target}"


def _relative_targets(text: str) -> list[str]:
    """Цели Markdown-ссылок и HTML-атрибутов src, srcset, href."""
    targets = re.findall(r"\]\(([^)]+)\)", text)
    for value in re.findall(r'\b(?:src|srcset|href)="([^"]+)"', text):
        for candidate in value.split(","):
            parts = candidate.strip().split()
            if parts:
                targets.append(parts[0])
    return targets


def test_donation_addresses_match_across_translations() -> None:
    """Опубликованные сети и адреса совпадают во всех переводах страницы пожертвований.

    Сверяются тройки «криптовалюта — сеть — адрес»: названия нормализуются, а
    адрес сравнивается посимвольно, поскольку регистр значим для Base58. Перечень
    самих реквизитов проверка не фиксирует.
    """
    tables = {
        document: [
            (
                re.sub(r"\s+", " ", currency).strip().casefold(),
                re.sub(r"\s+", " ", network).strip().casefold(),
                address,
            )
            for currency, network, address in DONATION_ROW.findall(
                document.read_text(encoding="utf-8")
            )
        ]
        for document in DONATION_DOCUMENTS
    }
    reference = tables[DONATE]
    assert reference, "В таблице пожертвований не найдено строк с адресами."
    for document, rows in tables.items():
        assert rows == reference, f"Реквизиты расходятся между переводами: {document}"


def _anchors(path: Path) -> set[str]:
    """Якоря Markdown-файла: явные `<a name>` и заголовки в дефисной форме."""
    text = path.read_text(encoding="utf-8")
    result = set(re.findall(r'<a name="([^"]+)"', text))
    for heading in re.findall(r"(?m)^#{1,6}\s+(.+?)\s*$", text):
        slug = heading.strip().lower()
        slug = re.sub(r"[^\w\s-]", "", slug)
        result.add(re.sub(r"\s+", "-", slug))
    return result
