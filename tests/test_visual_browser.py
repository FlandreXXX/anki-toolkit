"""Действия в настоящем собранном интерфейсе, без локальных данных владельца."""

import os
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from PIL import Image, ImageChops
from playwright.sync_api import Page, expect, sync_playwright

from anki_toolkit.core.paths import resources_dir
from tests.e2e.visual_browser import URL, ChromiumSurface, Transport, provide_bundle, ready_frame
from tests.e2e.visual_scenarios import (
    CUSTOM_COLORS,
    assert_window_width,
    choose,
    contour_metrics,
    custom_style,
    numeric,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("ANKI_TOOLKIT_BROWSER_CHECK") != "1", reason="Отдельный прогон Chromium."
)


@pytest.fixture
def visual_page(tmp_path: Path) -> Iterator[tuple[Page, Transport]]:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(viewport={"width": 650, "height": 520})
        transport = Transport(tmp_path / "dict", {"empty": True})
        provide_bundle(context, resources_dir() / "configuration", transport)
        page = context.new_page()
        page.goto(URL, wait_until="domcontentloaded")
        page.wait_for_selector("[data-ready]")
        yield page, transport
        browser.close()


def test_configuration_crud_and_appearance(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    choose(ChromiumSurface(page), "Тема оформления", "Тёмная")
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
    page.get_by_role("button", name="1. きゃ — низкий").click()
    page.get_by_role("button", name="Отмена", exact=True).click()
    page.get_by_role("alertdialog").get_by_role(
        "button", name="Уйти без сохранения", exact=True
    ).click()
    expect(page.get_by_label("Написание", exact=True)).to_have_value("客")
    expect(page.get_by_test_id("analysis-result")).to_have_attribute("data-status", "found")
    assert_window_width(ChromiumSurface(page))

    page.get_by_role("button", name="Изменить мой вариант").click()
    page.get_by_role("button", name="Добавить вариант").click()
    second = page.locator("[data-variant]").nth(1)
    second.get_by_role("button", name="1. きゃ — низкий").click()
    second.get_by_role("button", name="2. く — высокий").click()
    second.get_by_role("button", name="Поднять вариант").click()
    page.get_by_role("button", name="Сохранить запись").click()
    expect(page.get_by_label("Написание", exact=True)).to_have_value("客")
    expect(page.get_by_test_id("analysis-result")).to_have_attribute("data-status", "found")
    assert transport.model.service.user_entries()[0].positions == ("LH", "HL")

    page.locator("label[data-mode=single]").click()
    page.get_by_label("Чтения через запятую").fill("きゃく")
    page.get_by_role("button", name="Проверить").click()
    expect(page.get_by_test_id("analysis-result")).to_have_attribute("data-status", "found")
    page.locator("label[data-mode=all]").click()
    page.get_by_role("button", name="Проверить").click()
    expect(page.get_by_test_id("analysis-result")).to_have_attribute("data-status", "found")


PREVIEW = '[data-testid="appearance-preview"] .contour'


def assert_ink_clear(page: Page) -> None:
    """Сравнить растровые маски линии и глифов, отрисованные самим Chromium."""
    contour = page.locator(PREVIEW)
    css = page.add_style_tag(
        content='[data-testid="appearance-preview"] { background: black } '
        f"{PREVIEW} {{ background: black }} "
        f"{PREVIEW} .contour-row {{ color: white }} "
        f"{PREVIEW} .contour-line path {{ stroke: white }} "
        f"{PREVIEW} .contour-line {{ visibility: hidden }}"
    )
    text = Image.open(BytesIO(contour.screenshot())).convert("L")
    css.evaluate(
        "(sheet, selector) => sheet.textContent += "
        "' ' + selector + ' .contour-line { visibility: visible } ' "
        "+ selector + ' .contour-row { visibility: hidden }'",
        PREVIEW,
    )
    stroke = Image.open(BytesIO(contour.screenshot())).convert("L")
    css.evaluate("(sheet) => sheet.remove()")
    assert ImageChops.darker(text, stroke).point([0] * 32 + [255] * 224).getbbox() is None


def test_screen_geometry_and_independent_controls(visual_page: tuple[Page, Transport]) -> None:
    page, _ = visual_page
    surface = ChromiumSurface(page)

    def geometry(tones: str = "HLL") -> dict:
        ready_frame(page)
        return contour_metrics(surface, PREVIEW, tones)

    default = geometry()
    numeric(surface, "Отступ", "20")
    padding = geometry()
    assert padding["width"] == pytest.approx(default["width"])
    assert padding["bottom"] - padding["top"] == pytest.approx(
        default["bottom"] - default["top"] + 20, abs=0.1
    )
    numeric(surface, "Отступ", "10")
    numeric(surface, "Скругление", "0")
    assert geometry()["shape"] != default["shape"]
    numeric(surface, "Скругление", "6")
    numeric(surface, "Толщина", "8")
    assert geometry()["paint"] == 8
    numeric(surface, "Толщина", "0")
    expect(page.locator(PREVIEW).locator(".contour-line")).to_have_count(0)
    expect(page.locator(PREVIEW).locator(".contour-glyph").first).to_be_visible()
    numeric(surface, "Толщина", "8")
    numeric(surface, "Отступ", "0")
    assert_ink_clear(page)
    numeric(surface, "Масштаб", "0.5")
    assert geometry()["font"] == pytest.approx(default["font"] * 0.5)
    assert_ink_clear(page)
    numeric(surface, "Масштаб", "1.5")
    assert geometry()["font"] == pytest.approx(default["font"] * 1.5)
    numeric(surface, "Толщина", "2.5")
    numeric(surface, "Масштаб", "1")
    numeric(surface, "Отступ", "10")
    choose(surface, "Пример предпросмотра", "星空")
    assert geometry("LHHH")["beyondWord"] == pytest.approx(0, abs=0.05)
    choose(surface, "Пример предпросмотра", "物理学")
    assert geometry("LHHLL")["beyondWord"] > 8

    # Та же ошибка преобразования, которая была в 0.7.0.
    mutant = page.add_style_tag(content=f"{PREVIEW} .contour-line {{ left: -12px }}")
    with pytest.raises(AssertionError, match="distances"):
        geometry("LHHLL")
    mutant.evaluate("(sheet) => sheet.remove()")


def test_compact_actions_shared_style_and_main_overflow(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    page.set_viewport_size({"width": 430, "height": 390})
    surface = ChromiumSurface(page)
    custom_style(surface)
    page.get_by_role("button", name="Отменить правки").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Отменить правки").click()
    assert contour_metrics(surface, PREVIEW, "HLL")["paint"] == 2.5

    custom_style(surface)
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Настройки сохранены")
    page.reload()
    page.wait_for_selector("[data-ready]")
    assert contour_metrics(surface, PREVIEW, "HLL")["stops"] == list(CUSTOM_COLORS)
    page.get_by_role("spinbutton", name="Толщина, точное значение").fill("5")
    page.get_by_role("button", name="По умолчанию").click()
    page.get_by_role("alertdialog").get_by_role("button", name="По умолчанию").click()
    expect(page.get_by_role("spinbutton", name="Толщина, точное значение")).to_have_value("2.5")
    assert transport.config.to_mapping()["display"]["outline_width"] == 4

    page.locator('nav [aria-label="О дополнении"]').click()
    page.locator("main dd").evaluate("(el) => { el.textContent = '/isolated/' + 'a'.repeat(160) }")
    assert_window_width(surface)
    page.locator("main dd").evaluate("(el) => { el.style.minWidth = '1200px' }")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    with pytest.raises(AssertionError, match="Переполнение main"):
        assert_window_width(surface)


def test_late_search_replies_cannot_replace_the_current_form(
    visual_page: tuple[Page, Transport],
) -> None:
    page, _ = visual_page
    surface = ChromiumSurface(page)
    page.evaluate("""() => {
      const provide = window.ankiToolkitTransport;
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action !== 'analyze') return provide(request, receive);
        window.releaseSearch = () => new Promise(resolve => provide(request, value => {
          receive(value);
          resolve();
        }));
      };
    }""")
    choose(surface, "Пример предпросмотра", "Свой запрос")
    preview = page.get_by_label("Запрос для предпросмотра")
    preview.fill("ぬ{来客}")
    page.get_by_role("button", name="Показать").click()
    preview.fill("まゆげ{眉毛}")
    page.evaluate("window.releaseSearch()")
    ready_frame(page)
    expect(page.get_by_test_id("appearance-preview").get_by_role("alert")).to_have_count(0)
    expect(preview).to_have_value("まゆげ{眉毛}")

    page.locator('nav [aria-label="Проверка слов"]').click()
    page.locator("label[data-mode=raw]").click()
    field = page.locator("#analysis-input")
    field.fill("まゆげ{眉毛}")
    page.get_by_role("button", name="Проверить").click()
    page.get_by_role("button", name="Очистить").click()
    page.evaluate("window.releaseSearch()")
    ready_frame(page)
    expect(field).to_have_value("")
    expect(page.get_by_test_id("analysis-result")).to_have_count(0)


def test_long_editor_scrolls_text_and_controls_together(
    visual_page: tuple[Page, Transport],
) -> None:
    page, _ = visual_page
    page.set_viewport_size({"width": 430, "height": 390})
    surface = ChromiumSurface(page)
    numeric(surface, "Масштаб", "3")
    page.locator('nav [aria-label="Мои слова"]').click()
    page.get_by_role("button", name="Добавить слово").first.click()
    page.get_by_label("Написание").fill("国際空港")
    page.get_by_label("Чтение").fill("こくさいくうこう")
    for index, (mora, tone) in enumerate(zip("こくさいくうこう", "LHHHHHLL", strict=True), 1):
        label = "высокий" if tone == "H" else "низкий"
        page.get_by_role("button", name=f"{index}. {mora} — {label}").click()
    page.get_by_role("button", name="Высокий", exact=True).click()
    ready_frame(page)
    contour = page.locator("[data-variant] .contour")
    assert contour.evaluate("(el) => el.scrollWidth > el.clientWidth")
    expect(contour).to_have_attribute("tabindex", "0")
    metrics = contour_metrics(surface, "[data-variant] .contour", "LHHHHHLL")
    assert metrics["beyondWord"] > 0
    last = page.get_by_role("button", name="8. う — высокий")
    last.focus()
    page.keyboard.press("Space")
    expect(last).to_have_attribute("aria-pressed", "true")
    assert contour.evaluate("(el) => el.scrollLeft > 0")
    assert contour.evaluate("""el => {
      const area = el.getBoundingClientRect();
      const last = document.activeElement.getBoundingClientRect();
      return area.left <= last.left && last.right <= area.right;
    }""")
    assert_window_width(surface)
