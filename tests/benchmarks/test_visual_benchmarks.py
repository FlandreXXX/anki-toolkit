"""Измерения подготовки большого списка и отрисовки собранного окна."""

from collections.abc import Iterator
from itertools import product
from pathlib import Path
from string import ascii_uppercase

import pytest
from pytest_benchmark.fixture import BenchmarkFixture

pytest.importorskip("playwright")

from playwright.sync_api import Page, sync_playwright

from anki_toolkit.anki.ui_model import PAGE_SIZE, UiModel
from anki_toolkit.core.paths import resources_dir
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
    assert result["total"] == len(records) and len(result["entries"]) == PAGE_SIZE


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
