"""Действия в настоящем собранном интерфейсе, без локальных данных владельца."""

import os
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect, sync_playwright

from anki_toolkit.core.paths import resources_dir
from tests.e2e.visual_browser import URL, Transport, provide_bundle
from tests.e2e.visual_scenarios import choose


@pytest.mark.skipif(
    os.environ.get("ANKI_TOOLKIT_BROWSER_CHECK") != "1", reason="Отдельный прогон Chromium."
)
def test_configuration_crud_and_appearance(tmp_path: Path) -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": 650, "height": 520})
        transport = Transport(tmp_path / "dict", {"empty": True})
        provide_bundle(context, resources_dir() / "configuration", transport)
        page = context.new_page()
        page.goto(URL, wait_until="domcontentloaded")
        page.wait_for_function("Boolean(document.querySelector('[data-ready]'))")

        class Surface:
            def evaluate(self, expression: str):
                return page.evaluate(expression)

            def wait(self, expression: str) -> None:
                page.wait_for_function(f"() => ({expression})")

            def click(self, selector: str) -> None:
                page.locator(selector).first.click()

            def fill(self, selector: str, value: str) -> None:
                page.locator(selector).first.fill(value)

        choose(Surface(), "Тема оформления", "Тёмная")
        expect(page.locator("html")).to_have_attribute("data-theme", "dark")
        preview = page.get_by_test_id("appearance-preview")
        expect(preview.locator(".contour-line path")).to_have_count(1)
        page.get_by_role("switch", name="Тональный акцент").click()
        expect(preview.locator(".contour-line")).to_have_count(0)
        expect(preview.locator(".contour-mora").first).to_be_visible()
        page.get_by_role("button", name="Сохранить", exact=True).click()
        expect(page.get_by_role("status")).to_contain_text("Настройки сохранены")
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("Boolean(document.querySelector('[data-ready]'))")
        expect(page.get_by_role("switch", name="Тональный акцент")).to_have_attribute(
            "data-state", "unchecked"
        )

        page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
        expect(page.get_by_test_id("word-count")).to_have_text("Записей: 0")
        page.get_by_role("button", name="Добавить слово").first.click()
        page.get_by_label("Написание").fill("客")
        page.get_by_label("Чтение").fill("きゃく")
        first = page.get_by_role("button", name="1. きゃ — высокий")
        expect(first).to_have_attribute("aria-pressed", "false")
        page.get_by_role("button", name="Сохранить запись").click()
        expect(page.get_by_text("Задайте тон каждой моры этого варианта.")).to_be_visible()
        first.focus()
        page.keyboard.press("Space")
        page.get_by_role("button", name="2. く — низкий").click()
        page.get_by_role("button", name="Сохранить запись").click()
        expect(page.get_by_test_id("word-count")).to_have_text("Записей: 1")
        assert transport.model.service.user_entries()[0].positions == ("HL",)

        page.get_by_role("navigation").get_by_role("button", name="Проверка слов").click()
        page.get_by_label("Написание", exact=True).fill("客")
        page.get_by_role("button", name="Проверить").click()
        expect(page.get_by_test_id("analysis-result")).to_have_attribute("data-status", "found")
        page.get_by_role("button", name="Изменить мой вариант").click()
        expect(first).to_have_attribute("aria-pressed", "true")
        page.get_by_label("Чтение").fill("おきゃく")
        expect(page.get_by_role("alertdialog")).to_be_visible()
        page.get_by_role("alertdialog").get_by_role("button", name="Отмена").click()
        expect(page.get_by_label("Чтение")).to_have_value("きゃく")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
