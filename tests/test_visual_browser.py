"""Действия в настоящем собранном интерфейсе, без локальных данных владельца."""

import os
import re
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import pytest

pytest.importorskip("playwright")

from PIL import Image, ImageChops
from playwright.sync_api import Page, expect, sync_playwright

from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryError, ErrorKind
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


def delay_bridge(page: Page, action: str) -> None:
    page.evaluate(
        """action => {
          const send = window.ankiToolkitTransport;
          window.heldRequests = [];
          window.ankiToolkitTransport = (request, receive) => {
            if (request.action === action) {
              window.heldRequests.push({
                run: () => new Promise(resolve => send(request, reply => {
                  receive(reply);
                  resolve();
                })),
                receive,
              });
            } else send(request, receive);
          };
        }""",
        action,
    )


def test_late_word_open_respects_navigation_and_latest_selection(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    for term, reading in (("来客", "らいきゃく"), ("客", "きゃく")):
        transport.model.service.save_user_entry(term, reading, (0,))
    words = page.get_by_role("navigation").get_by_role("button", name="Мои слова")
    words.click()
    first = page.get_by_role("button", name="Изменить 客 — きゃく", exact=True)
    second = page.get_by_role("button", name="Изменить 来客 — らいきゃく", exact=True)
    delay_bridge(page, "entry")
    first.click()
    page.get_by_role("navigation").get_by_role("button", name="О дополнении").click()
    page.evaluate("window.heldRequests[0].run()")
    expect(page.get_by_role("heading", name="О дополнении")).to_be_visible(timeout=500)
    words.click()
    first.click()
    second.click()
    page.evaluate("window.heldRequests[2].run()")
    expect(page.get_by_label("Написание")).to_have_value("来客")
    page.evaluate("window.heldRequests[1].run()")
    expect(page.get_by_label("Написание")).to_have_value("来客")


def test_delayed_entry_save_locks_draft_and_preserves_it_after_error(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    page.get_by_role("button", name="Добавить слово").first.click()
    page.get_by_label("Написание").fill("客")
    page.get_by_label("Чтение").fill("きゃく")
    page.get_by_role("button", name="1. きゃ — высокий").click()
    page.get_by_role("button", name="2. く — низкий").click()
    delay_bridge(page, "saveEntry")
    page.get_by_role("button", name="Сохранить запись").click()
    expect(page.get_by_role("button", name="1. きゃ — низкий")).to_be_disabled(timeout=500)
    expect(page.get_by_role("button", name="Высокий", exact=True)).to_be_disabled()
    expect(page.get_by_role("button", name="Добавить вариант")).to_be_disabled()
    expect(page.get_by_role("button", name="Отмена", exact=True)).to_be_disabled()
    page.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:closeRequested'))")
    expect(page.get_by_role("alertdialog")).to_have_count(0)
    page.evaluate("""window.heldRequests[0].receive({
      ok: false, error: {kind: 'test', message: 'Запись недоступна.'}
    })""")
    expect(page.get_by_role("alert")).to_have_text("Запись недоступна.")
    expect(page.get_by_label("Чтение")).to_have_value("きゃく")
    expect(page.get_by_role("button", name="1. きゃ — высокий")).to_have_attribute(
        "aria-pressed", "true"
    )
    page.get_by_role("button", name="Высокий", exact=True).click()
    page.get_by_role("button", name="Сохранить запись").click()
    page.evaluate("window.heldRequests[1].run()")
    expect(page.get_by_test_id("word-count")).to_have_text("Записей: 1")
    assert transport.model.service.user_entries()[0].positions == ("HLH",)


def test_personal_preview_follows_the_real_dictionary(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    surface = ChromiumSurface(page)
    field = "Пример предпросмотра"
    preview = page.get_by_test_id("appearance-preview")
    choose(surface, field, "Из моих слов")
    expect(preview).to_contain_text("пока нет записей")
    expect(preview.locator("svg")).to_have_count(0)
    service = transport.model.service
    entry = service.save_user_entry("来客", "らいきゃく", ("HLLL",))
    choose(surface, field, "眉毛")
    choose(surface, field, "Из моих слов")
    expect(preview.get_by_role("img")).to_have_attribute(
        "aria-label", "らいきゃく. Тоны мор: H L L L. Тон после слова: неизвестен."
    )
    service.save_user_entry("来客", "らいきゃく", ("LHHH",), previous=entry)
    choose(surface, field, "眉毛")
    choose(surface, field, "Из моих слов")
    expect(preview.get_by_role("img")).to_have_attribute(
        "aria-label", "らいきゃく. Тоны мор: L H H H. Тон после слова: неизвестен."
    )


def test_exact_input_round_trips_and_rejects_empty_or_out_of_range(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    width = page.get_by_label("Толщина, точное значение")
    scale = page.get_by_label("Масштаб, точное значение")
    width.fill("0.0004")
    scale.fill("100.0004")
    for invalid in ("", "301"):
        scale.fill(invalid)
        expect(scale).to_have_attribute("aria-invalid", "true")
        page.get_by_role("button", name="Сохранить", exact=True).focus()
        expect(scale).to_have_value("100.0004")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_text("Настройки сохранены.")).to_be_visible()
    assert transport.config.display.font_scale == 1.000004
    assert transport.config.display.outline_width == 0.0004
    page.reload()
    expect(width).to_have_value("0.0004")
    expect(scale).to_have_value("100.0004")
    slider = page.get_by_role("slider", name="Масштаб")
    slider.focus()
    page.keyboard.press("Home")
    page.keyboard.press("ArrowRight")
    expect(scale).to_have_value("51")


def test_japanese_composition_waits_for_confirmed_text(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    saved = transport.model.service.save_user_entry("客", "きゃく", ("HL",))
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    expect(page.get_by_test_id("word-count")).to_have_text("Записей: 1")
    delay_bridge(page, "entries")
    search = page.get_by_label("Поиск по написанию или чтению")
    search.dispatch_event("compositionstart")
    search.fill("き")
    search.fill("きゃく")
    page.wait_for_timeout(175)  # Дольше задержки поиска по завершённому вводу.
    assert page.evaluate("window.heldRequests.length") == 0
    search.dispatch_event("compositionend")
    page.wait_for_function("window.heldRequests.length === 1")
    page.evaluate("window.heldRequests[0].run()")
    expect(page.get_by_test_id("word-count")).to_have_text("Найдено 1 из 1")
    page.get_by_role("button", name="Изменить 客 — きゃく").click()
    reading = page.get_by_label("Чтение")
    reading.dispatch_event("compositionstart")
    reading.fill("き")
    reading.fill("きゃく")
    reading.locator("xpath=ancestor::form").dispatch_event("submit")
    expect(page.get_by_role("button", name="Сохранить запись")).to_be_disabled()
    reading.dispatch_event("compositionend")
    expect(reading).to_have_value("きゃく")
    expect(page.get_by_role("button", name="Сохранить запись")).to_be_enabled()
    assert transport.model.service.user_entries() == (saved,)


def test_small_light_contour_keeps_accessible_colors_and_dialog_focus(
    visual_page: tuple[Page, Transport],
) -> None:
    page, _ = visual_page
    page.emulate_media(reduced_motion="reduce")
    surface = ChromiumSurface(page)
    colors = ("#a23864", "#2759bd")
    choose(surface, "Тема оформления", "Светлая")
    for label, color in zip(("Высокий тон", "Низкий тон"), colors, strict=True):
        page.get_by_role("button", name=f"{label}: {color}", exact=True).click()
    numeric(surface, "Масштаб", "50")
    assert contour_metrics(surface, PREVIEW, "HLL")["stops"] == list(colors)
    background = page.get_by_role("region", name="Предпросмотр").evaluate(
        "node => getComputedStyle(node).backgroundColor"
    )

    def luminance(rgb: list[int]) -> float:
        channels = [component / 255 for component in rgb]
        linear = [
            value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
            for value in channels
        ]
        return sum(
            weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear, strict=True)
        )

    light = luminance([int(value) for value in re.findall(r"\d+", background)])
    for color in colors:
        ink = luminance([int(color[index : index + 2], 16) for index in (1, 3, 5)])
        assert (light + 0.05) / (ink + 0.05) >= 3
    choose(surface, "Тема оформления", "Тёмная")
    assert contour_metrics(surface, PREVIEW, "HLL")["stops"] == list(colors)

    close = page.get_by_role("button", name="Закрыть", exact=True)
    close.click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_be_visible()
    assert dialog.evaluate("node => getComputedStyle(node).animationDuration") == "0s"
    assert dialog.evaluate("node => getComputedStyle(node).opacity") == "1"
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(close).to_be_focused()


def test_following_tone_changes_only_the_tail(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    transport.model.service.save_user_entry("来客", "らいきゃく", ("LHHH",))
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    page.get_by_role("button", name="Изменить 来客 — らいきゃく").click()
    page.get_by_label("Чтение").fill("おきゃく")
    page.get_by_role("alertdialog").get_by_role("button", name="Сбросить тоны").click()
    page.get_by_role("button", name="1. お — низкий").click()
    page.get_by_role("button", name="2. きゃ — высокий").click()
    page.get_by_role("button", name="3. く — высокий").click()
    ready_frame(page)
    surface = ChromiumSurface(page)
    unknown = contour_metrics(surface, "[data-variant] .contour", "LHH")
    assert unknown["beyondWord"] == pytest.approx(0, abs=0.1)
    assert page.get_by_role("group", name="Вариант 1.", exact=False).count() == 1
    for label, line in (("Высокий", "высокий"), ("Низкий", "низкий")):
        page.get_by_role("button", name=label, exact=True).click()
        ready_frame(page)
        known = contour_metrics(surface, "[data-variant] .contour", "LHH")
        assert known["beyondWord"] > 0
        assert known["shape"] != unknown["shape"]
        expect(
            page.get_by_role("group", name=f"Тон после слова: {line}.", exact=False)
        ).to_be_visible()
        assert len(known["turns"]) == (2 if label == "Высокий" else 4)


def test_analysis_reports_a_service_failure_and_can_retry(
    visual_page: tuple[Page, Transport], monkeypatch: pytest.MonkeyPatch
) -> None:
    page, transport = visual_page
    transport.model.service.save_user_entry("客", "きゃく", ("HL",))
    page.get_by_role("navigation").get_by_role("button", name="Проверка слов").click()
    term = page.get_by_label("Написание", exact=True)
    term.fill("客")
    check = page.get_by_role("button", name="Проверить", exact=True)
    result = page.get_by_test_id("analysis-result")

    def unavailable(_term: str):
        raise DictionaryError(ErrorKind.CONFLICT, "Не удалось прочитать словарь.")

    with monkeypatch.context() as patched:
        patched.setattr(transport.model.service, "lookup_readings", unavailable)
        check.click()
        expect(result).to_have_attribute("data-status", "dictionary_error")
        expect(result).to_contain_text("Не удалось прочитать словарь")
        expect(term).to_have_value("客")
    check.click()
    expect(result).to_have_attribute("data-status", "found")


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
    numeric(surface, "Масштаб", "50")
    assert geometry()["font"] == pytest.approx(default["font"] * 0.5)
    assert_ink_clear(page)
    numeric(surface, "Масштаб", "150")
    assert geometry()["font"] == pytest.approx(default["font"] * 1.5)
    numeric(surface, "Толщина", "2.5")
    numeric(surface, "Масштаб", "100")
    numeric(surface, "Отступ", "10")
    choose(surface, "Пример предпросмотра", "星空")
    assert geometry("LHHH")["beyondWord"] == pytest.approx(0, abs=0.05)
    choose(surface, "Пример предпросмотра", "物理学")
    assert geometry("LHHLL")["beyondWord"] > 8

    # Сдвиг полотна не должен маскироваться совпадением локальных SVG-координат.
    mutant = page.add_style_tag(content=f"{PREVIEW} .contour-line {{ left: -12px }}")
    with pytest.raises(AssertionError, match="distances"):
        geometry("LHHLL")
    mutant.evaluate("(sheet) => sheet.remove()")


def test_six_style_parameters_reach_all_four_surfaces(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.model.service.save_user_entry("眉毛", "まゆげ", ("HLLL",))
    surface = ChromiumSurface(page)
    nav = page.get_by_role("navigation")

    def navigate(name: str) -> None:
        nav.get_by_role("button", name=name).click()

    def measure(selector: str) -> dict:
        page.locator(f"{selector} .contour-line path").first.wait_for()
        ready_frame(page)
        return contour_metrics(surface, selector, "HLL")

    def all_surfaces() -> dict[str, dict]:
        preview = measure(PREVIEW)
        navigate("Мои слова")
        words = measure("tbody .contour")
        page.get_by_role("button", name="Изменить 眉毛 — まゆげ").click()
        editor = measure("[data-variant] .contour")
        page.get_by_role("button", name="Отмена", exact=True).click()
        navigate("Проверка слов")
        page.get_by_label("Написание", exact=True).fill("眉毛")
        page.get_by_role("button", name="Проверить").click()
        result = measure("[data-reading] .contour")
        navigate("Оформление")
        return {"предпросмотр": preview, "слова": words, "редактор": editor, "проверка": result}

    numeric(surface, "Скругление", "0")
    default = all_surfaces()
    numeric(surface, "Скругление", "1.25")
    rounded = all_surfaces()
    assert all(not frame["turns"] for frame in default.values())
    assert all(len(frame["turns"]) == 2 and min(frame["turns"]) > 0.5 for frame in rounded.values())

    custom_style(surface)
    custom = all_surfaces()
    for name, frame in custom.items():
        assert frame["stops"] == list(CUSTOM_COLORS), name
        assert frame["paint"] == 4, name
        assert len(frame["turns"]) == 2 and min(frame["turns"]) > 1.25, name
        assert frame["font"] == pytest.approx(default[name]["font"] * 1.25), name
        assert frame["bottom"] - frame["top"] > default[name]["bottom"] - default[name]["top"] + 12

    page.get_by_role("switch", name="Тональный акцент").click()
    expect(page.locator(f"{PREVIEW} .contour-line")).to_have_count(0)
    navigate("Мои слова")
    expect(page.locator("tbody .contour-glyph").first).to_be_visible()
    expect(page.locator("tbody .contour-line")).to_have_count(0)
    page.get_by_role("button", name="Изменить 眉毛 — まゆげ").click()
    assert measure("[data-variant] .contour")["stops"] == list(CUSTOM_COLORS)
    page.get_by_role("button", name="Отмена", exact=True).click()
    navigate("Проверка слов")
    assert measure("[data-reading] .contour")["stops"] == list(CUSTOM_COLORS)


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
    numeric(surface, "Масштаб", "300")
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
