"""Измерения подготовки большого списка и отрисовки собранного окна."""

from collections.abc import Iterator
from itertools import product
from pathlib import Path
from string import ascii_uppercase

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

pytest.importorskip("playwright")

from playwright.sync_api import Page, sync_playwright

from anki_toolkit.anki.card_pitch import CardPitch, pending_field
from anki_toolkit.anki.ui_model import PAGE_SIZE, UiModel
from anki_toolkit.core.config import default_config
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryService
from anki_toolkit.dictionaries.user import UserEntry
from tests.e2e.visual_browser import (
    URL,
    Transport,
    provide_bundle,
    ready_frame,
    sha,
)
from tests.e2e.visual_images import compare


@pytest.fixture
def browser_page(tmp_path: Path, benchmark: BenchmarkFixture) -> Iterator[Page]:
    bundle = resources_dir() / "configuration"
    if not (bundle / "configuration.js").is_file():
        pytest.skip("Соберите frontend перед измерениями.")
    with sync_playwright() as playwright:
        if not Path(playwright.chromium.executable_path).exists():
            pytest.skip("Установите Chromium перед измерениями.")
        browser = playwright.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1100, "height": 760}, reduced_motion="reduce"
        )
        provide_bundle(context, bundle, Transport(tmp_path / "dict", {"empty": True}).send)
        benchmark.extra_info.update(
            browser=browser.version,
            bundle_sha256=sha(bundle / "configuration.js"),
            sample_size=1100 * 760,
        )
        yield context.new_page()


def test_large_list(benchmark: BenchmarkFixture, tmp_path: Path) -> None:
    model = UiModel(tmp_path / "dict")
    records = [
        UserEntry(f"客{a}{b}", "きゃく", (0, "HL")) for a, b in product(ascii_uppercase, repeat=2)
    ]
    model.service.save_user_entries(records)
    benchmark.extra_info.update(sample_size=len(records), mode="read_archive_and_prepare_page")
    result = benchmark(model.entries, "キャク", 0, refresh=True)
    assert result["total"] == len(records)
    assert len(result["entries"]) == PAGE_SIZE


def _ready(page: Page) -> None:
    page.goto(URL)
    page.locator("[data-ready=true]").wait_for()
    ready_frame(page)


def test_frontend_ready(benchmark: BenchmarkFixture, browser_page: Page) -> None:
    benchmark.extra_info.update(mode="warm_process_navigation_to_paint")
    benchmark.pedantic(_ready, args=(browser_page,), rounds=12)
    assert browser_page.get_by_role("heading", name="Оформление").is_visible()


def test_capture_png(benchmark: BenchmarkFixture, browser_page: Page, tmp_path: Path) -> None:
    _ready(browser_page)
    frame = tmp_path / "frame.png"
    benchmark.extra_info.update(mode="png_capture_of_ready_ui")
    benchmark.pedantic(browser_page.screenshot, kwargs={"path": frame}, rounds=12)
    assert frame.stat().st_size > 0


def test_compare_png(benchmark: BenchmarkFixture, browser_page: Page, tmp_path: Path) -> None:
    _ready(browser_page)
    before, after = tmp_path / "before.png", tmp_path / "after.png"
    browser_page.screenshot(path=before)
    browser_page.get_by_role("switch", name="Тональный акцент").click()
    ready_frame(browser_page)
    browser_page.screenshot(path=after)
    benchmark.extra_info.update(mode="read_compare_and_write_png")
    result = benchmark.pedantic(compare, args=(before, after, tmp_path / "diff"), rounds=12)
    assert float(str(result["changed_ratio"])) > 0


@pytest.mark.parametrize("cold", [True, False], ids=["cold", "warm"])
def test_prepare_card(benchmark: BenchmarkFixture, tmp_path: Path, cold: bool) -> None:
    data = tmp_path / "dict"
    DictionaryService(data).save_user_entry("眉毛", "まゆげ", (1,))
    config = default_config()
    field = "まゆげ{眉毛}"
    template = pending_field(field, field)
    renderer = CardPitch()
    expected = renderer.show(template, config, data)
    benchmark.extra_info.update(
        mode="cold_analysis_and_html" if cold else "warm_snapshot_and_html",
        morae=3,
    )

    def show() -> str:
        if cold:
            renderer.clear()
        return renderer.show(template, config, data)

    assert benchmark(show) == expected


def test_visible_card(benchmark: BenchmarkFixture, browser_page: Page, tmp_path: Path) -> None:
    data = tmp_path / "dict"
    DictionaryService(data).save_user_entry("眉毛", "まゆげ", (1,))
    field = "まゆげ{眉毛}"
    html = CardPitch().show(pending_field(field, field), default_config(), data)
    page = browser_page
    page.set_content('<main id="qa" style="font: 30px sans-serif"></main>')
    assets = resources_dir() / "card-pitch"
    page.add_style_tag(path=assets / "card-pitch.css")
    page.add_script_tag(path=assets / "card-pitch.js")
    benchmark.extra_info.update(
        mode="side_replacement_to_ready_frame",
        bundle_sha256=sha(assets / "card-pitch.js"),
    )

    measured = []

    def show() -> str:
        page.locator("#qa").evaluate("(root, html) => { root.innerHTML = html; }", html)
        path = page.locator("#qa path")
        path.wait_for()
        ready_frame(page)
        result = path.get_attribute("d") or ""
        measured.append(result)
        return result

    expected = show()
    assert expected
    measured.clear()
    assert benchmark.pedantic(show, rounds=12) == expected
    assert measured == [expected] * 12
