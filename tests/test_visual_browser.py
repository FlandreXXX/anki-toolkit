"""Действия в настоящем собранном интерфейсе, без локальных данных владельца."""

import json
import math
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip("playwright")

from PIL import Image, ImageChops
from playwright.sync_api import Browser, Locator, Page, expect, sync_playwright

from anki_toolkit.anki.card_pitch import CardPitch, pending_field
from anki_toolkit.anki.localization import label as localized
from anki_toolkit.audio.service import _status_value
from anki_toolkit.core.config import Config, default_config
from anki_toolkit.core.paths import resources_dir
from anki_toolkit.dictionaries import DictionaryError, DictionaryService, ErrorKind
from anki_toolkit.dictionaries.storage import INDEX_NAME
from tests.e2e.visual_browser import (
    _VOICE,
    _VOICE_ENDPOINT_INVALID,
    _VOICE_ENDPOINT_LONG,
    _VOICE_OTHER,
    URL,
    ChromiumSurface,
    Transport,
    provide_bundle,
    ready_frame,
    scenario_transport,
)
from tests.e2e.visual_scenarios import (
    CUSTOM_COLORS,
    analysis,
    assert_window_width,
    byte_unit,
    choose,
    contour_metrics,
    custom_style,
    numeric,
    perform,
)

from .dictionary_fixtures import archive, jmdict_file, pitch
from .dictionary_fixtures import index as dictionary_index

pytestmark = pytest.mark.skipif(
    os.environ.get("ANKI_TOOLKIT_BROWSER_CHECK") != "1", reason="Отдельный прогон Chromium."
)


def eq_gain_db(bands: list[tuple[float, float, float]], rate: int, hz: float) -> float:
    w = 2 * math.pi * hz / rate
    total = 0.0
    for center_hz, gain_db, q in bands:
        center = 2 * math.pi * center_hz / rate
        alpha = math.sin(center) / (2 * q)
        gain = 10 ** (gain_db / 40)
        real = math.cos(w) - math.cos(center)
        imag = math.sin(w) * alpha
        total += 10 * math.log10((real**2 + (imag * gain) ** 2) / (real**2 + (imag / gain) ** 2))
    return total


def graph_db(curve: Locator, hz: float) -> float:
    points = curve.evaluate("p => Array.from(p.points, v => [v.x, v.y])")
    top_attr = curve.get_attribute("data-eq-top")
    limit_attr = curve.get_attribute("data-eq-limit")
    assert top_attr is not None
    assert limit_attr is not None
    top = float(top_attr)
    limit = float(limit_attr)
    x = 100 * math.log(hz / 20) / math.log(top / 20)
    for (x1, y1), (x2, y2) in pairwise(points):
        if x1 <= x <= x2:
            y = y1 if x2 == x1 else y1 + (y2 - y1) * (x - x1) / (x2 - x1)
            return (50 - y) * limit / 50
    raise AssertionError(f"На графике нет амплитуды на частоте {hz} Гц")


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        yield browser


@pytest.fixture
def visual_page(tmp_path: Path, browser: Browser) -> Iterator[tuple[Page, Transport]]:
    with browser.new_context(viewport={"width": 650, "height": 520}) as context:
        transport = Transport(tmp_path / "dict", {"empty": True})
        provide_bundle(context, resources_dir() / "configuration", transport.send)
        page = context.new_page()
        page.goto(URL, wait_until="domcontentloaded")
        page.wait_for_selector("[data-ready]")
        yield page, transport


def test_card_uses_the_configuration_contour_and_keeps_css_local(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    config_page, _ = visual_page
    data = tmp_path / "card-dict"
    DictionaryService(data).save_user_entry("眉毛", "まゆげ", (1,))
    field = "まゆげ{眉毛}"
    html = CardPitch().show(pending_field(field, field), default_config(), data)
    sample = config_page.get_by_test_id("appearance-preview").locator(".atk-contour").first
    expect(sample.locator("path")).to_have_count(1)
    glyph = sample.locator(".atk-contour-glyph").first
    font = glyph.evaluate("(node) => getComputedStyle(node).font")
    color = glyph.evaluate("(node) => getComputedStyle(node).color")
    card = config_page.context.new_page()
    card.set_content(f'<main id="qa">{html}{html}<div id="unchanged">Обычный текст</div></main>')
    expect(card.locator(".anki-toolkit-pitch").first).to_have_text("まゆげ")
    expect(card.locator("svg")).to_have_count(0)
    display = default_config().display
    card.add_style_tag(
        content=f"body {{ font: {font}; color: {color}; }} "
        f".anki-toolkit-pitch:first-child {{ --atk-pitch-stroke-width:{display.outline_width}px; "
        f"--atk-pitch-corner-radius:{display.corner_radius}px; "
        f"--atk-pitch-padding:{display.padding}px; }}"
        ".anki-toolkit-pitch:nth-child(2) { --atk-pitch-font-scale: 1.15; "
        "--atk-pitch-stroke-width: 3.25px; --atk-pitch-padding: 7.5px; "
        "--atk-pitch-high-color: rebeccapurple; --atk-pitch-corner-radius: 999px; } "
    )
    assets = resources_dir() / "card-pitch"
    card.add_style_tag(path=assets / "card-pitch.css")
    card.evaluate("""() => {
        const measure = CanvasRenderingContext2D.prototype.measureText;
        window.toolkitMeasureCalls = 0;
        CanvasRenderingContext2D.prototype.measureText = function(text) {
            window.toolkitMeasureCalls++;
            return measure.call(this, text);
        };
        const Resize = ResizeObserver;
        const tracked = window.toolkitObserved = new Map();
        window.ResizeObserver = class extends Resize {
            observe(node, options) {
                if (!tracked.has(this)) tracked.set(this, new Set());
                tracked.get(this).add(node);
                super.observe(node, options);
            }
            unobserve(node) {
                const nodes = tracked.get(this);
                nodes?.delete(node);
                if (!nodes?.size) tracked.delete(this);
                super.unobserve(node);
            }
            disconnect() {
                tracked.delete(this);
                super.disconnect();
            }
        };
    }""")
    card.add_script_tag(path=assets / "card-pitch.js")
    root = card.locator(".anki-toolkit-pitch")
    first, second = root.first, root.nth(1)
    expect(root.locator("path")).to_have_count(2)
    expect(first.locator("path")).to_have_attribute("d", sample.locator("path").get_attribute("d"))
    assert first.locator("linearGradient").get_attribute("id") != second.locator(
        "linearGradient"
    ).get_attribute("id")
    expect(second.locator("path")).to_have_attribute("stroke-width", "3.25")
    expect(second.locator("stop").first).to_have_attribute("stop-color", "rebeccapurple")
    expect(card.locator("#unchanged")).to_have_text("Обычный текст")

    sample.locator(".atk-contour-frame").screenshot(path=tmp_path / "configuration-contour.png")
    first.locator(".atk-contour-frame").screenshot(path=tmp_path / "card-contour.png")
    card.screenshot(path=tmp_path / "card-instances.png")

    initial = card.evaluate("window.toolkitMeasureCalls")
    original_path = first.locator("path").get_attribute("d")
    first.evaluate("(node) => node.style.setProperty('--atk-pitch-high-color', '#090')")
    expect(first.locator("stop").first).to_have_attribute("stop-color", "#090")
    expect(first.locator("path")).to_have_attribute("d", original_path)
    assert card.evaluate("window.toolkitMeasureCalls") == initial

    seen = set()
    for _ in range(100):
        card.locator("#qa").evaluate("(root, html) => { root.innerHTML = html; }", html)
        expect(root.locator("path")).to_have_count(1)
        seen.add(first.locator("linearGradient").get_attribute("id"))
    assert len(seen) == 100
    assert card.evaluate("window.toolkitMeasureCalls") == initial
    active = card.evaluate(
        "Array.from(window.toolkitObserved.values(), nodes => [...nodes]).flat()"
    )
    assert active
    assert card.evaluate(
        "Array.from(window.toolkitObserved.values())"
        ".every(nodes => [...nodes].every(n => n.isConnected))"
    )
    first.evaluate("(node) => node.style.fontSize = '92px'")
    expect(first.locator("path")).not_to_have_attribute("d", original_path)
    assert card.evaluate("window.toolkitMeasureCalls") > initial
    first.evaluate("(node) => node.style.fontFamily = 'DelayedContour, sans-serif'")
    card.wait_for_function(
        "getComputedStyle(document.querySelector('.atk-contour-glyph')).fontFamily.includes('DelayedContour')"
    )
    ready_frame(card)
    before_font = card.evaluate("window.toolkitMeasureCalls")
    card.evaluate("""async () => {
        const font = new FontFace('DelayedContour', 'local("Arial"), local("Liberation Sans")');
        document.fonts.add(font);
        await font.load();
        await document.fonts.ready;
    }""")
    card.wait_for_function("(count) => window.toolkitMeasureCalls > count", arg=before_font)
    first.evaluate("(node) => node.style.setProperty('--atk-pitch-stroke-width', '0px')")
    expect(first.locator("path")).to_have_count(0)
    assert "".join(first.locator(".atk-contour-glyph").all_text_contents()) == "まゆげ"


def test_card_follows_local_layout_and_ignores_generic_classes(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    data = tmp_path / "layout"
    DictionaryService(data).save_user_entry("眉毛", "まゆげ", (1,))
    query = "まゆげ{眉毛}"
    html = CardPitch().show(pending_field(query, query), default_config(), data)
    page = visual_page[0].context.new_page()
    page.set_content(f"""<style>
        .contour, .baseline, .contour-row, .contour-frame,
        .contour-line, .contour-mora, .contour-glyph {{ display:none !important }}
        .custom .anki-toolkit-pitch {{ font-size:36px; --atk-pitch-stroke-width:3px }}
        section {{ width:100%; font-size:16px }}
        </style><main id="qa">
        <section style="text-align:left"><i>{html}</i> рядом</section>
        <section style="text-align:right">{html}</section>
        <section class="custom" style="display:flex;justify-content:center">{html}</section>
        <section style="display:grid;justify-items:end;font-size:32px">{html}</section>
        <section style="font-size:14px;--atk-pitch-font-scale:0.75">{html}</section>
        <span class="contour">Контроль</span></main>""")
    assets = resources_dir() / "card-pitch"
    page.add_style_tag(path=assets / "card-pitch.css")
    page.add_script_tag(path=assets / "card-pitch.js")
    expect(page.locator("path")).to_have_count(5)
    expect(page.locator(".contour")).to_be_hidden()
    expect(page.locator(".atk-contour-line").first).to_be_visible()
    expect(page.locator(".atk-contour-glyph").first).to_be_visible()
    expect(page.locator("section").first).to_contain_text("рядом")
    assert not page.locator(".anki-toolkit-pitch div").count()
    for width in (620, 240, 900):
        page.set_viewport_size({"width": width, "height": 520})
        ready_frame(page)
        metrics = page.locator("section").evaluate_all("""rows => rows.map(row => {
          const root=row.querySelector('.anki-toolkit-pitch');
          const rect=root.getBoundingClientRect(), parent=row.getBoundingClientRect();
          return [rect.left-parent.left,parent.right-rect.right,
            parseFloat(getComputedStyle(root.querySelector('.atk-contour-glyph')).fontSize)]
        })""")
        assert metrics[0][0] == 0
        assert metrics[0][2] > 16
        assert metrics[1][1] == metrics[3][1] == 0
        assert abs(metrics[2][0] - metrics[2][1]) < 1
        assert metrics[2][2] == 36
        assert metrics[3][2] == 32
        assert metrics[4][2] == 10.5
        expect(page.locator(".custom path")).to_have_attribute("stroke-width", "3")
        page.screenshot(path=tmp_path / f"layout-{width}.png")


def test_card_contour_alignment_is_independent_of_host_direction(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    data = tmp_path / "rtl"
    DictionaryService(data).save_user_entry("眉毛", "まゆげ", (1,))
    html = CardPitch().show(pending_field("まゆげ{眉毛}", "まゆげ{眉毛}"), default_config(), data)
    page = visual_page[0].context.new_page()
    page.set_content(f"""<main id="qa" style="font:32px sans-serif">
        <div class="case" dir="ltr">{html}</div>
        <div class="case" dir="rtl">{html}</div>
        </main>""")
    assets = resources_dir() / "card-pitch"
    page.add_style_tag(path=assets / "card-pitch.css")
    page.add_script_tag(path=assets / "card-pitch.js")
    expect(page.locator(".anki-toolkit-pitch path")).to_have_count(2)
    ready_frame(page)

    offsets = []
    for index, case in enumerate(page.locator(".case").all()):
        case.locator(".atk-contour-frame").screenshot(path=tmp_path / f"direction-{index}.png")
        offsets.append(
            case.locator(".anki-toolkit-pitch").evaluate("""root => {
              const row = root.querySelector('.atk-contour-row').getBoundingClientRect();
              const path = root.querySelector('path');
              const start = path.getPointAtLength(0);
              return path.ownerSVGElement.getBoundingClientRect().left + start.x - row.left;
            }""")
        )

    assert offsets[1] == pytest.approx(offsets[0], abs=1)


def test_card_scrolls_long_reading_inside_its_container(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    config_page, _ = visual_page
    data = tmp_path / "long"
    reading = "キャットウーン" * 24
    DictionaryService(data).save_user_entry("猫", reading, (0,))
    field = f"{reading}{{猫}}"
    renderer = CardPitch()
    card = config_page.context.new_page()
    card.set_content(
        f'<main id="qa" style="width: 235px; font-size: 32px">'
        f"{renderer.show(pending_field(field, field), default_config(), data)}</main>"
    )
    assets = resources_dir() / "card-pitch"
    card.add_style_tag(path=assets / "card-pitch.css")
    card.add_script_tag(path=assets / "card-pitch.js")
    contour = card.locator(".anki-toolkit-pitch .atk-contour")
    expect(contour.locator("path")).to_have_count(1)
    expect(contour).to_have_attribute("tabindex", "0")
    assert contour.evaluate("(el) => el.scrollWidth > el.clientWidth")
    assert card.locator("#qa").evaluate("(el) => el.scrollWidth === el.clientWidth")
    assert "".join(contour.locator(".atk-contour-glyph").all_text_contents()) == reading
    contour.evaluate("(el) => { el.scrollLeft = el.scrollWidth; }")
    expect(contour.locator(".atk-contour-glyph").last).to_be_in_viewport()
    card.screenshot(path=tmp_path / "card-long.png")


def test_audio_waits_for_card_fade_before_deciding_visibility(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    from anki_toolkit.anki import card_audio

    page, _ = visual_page
    card = page.context.new_page()
    front = card_audio.Button(("雨", "word"), True, 0)
    hidden = card_audio.Button(("雪", "word"), False, 0)
    card.set_content(
        f'<main id="qa" style="opacity:0">{front.html()}<div hidden>{hidden.html()}</div></main>'
    )
    timer = Mock()
    audio = card_audio.CardAudio(tmp_path, Mock(), timer)
    web = SimpleNamespace(
        eval=card.evaluate,
        evalWithCallback=lambda script, callback: callback(card.evaluate(script)),
    )
    show = card_audio.Show(None, True, web, [front, hidden])
    audio.shows[None] = show
    audio.start = Mock()
    audio.inspect(show, 1)
    assert front.active
    assert hidden.active
    audio.start.assert_not_called()
    card.locator("#qa").evaluate("qa => qa.style.opacity = '1'")
    timer.singleShot.call_args.args[1]()
    audio.start.assert_called_once_with(show, front)
    assert show.visible == [front]
    assert not hidden.active
    card.close()


def test_audio_button_uses_replay_button_style_and_allows_card_overrides(
    visual_page: tuple[Page, Transport],
) -> None:
    page, _ = visual_page
    from anki_toolkit.anki import card_audio

    assets = resources_dir() / "card-pitch"
    replay = card_audio.Button(("雨", "word"), False, 0, state="ready")
    ready = replay.html()
    waiting = card_audio.Button(("雨", "word"), False, 1).html()
    generated = card_audio.Button(("雨", "word"), False, 2, state="generating").html()
    playing = card_audio.Button(("雨", "word"), False, 3, state="playing").html()
    error = card_audio.Button(("雨", "word"), False, 4, state="error").html()
    card = page.context.new_page()
    card.set_content(
        "<style>button{background:rgb(100,100,100);border:2px solid red;"
        "padding:8px 10px;margin:1em .5em}</style>"
        f'<main id="qa">{ready}{waiting}{generated}{playing}{error}</main>'
    )
    card.add_style_tag(path=assets / "card-pitch.css")
    buttons = card.locator("#qa button.atk-audio")
    expect(buttons).to_have_count(5)
    assert buttons.nth(0).evaluate("b => b.matches('button.replay-button.atk-audio')")
    assert buttons.nth(0).evaluate("b => b.className.includes('soundLink')") is False
    assert buttons.nth(0).evaluate("b => Math.round(b.getBoundingClientRect().width)") == 40
    assert buttons.nth(0).evaluate("b => Math.round(b.getBoundingClientRect().height)") == 40
    assert buttons.nth(0).evaluate("b => getComputedStyle(b.querySelector('svg')).width") == "40px"
    assert buttons.nth(0).evaluate("b => getComputedStyle(b).backgroundColor") == "rgba(0, 0, 0, 0)"
    assert buttons.nth(0).evaluate("b => getComputedStyle(b).borderTopWidth") == "0px"
    assert buttons.nth(0).evaluate("b => getComputedStyle(b).paddingLeft") == "0px"
    buttons.nth(0).hover()
    assert buttons.nth(0).evaluate("b => getComputedStyle(b).backgroundColor") == "rgba(0, 0, 0, 0)"
    assert (
        buttons.nth(0).evaluate("b => getComputedStyle(b.querySelector('svg circle')).fill")
        == "rgb(255, 255, 255)"
    )
    assert (
        buttons.nth(0).evaluate("b => getComputedStyle(b.querySelector('svg path')).fill")
        == "rgb(65, 65, 65)"
    )
    for index in (1, 2, 3, 4):
        button = buttons.nth(index)
        expect(button.locator("svg")).to_have_count(0)
        assert button.evaluate("b => getComputedStyle(b, '::before').content") not in ("none", "")
        assert button.evaluate("b => Math.round(b.getBoundingClientRect().width)") == 40
        assert button.evaluate("b => getComputedStyle(b).cursor") != "progress"
    assert (
        buttons.nth(1).evaluate("b => getComputedStyle(b, '::before').borderTopStyle") == "dotted"
    )
    card.close()

    custom = page.context.new_page()
    custom.set_content(
        "<style>.fancy button,.fancy button:hover{box-shadow:0 2px 3px black}"
        ".replay-button{width:48px;height:48px;background:rgb(10,20,30);"
        "border-radius:12px}.replay-button svg{width:32px;height:32px}"
        ".replay-button svg circle{fill:rgb(1,2,3)}</style>"
        f'<main id="qa" class="fancy">{ready}</main>'
    )
    custom.add_style_tag(path=assets / "card-pitch.css")
    button = custom.locator("#qa button.atk-audio")
    assert button.evaluate("b => Math.round(b.getBoundingClientRect().width)") == 48
    assert button.evaluate("b => Math.round(b.getBoundingClientRect().height)") == 48
    assert button.evaluate("b => getComputedStyle(b).backgroundColor") == "rgb(10, 20, 30)"
    assert button.evaluate("b => getComputedStyle(b).borderRadius") == "12px"
    assert button.evaluate("b => getComputedStyle(b.querySelector('svg')).width") == "32px"
    assert (
        button.evaluate("b => getComputedStyle(b.querySelector('svg circle')).fill")
        == "rgb(1, 2, 3)"
    )
    expect(button).to_have_css("box-shadow", "none")
    button.hover()
    expect(button).to_have_css("box-shadow", "none")
    custom.add_style_tag(content=".vocab-front .audio-row .replay-button svg{display:block}")
    custom.evaluate("() => {window.commands = []; window.pycmd = value => commands.push(value)}")
    custom.add_script_tag(path=assets / "card-pitch.js")
    custom.locator("#qa").evaluate(
        """(qa, states) => {
            qa.className = 'vocab-front';
            const row = document.createElement('div');
            row.className = 'audio-row';
            row.innerHTML = qa.innerHTML + states;
            qa.replaceChildren(row);
        }""",
        waiting + generated + playing + error,
    )
    for index in range(5):
        current = button.nth(index)
        expect(current.locator("svg")).to_have_count(int(index == 0))
        assert current.evaluate("b => getComputedStyle(b,'::before').content !== 'none'") == (
            index != 0
        )
    custom.locator(".audio-row").evaluate("row => {row.innerHTML = row.innerHTML}")
    button.first.locator("svg").click()
    key = button.first.get_attribute("data-atk-audio")
    assert custom.evaluate("window.commands") == [f"atk-audio:{key}"]
    show = card_audio.Show(None, True, SimpleNamespace(eval=custom.evaluate), [replay])
    for state in ("playing", "ready", "error", "waiting", "generating", "ready"):
        show.update(replay, state)
        expect(button.first.locator("svg.playImage")).to_have_count(int(state == "ready"))
        assert button.first.evaluate("b => getComputedStyle(b,'::before').content !== 'none'") == (
            state != "ready"
        )
    show.update(replay, "cancelled")
    expect(custom.locator(f'[data-atk-audio="{key}"]')).to_be_hidden()
    custom.close()


def test_speech_profiles(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-ready"
    page.locator('[data-section="speech"]').click()
    page.locator('.speech [role="switch"]').click()
    page.locator('[data-audio-tab="profiles"]').click()

    def edit(action: str, name: str) -> None:
        page.locator(f'[data-profile="{action}"]').click()
        page.locator("[data-profile-name]").fill(name)
        page.locator("[data-profile-submit]").click()

    edit("spNew", "A")
    page.locator('[data-field="voice"]').select_option(index=1)
    edit("spCopy", "B")
    page.locator('[data-audio-tab="settings"]').click()
    word_assignment = page.locator('[data-field="word_profile"]')
    sentence_assignment = page.locator('[data-field="sentence_profile"]')
    word_assignment.select_option(label="A")
    sentence_assignment.select_option(label="B")
    page.locator('[data-audio-tab="profiles"]').click()
    edit("spRename", "C")
    page.locator('[data-section="appearance"]').click()
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Настройки сохранены")
    audio = transport.config.audio
    assert not audio.enabled
    assert transport.config.pitch_accent.enabled
    assert audio.word_profile == "C"
    assert audio.sentence_profile == "B"
    assert audio.profile("word").style_id == 7
    page.reload()
    page.locator('[data-section="speech"]').click()
    expect(word_assignment).to_have_value("C")
    page.locator('[data-audio-tab="profiles"]').click()
    page.locator('[data-profile="delete"]').click()
    page.get_by_role("alertdialog").get_by_role("button", name="Удалить").click()
    page.locator('[data-audio-tab="settings"]').click()
    expect(sentence_assignment.locator("option:checked")).to_have_text("Не назначен")
    assert transport.config.audio.sentence_profile == "B"
    page.get_by_role("button", name="Отменить правки").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Отменить правки").click()
    expect(sentence_assignment).to_have_value("B")
    page.locator('[data-audio-tab="profiles"]').click()
    page.get_by_role("spinbutton", name="Порог, точное значение").fill("-20")
    page.locator("[data-listen]").click()
    expect(page.locator(".speech svg line").first).to_be_attached()
    page.get_by_role("button", name="Исходная запись", exact=True).click()
    expect(page.locator(".speech")).to_contain_text("-24,0 LUFS")
    expect(page.locator('[data-track="source"]')).to_have_attribute("aria-pressed", "true")
    page.get_by_role("spinbutton", name="Порог, точное значение").fill("-19")
    expect(page.locator(".speech")).to_contain_text("Нужна повторная обработка")
    page.get_by_role("spinbutton", name="Порог, точное значение").fill("-20")
    expect(page.locator(".speech")).to_contain_text("Запись актуальна")
    page.get_by_role("spinbutton", name="Скорость речи, точное значение").fill("1.2")
    expect(page.locator(".speech")).to_contain_text("Запись устарела")
    expect(page.locator(".speech")).to_contain_text("Нужен новый синтез")
    page.evaluate("""() => {
        const send = window.ankiToolkitTransport;
        window.ankiToolkitTransport = (request, receive) => {
            if (request.args.operation !== 'preview') return send(request, receive);
            send(request, reply => { window.finishPreview = () => receive(reply); });
        };
    }""")
    page.locator("[data-listen]").click()
    page.wait_for_function("() => !!window.finishPreview")
    page.locator("[data-profile-select]").select_option(label="C")
    page.evaluate("window.finishPreview()")
    ready_frame(page)
    expect(page.locator("[data-wave] svg")).to_have_count(0)
    expect(page.locator("[data-listen]")).to_have_attribute("data-state", "idle")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    compressor = transport.config.audio.profile("sentence").compressor
    assert compressor is not None
    assert compressor.threshold == pytest.approx(0.1)


def test_speech_profile_copy_and_rename_keep_source(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-ready"
    page.set_viewport_size({"width": 1100, "height": 760})
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="profiles"]').click()

    def submit(action: str, name: str) -> None:
        page.locator(f'[data-profile="{action}"]').click()
        page.locator("[data-profile-name]").fill(name)
        page.locator("[data-profile-submit]").click()

    submit("spNew", "A")
    speed = page.get_by_role("spinbutton", name="Скорость речи, точное значение")
    speed.fill("1.2")
    submit("spCopy", "B")
    page.locator("[data-profile-select]").select_option("A")
    speed.fill("1.4")
    page.locator("[data-profile-select]").select_option("B")
    submit("spRename", "C")
    page.locator("[data-profile-select]").select_option("A")
    page.locator('[data-profile="spRename"]').click()
    page.locator("[data-profile-select]").select_option("C")
    page.locator("[data-profile-name]").fill("D")
    page.locator("[data-profile-submit]").click()
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    profiles = transport.config.audio.profiles
    assert profiles is not None
    assert profiles["C"].speed == pytest.approx(1.2)
    assert profiles["D"].speed == pytest.approx(1.4)
    assert "A" not in profiles
    assert "B" not in profiles


def test_speech_discover_does_not_overwrite_manual_path(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-ready"
    page.locator('[data-section="speech"]').click()
    page.locator("[data-configure]").click()
    path = page.locator("#engine-path")
    path.fill("/manual/start.exe")
    page.evaluate("""() => {
        const send = window.ankiToolkitTransport;
        window.ankiToolkitTransport = (request, receive) => {
            if (request.args.operation !== 'discover') return send(request, receive);
            window.finishDiscover = () => receive({
                ok: true, value: {details: {executable: '/auto/found.exe'}}
            });
        };
    }""")
    page.get_by_role("button", name="Найти автоматически").click()
    page.wait_for_function("() => !!window.finishDiscover")
    path.fill("/manual/changed.exe")
    page.evaluate("window.finishDiscover()")
    find = page.get_by_role("button", name="Найти автоматически")
    expect(find).to_be_enabled()
    expect(path).to_have_value("/manual/changed.exe")


def test_speech_engine_server_change_reloads_catalog(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-catalog"
    page.set_viewport_size({"width": 1100, "height": 760})
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="models"]').click()
    expect(page.locator("[data-model]")).to_have_count(2)
    page.locator('[data-audio-tab="settings"]').click()
    page.locator("[data-configure]").click()
    page.get_by_label("Подключение").select_option("api")
    page.get_by_label("Адрес сервера").fill("https://voice.example.org")
    page.locator('[data-audio-tab="cache"]').click()
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    transport.inputs["scenario"] = "speech-empty"
    page.locator('[data-audio-tab="models"]').click()
    expect(page.locator("[data-model]")).to_have_count(0)
    expect(page.locator(".speech")).to_contain_text("Нет установленных моделей")


def test_speech_server_change_closes_stale_confirmation(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-catalog"
    page.set_viewport_size({"width": 1100, "height": 760})
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="settings"]').click()
    page.locator("[data-configure]").click()
    page.get_by_label("Подключение").select_option("api")
    page.get_by_label("Адрес сервера").fill("https://voice.example.org")
    page.locator('[data-audio-tab="models"]').click()
    expect(page.locator("[data-model]")).to_have_count(2)
    other = page.locator(f'[data-model="{_VOICE_OTHER}"]')
    other.locator("summary").click()
    page.evaluate("""() => {
        const send = window.ankiToolkitTransport;
        window.speechDeleted = false;
        window.releaseSave = null;
        window.ankiToolkitTransport = (request, receive) => {
            if (request.action === 'audio' && request.args.operation === 'delete')
                window.speechDeleted = true;
            if (request.action !== 'saveConfig') return send(request, receive);
            window.releaseSave = () => send(request, receive);
        };
    }""")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    page.wait_for_function("() => !!window.releaseSave")
    other.locator("[data-delete]").click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_be_visible()
    page.evaluate("window.releaseSave()")
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    expect(dialog).to_have_count(0)
    assert not page.evaluate("window.speechDeleted")


def test_speech_add_failure_allows_rechecking_metadata(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-rejected"
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="models"]').click()
    page.locator("[data-add]").click()
    form = page.locator("[data-install]")
    form.locator("input").fill("voice")
    form.get_by_role("button", name="Проверить").click()
    expect(form).to_contain_text("テスト音声")
    form.get_by_role("button", name="Установить").click()
    dialog = page.get_by_role("alertdialog")
    dialog.get_by_role("button", name="Установить").click()
    expect(page.get_by_role("alert")).to_contain_text("Не удалось установить голосовую модель")
    expect(page.get_by_role("alert")).to_contain_text("SHA-256")
    expect(dialog).to_have_count(0)
    expect(form.get_by_role("button", name="Проверить")).to_be_visible()
    expect(form.locator("input")).to_have_value("voice")


def test_speech_unresponsive_engine_can_be_stopped(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-unresponsive"
    page.locator('[data-section="speech"]').click()
    expect(page.get_by_role("button", name="Остановить")).to_be_visible()
    expect(page.get_by_role("button", name="Перезапустить")).to_be_visible()
    expect(page.get_by_role("button", name="Запустить", exact=True)).to_have_count(0)


def test_speech_self_contained_error_does_not_repeat_operation_context(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-stopped"
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-ready]")
    detail = "Не удалось запустить движок на GPU. Выберите CPU или проверьте драйверы."
    page.evaluate(
        """(detail) => {
        const send = window.ankiToolkitTransport;
        window.ankiToolkitTransport = (request, receive) => {
            if (request.action === 'audio' && request.args.operation === 'start') {
                receive({ok: false, error: {kind: 'audio.gpu_unavailable', message: detail}});
                return;
            }
            return send(request, receive);
        };
    }""",
        detail,
    )
    page.locator('[data-section="speech"]').click()
    page.get_by_role("button", name="Запустить", exact=True).click()
    expect(page.get_by_role("alert")).to_have_text(detail)


def test_speech_selection_and_response(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-ready"
    page.set_viewport_size({"width": 1100, "height": 760})
    page.locator('[data-section="speech"]').click()
    tabs = page.locator("[data-audio-tab]")
    expect(tabs).to_have_count(4)
    for tab in tabs.all():
        tab.focus()
        tab.press("Enter")
        expect(tab).to_be_focused()
        expect(tab).to_have_attribute("aria-pressed", "true")
        tab.hover()
        expect(tab).to_have_css("box-shadow", re.compile("inset"))
        expect(tab).to_have_css("outline-style", "solid")
    page.locator('[data-audio-tab="profiles"]').click()
    page.locator('[data-profile="spNew"]').click()
    page.locator("[data-profile-name]").fill("音声")
    page.locator("[data-profile-submit]").click()
    page.locator('[data-effects="synth"] details summary').click()
    source_rate = page.locator('[data-effects="synth"] [data-field="source_rate"]')
    rate = page.locator('[data-effects="output"] [data-field="rate"]')
    source_rate.select_option("44100")
    rate.select_option("44100")
    expect(source_rate).to_have_value("44100")
    expect(rate).to_have_value("44100")
    bands = page.locator("[data-band-row]")
    if bands.count() == 0:
        page.get_by_role("switch", name="Эквалайзер").click()
        if bands.count() == 0:
            page.get_by_role("button", name="Добавить полосу").click()
    while bands.count() > 1:
        page.locator(f'[data-band-row="{bands.count()}"]').get_by_role("button").click()
    expect(bands).to_have_count(1)
    band = page.locator('[data-band-row="1"]')
    band.locator('[data-band="hz"]').fill("650")
    band.locator('[data-band="db"]').fill("12")
    band.locator('[data-band="q"]').fill("0.9")
    curve = page.locator("[data-eq-curve]")
    points = curve.evaluate("p => Array.from(p.points, v => [v.x,v.y])")
    # В центре одиночного фильтра усиление равно заданному, независимо от Q.
    x, y = min(points, key=lambda pair: pair[1])
    assert x == pytest.approx(100 * math.log(650 / 20, 1000))
    assert y == pytest.approx(0, abs=1e-5)
    band.locator('[data-band="hz"]').fill("1000")
    expect(curve).not_to_have_attribute("points", "")
    peak = curve.evaluate("p => Array.from(p.points).reduce((a,b) => a.y < b.y ? a : b).x")
    assert peak == pytest.approx(100 * math.log(1000 / 20, 1000))
    band.locator('[data-band="hz"]').fill("650")
    assert graph_db(curve, 400) == pytest.approx(eq_gain_db([(650, 12, 0.9)], 44100, 400), abs=0.05)
    band.locator('[data-band="q"]').fill("30")
    assert graph_db(curve, 400) == pytest.approx(eq_gain_db([(650, 12, 30)], 44100, 400), abs=0.05)
    assert graph_db(curve, 650) == pytest.approx(12, abs=0.05)
    page.get_by_role("button", name="Добавить полосу").click()
    expect(page.locator("[data-band-row]")).to_have_count(2)
    page.get_by_role("switch", name="Эквалайзер").click()
    expect(curve).to_have_count(0)


def test_bulk_audio_plans_and_confirmation(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-bulk-scan"

    def requests(operation: str) -> list[dict[str, object]]:
        return [item for item in transport.bulk_requests if item["operation"] == operation]

    def text(key: str, **values: object) -> str:
        return localized(key, "ru").format(**values)

    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="cache"]').click()
    generate = page.locator("[data-generate]")
    expect(generate).to_be_disabled()
    page.locator("[data-bulk-scan]").click()
    expect(generate).to_be_enabled()
    scans = requests("scan")
    assert len(scans) == 1
    assert (scans[0]["deck"], scans[0]["mode"]) == ("", "all")
    assert scans[0]["replace"] is False
    page.locator("[data-bulk] select").first.select_option("7")
    page.locator("[data-bulk] select").nth(1).select_option("word")
    expect(generate).to_be_disabled()
    page.locator("[data-bulk-scan]").click()
    generate.click()
    expect(page.locator("[data-bulk-summary]")).to_contain_text(
        text("bulkDone", ready=83, generated=34, source=3, errors=0, left=0)
    )
    scans = requests("scan")
    generated = requests("generate")
    assert len(scans) == 2
    assert len(generated) == 1
    assert (scans[1]["deck"], scans[1]["mode"]) == ("7", "word")
    assert (generated[0]["deck"], generated[0]["mode"]) == ("7", "word")
    assert generated[0]["replace"] is False
    assert generated[0]["token"] == scans[-1]["result_token"]
    page.locator("[data-setup]").click()
    export = page.locator("[data-export]")
    expect(export.locator("select")).to_have_value("")
    expect(export.locator("input")).not_to_be_checked()
    export.locator("select").select_option("8")
    page.locator("[data-copy]").click()
    expect(export).to_contain_text(text("bulkUnused"))
    assert not requests("export")
    export.locator("input").check()
    expect(page.locator("[data-export-summary]")).to_have_count(0)
    page.locator("[data-copy]").click()
    expect(export).to_contain_text(text("bulkLinks", notes=72))
    expect(export).to_contain_text(text("bulkUnsafe", ambiguous=4))
    assert not requests("export")
    export.get_by_role("button", name=text("cancel")).click()
    expect(export.locator("input")).to_have_count(0)
    assert not requests("export")
    page.locator("[data-setup]").click()
    export.locator("select").select_option("8")
    export.locator("input").check()
    page.locator("[data-copy]").click()
    expect(export).to_contain_text(text("bulkLinks", notes=72))
    assert not requests("export")
    previews = requests("preview")
    assert (previews[-1]["deck"], previews[-1]["mode"]) == ("8", "all")
    page.locator("[data-copy]").click()
    expect(export).to_contain_text(text("bulkCopied", copied=0, files=83, changed=0))
    exported = requests("export")
    assert len(exported) == 1
    assert (exported[0]["deck"], exported[0]["mode"]) == ("8", "all")
    assert exported[0]["replace"] is True
    assert exported[0]["token"] == previews[-1]["result_token"]
    assert (generated[0]["deck"], generated[0]["mode"]) == ("7", "word")


def test_bulk_audio_incomplete_preview_can_be_retried(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-bulk-plan-error"

    def requests(operation: str) -> list[dict[str, object]]:
        return [item for item in transport.bulk_requests if item["operation"] == operation]

    def text(key: str, **values: object) -> str:
        return localized(key, "ru").format(**values)

    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="cache"]').click()
    page.locator("[data-setup]").click()
    export = page.locator("[data-export]")
    export.locator("input").check()
    page.locator("[data-copy]").click()
    expect(export).to_contain_text(text("bulkFiles", files=50, existing=0, missing=37))
    expect(export).to_contain_text("Недостаточно места на диске.")
    expect(export).not_to_contain_text("Будет изменено заметок")
    expect(export).not_to_contain_text("Пропущено замен")
    copy = page.locator("[data-copy]")
    expect(copy).to_be_enabled()
    expect(copy).to_have_text(text("bulkCopy"))
    assert not requests("export")
    transport.inputs["scenario"] = "speech-bulk-scan"
    copy.click()
    expect(export).to_contain_text(text("bulkLinks", notes=72))
    expect(export).to_contain_text(text("bulkUnsafe", ambiguous=4))
    expect(copy).to_have_text(text("confirm"))
    assert len(requests("preview")) == 2
    assert not requests("export")
    copy.click()
    expect(export).to_contain_text(text("bulkCopied", copied=0, files=83, changed=0))
    assert len(requests("export")) == 1


def test_speech_model_and_cache_actions(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-catalog"
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="models"]').click()
    expect(page.locator("[data-model]")).to_have_count(2)
    other = page.locator(f'[data-model="{_VOICE_OTHER}"]')
    expect(other).to_contain_text("Не загружена в память")
    page.locator("[data-add]").click()
    form = page.locator("[data-install]")
    form.locator("select").select_option("https")
    form.locator("input").fill("https://example.org/voice.aivmx")
    form.get_by_role("button", name="Установить").click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_contain_text("UUID")
    dialog.get_by_role("button", name="Отмена").click()
    form.get_by_role("button", name="Отмена").click()
    expect(form).to_have_count(0)
    other.locator("summary").click()
    other.locator("[data-delete]").click()
    expect(dialog).to_contain_text("Удалить голосовую модель?")
    expect(dialog).not_to_contain_text("В профилях")
    dialog.get_by_role("button", name="Отмена").click()
    page.locator('[data-audio-tab="cache"]').click()
    expect(page.locator(".speech")).to_contain_text("72 записи")
    cache_limit = page.locator('[data-field="cache_mib"]')
    cache_limit.fill("64")
    expect(page.locator("[data-prune]")).to_be_disabled()
    page.locator("[data-clear]").click()
    expect(dialog).to_contain_text("Используемые файлы сохранятся")
    dialog.get_by_role("button", name="Очистить").click()
    expect(page.locator(".speech")).to_contain_text("Использовано 0 МиБ из 512 МиБ")
    expect(cache_limit).to_have_value("64")


def test_speech_preview_volume(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-ready"
    page.set_viewport_size({"width": 1100, "height": 760})
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="profiles"]').click()
    page.locator('[data-profile="spNew"]').click()
    page.locator("[data-profile-name]").fill("A")
    page.locator("[data-profile-submit]").click()
    page.locator('[data-field="voice"]').select_option(index=1)
    volume = page.get_by_role("spinbutton", name="Громкость предпрослушивания, точное значение")
    expect(volume).to_have_value("50")
    slider = page.get_by_role("slider", name="Громкость предпрослушивания")
    slider.focus()
    slider.press("ArrowRight")
    expect(volume).to_have_value("51")
    volume.fill("50")
    page.evaluate("""() => {
        const original = AudioContext.prototype.createGain;
        AudioContext.prototype.createGain = function() {
            const node = original.call(this);
            (window.gains ??= []).push(node);
            return node;
        };
    }""")
    volume.fill("25")
    page.locator("[data-listen]").click()
    page.wait_for_function(
        "() => window.gains?.length && Math.abs(window.gains[0].gain.value - 0.25) < 1e-6"
    )
    volume.fill("80")
    page.wait_for_function("() => Math.abs(window.gains[0].gain.value - 0.8) < 1e-6")
    assert page.evaluate("localStorage.getItem('anki-toolkit:preview-volume')") == "0.8"
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-ready]")
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="profiles"]').click()
    expect(volume).to_have_value("80")
    page.evaluate("localStorage.setItem('anki-toolkit:preview-volume', '2')")
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-ready]")
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="profiles"]').click()
    expect(volume).to_have_value("100")


def test_speech_preview_stale_warning_and_first_screen_metrics(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-ready"
    page.set_viewport_size({"width": 1100, "height": 760})
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="profiles"]').click()
    page.locator('[data-profile="spNew"]').click()
    page.locator("[data-profile-name]").fill("例")
    page.locator("[data-profile-submit]").click()
    page.locator('[data-field="voice"]').select_option(index=1)
    listen = page.locator("[data-listen]")
    listen.click()
    status = page.locator(".speech [role=status]")
    expect(status).to_have_text("Запись актуальна")
    metrics = page.locator("[data-metrics]")
    expect(metrics).to_be_in_viewport(ratio=1)
    assert page.locator("main").evaluate("main => main.scrollTop") == 0
    text = page.get_by_label("Текст для проверки")
    text.fill("おはよう")
    expect(status).to_contain_text("Нужен новый синтез")
    expect(listen).to_be_enabled()
    page.locator('[data-track="source"]').click()
    expect(status).to_contain_text("Запись устарела")
    page.get_by_role("button", name="Создать заново").click()
    expect(status).to_have_text("Запись актуальна")
    page.locator('[data-band="db"]').first.fill("3")
    expect(status).to_contain_text("Нужна повторная обработка")
    page.set_viewport_size({"width": 430, "height": 390})
    status.scroll_into_view_if_needed()
    expect(status).to_be_in_viewport(ratio=1)
    assert_window_width(ChromiumSurface(page))


def open_speech_config(
    page: Page,
    transport: Transport,
    audio: dict,
    scenario: str = "speech-ready",
) -> None:
    transport.inputs["scenario"] = scenario
    transport.config = Config.from_mapping({"audio": audio})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-ready]")
    page.locator('[data-section="speech"]').click()


def test_new_profile_is_independent_until_confirmed(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    page.set_viewport_size({"width": 1100, "height": 760})
    open_speech_config(
        page,
        transport,
        {"profiles": {"А": {"style_id": 7, "speed": 1.4}}, "word_profile": "А"},
    )
    page.locator('[data-audio-tab="profiles"]').click()
    new = page.locator('[data-profile="spNew"]')
    name = page.locator("[data-profile-name]")
    submit = page.locator("[data-profile-submit]")
    speed = page.get_by_role("spinbutton", name="Скорость речи, точное значение")
    voice = page.locator('[data-field="voice"]')
    save = page.get_by_role("button", name="Сохранить", exact=True)
    new.click()
    expect(page.locator("[data-profile-select]")).to_have_count(0)
    expect(new).to_have_count(0)
    page.set_viewport_size({"width": 430, "height": 390})
    assert submit.evaluate(
        "b => b.offsetTop === b.form.querySelector('button[type=button]').offsetTop"
    )
    page.set_viewport_size({"width": 1100, "height": 760})
    expect(speed).to_have_value("1")
    expect(voice).to_have_value("")
    expect(submit).to_be_disabled()
    name.fill(" А ")
    expect(submit).to_be_disabled()
    speed.fill("1.2")
    voice.select_option(_VOICE)
    expect(save).to_have_count(0)
    page.locator('[data-section="appearance"]').click()
    page.locator("[data-confirm-cancel]").click()
    expect(speed).to_have_value("1.2")
    page.evaluate("window.dispatchEvent(new Event('anki-toolkit:closeRequested'))")
    page.locator("[data-confirm-cancel]").click()
    expect(speed).to_have_value("1.2")
    page.locator(".speech form button[type=button]").click()
    expect(speed).to_have_value("1.4")
    speed.fill("1.3")
    new.click()
    expect(save).to_be_disabled()
    expect(speed).to_have_value("1")
    expect(voice).to_have_value("")
    name.fill(" Б ")
    voice.select_option(_VOICE)
    speed.fill("0.8")
    page.get_by_role("spinbutton", name="Порог, точное значение").fill("-19")
    page.locator('[data-field="format"]').select_option("wav")
    page.locator("[data-listen]").click()
    expect(page.locator("[data-wave] svg")).to_be_visible()
    submit.click()
    expect(page.locator("[data-profile-select]")).to_have_value("Б")
    expect(page.locator("[data-listen]")).to_be_enabled()
    page.locator('[data-audio-tab="settings"]').click()
    page.locator('[data-field="sentence_profile"]').select_option("Б")
    save.click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    audio = transport.config.audio
    first, second = audio.profile("word"), audio.profile("sentence")
    assert first.speed == 1.3
    assert first.model is None
    assert second.speed == 0.8
    assert second.model == _VOICE
    assert second.style_id == 7
    assert second.format == "wav"
    assert first.compressor is not None
    assert second.compressor is not None
    assert first.compressor.threshold != second.compressor.threshold
    page.reload()
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="profiles"]').click()
    page.locator("[data-profile-select]").select_option("Б")
    expect(speed).to_have_value("0.8")
    expect(voice).to_have_value(_VOICE)
    new.click()
    name.fill("В")
    page.locator('[data-audio-tab="settings"]').click()
    page.locator("[data-confirm-confirm]").click()
    expect(page.locator('[data-field="sentence_profile"]')).to_have_value("Б")
    page.locator('[data-audio-tab="profiles"]').click()
    expect(name).to_have_count(0)
    expect(save).to_have_count(0)


def test_speech_style_only_profile_resolves_voice(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {"profiles": {"old": {"style_id": 7}}, "word_profile": "old"},
    )
    page.locator('[data-audio-tab="profiles"]').click()
    expect(page.locator('[data-field="voice"]')).to_have_value(_VOICE)
    expect(page.locator('[data-field="style"]')).to_have_value("7")
    expect(page.locator("[data-listen]")).to_be_enabled()
    expect(page.locator(".speech")).not_to_contain_text("Недоступно")
    page.locator('[data-audio-tab="settings"]').click()
    page.get_by_role("switch", name="Динамическая озвучка").click()
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    assert transport.config.audio.profile("word").model is None
    assert transport.config.audio.profile("word").style_id == 7


def test_speech_style_only_profile_is_listed_in_delete_warning(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {"profiles": {"old": {"style_id": 7}}, "word_profile": "old"},
    )
    page.locator('[data-audio-tab="models"]').click()
    model = page.locator(f'[data-model="{_VOICE}"]')
    expect(model).to_contain_text("В профилях")
    expect(model).to_contain_text("old")
    model.locator("summary").click()
    model.locator("[data-delete]").click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_contain_text("old")
    expect(dialog).to_contain_text("Слова и словосочетания")


def test_speech_catalog_preview_uses_first_unambiguous_style(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {}, scenario="speech-mixed")
    page.locator('[data-audio-tab="models"]').click()
    model = page.locator(f'[data-model="{_VOICE}"]')
    model.get_by_role("button", name="Прослушать").click()
    expect(model.locator("[data-listen]")).to_be_enabled()
    page.evaluate("""() => {
        const send = window.ankiToolkitTransport;
        window.previewProfiles = [];
        window.ankiToolkitTransport = (request, receive) => {
            if (request.action === 'audio' && request.args.operation === 'preview')
                window.previewProfiles.push(request.args.profile);
            return send(request, receive);
        };
    }""")
    model.locator("[data-listen]").click()
    expect(page.locator("[data-wave] svg")).to_be_visible()
    assert page.evaluate("window.previewProfiles[0]?.style_id") == 8


def test_speech_ambiguous_style_disables_preview_but_keeps_dependency(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {
            "profiles": {"old": {"style_id": 7, "model": _VOICE}},
            "word_profile": "old",
        },
        scenario="speech-ambiguous",
    )
    page.locator('[data-audio-tab="profiles"]').click()
    expect(page.locator("[data-voice-warning]")).to_contain_text("неоднозначен")
    expect(page.locator("[data-listen]")).to_be_disabled()
    page.locator('[data-audio-tab="models"]').click()
    model = page.locator(f'[data-model="{_VOICE}"]')
    expect(model).to_contain_text("В профилях")
    expect(model).to_contain_text("old")
    model.get_by_role("button", name="Прослушать").click()
    expect(model.locator("[data-voice-warning]")).to_contain_text("неоднозначен")
    expect(model.locator("[data-listen]")).to_have_count(0)


def test_speech_profile_restore_keeps_selected_voice(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {
            "profiles": {"old": {"style_id": 7, "model": _VOICE, "speed": 1.5}},
            "word_profile": "old",
        },
    )
    page.locator('[data-audio-tab="profiles"]').click()
    speed = page.get_by_role("spinbutton", name="Скорость речи, точное значение")
    expect(speed).to_have_value("1.5")
    page.locator('[data-profile="spRestore"]').click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_contain_text("Голос сохранится")
    dialog.get_by_role("button", name="Восстановить параметры").click()
    expect(speed).to_have_value("1")
    expect(page.locator('[data-field="voice"]')).to_have_value(_VOICE)
    expect(page.locator('[data-field="style"]')).to_have_value("7")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    restored = transport.config.audio.profile("word")
    assert restored.speed == 1
    assert restored.model == _VOICE
    assert restored.style_id == 7


def test_speech_required_numeric_fields_block_save(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {})
    page.locator("[data-configure]").click()
    port = page.locator('[data-field="port"]')
    port.fill("10102")
    save = page.get_by_role("button", name="Сохранить", exact=True)
    expect(save).to_be_enabled()
    port.fill("")
    expect(save).to_be_disabled()
    expect(port).to_have_attribute("aria-invalid", "true")
    expect(port).to_have_css("height", "35px")
    expect(port).not_to_have_css("border-top-color", "rgba(0, 0, 0, 0)")
    expect(page.locator("footer [role=alert]")).to_have_text("Проверьте настройки озвучки")
    port.fill("10102.5")
    expect(save).to_be_disabled()
    port.fill("10102")
    expect(save).to_be_enabled()
    expect(port).to_have_attribute("aria-invalid", "false")
    expect(page.locator("footer [role=alert]")).to_have_count(0)
    page.locator('[data-audio-tab="cache"]').click()
    limit = page.locator('[data-field="cache_mib"]')
    limit.fill("")
    expect(save).to_be_disabled()
    limit.fill("64.5")
    expect(save).to_be_disabled()
    limit.fill("64")
    expect(save).to_be_enabled()


def test_display_validation_has_its_own_footer_reason(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {})
    page.locator("[data-configure]").click()
    port = page.locator('[data-field="port"]')
    port.fill("")
    expect(page.locator("footer [role=alert]")).to_have_text("Проверьте настройки озвучки")
    port.fill("10101")
    page.locator('[data-section="appearance"]').click()
    color = page.get_by_label("HEX: Высокий тон", exact=True)
    color.fill("#12")
    expect(page.get_by_role("button", name="Сохранить", exact=True)).to_be_disabled()
    expect(page.locator("footer [role=alert]")).to_have_text("Проверьте настройки оформления")


def test_speech_empty_profile_field_blocks_save(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {"profiles": {"old": {"style_id": 7, "model": _VOICE}}},
    )
    page.locator('[data-audio-tab="profiles"]').click()
    page.locator('[data-band="db"]').first.fill("")
    expect(page.get_by_role("button", name="Сохранить", exact=True)).to_be_disabled()


def test_speech_refresh_forces_new_preview(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {"profiles": {"old": {"style_id": 7, "model": _VOICE}}},
    )
    page.locator('[data-audio-tab="profiles"]').click()
    text = page.locator("[data-sample-text]")
    expect(text).to_have_value("さくら{桜}")
    page.locator("[data-sample-mode]").select_option("sentence")
    expect(text).to_have_value("桜が咲きました。")
    page.locator("[data-sample-mode]").select_option("word")
    page.evaluate("""() => {
        const send = window.ankiToolkitTransport;
        window.previewForces = [];
        window.ankiToolkitTransport = (request, receive) => {
            if (request.action === 'audio' && request.args.operation === 'preview')
                window.previewForces.push(request.args.force);
            return send(request, receive);
        };
    }""")
    listen = page.locator("[data-listen]")
    listen.click()
    page.wait_for_function("() => window.previewForces?.length === 1")
    expect(listen).to_have_attribute("data-state", "idle")
    page.get_by_role("button", name="Создать заново").click()
    page.wait_for_function("() => window.previewForces?.length === 2")
    expect(listen).to_have_attribute("data-state", "idle")
    assert page.evaluate("window.previewForces") == [False, True]


def test_speech_preview_error_keeps_problem_text(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {"profiles": {"old": {"style_id": 7, "model": _VOICE}}},
        scenario="speech-failed",
    )
    page.locator('[data-audio-tab="profiles"]').click()
    text = page.locator("[data-sample-text]")
    text.fill("もうすこし{もう少し}")
    page.locator("[data-listen]").click()
    expect(page.locator("[data-notice][role=alert]")).to_contain_text(
        "Не удалось подготовить запись"
    )
    expect(text).to_have_value("もうすこし{もう少し}")


def test_speech_number_controls_have_single_frame_and_show_error(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {"profiles": {"old": {"style_id": 7, "model": _VOICE}}})
    page.locator('[data-audio-tab="profiles"]').click()
    speed = page.get_by_role("spinbutton", name="Скорость речи, точное значение")
    label = speed.locator("xpath=ancestor::label[contains(@class,'number-control')]")
    expect(label).to_have_count(1)
    assert label.evaluate("e => getComputedStyle(e).borderTopWidth") == "1px"
    assert speed.evaluate("e => getComputedStyle(e).borderTopWidth") == "0px"
    before = label.evaluate("e => getComputedStyle(e).borderTopColor")
    speed.fill("999")
    expect(speed).to_have_attribute("aria-invalid", "true")
    expect(label).not_to_have_css("border-top-color", before)
    expect(page.locator("#audio-speed-input-error")).to_be_visible()


def test_saved_notice_is_fixed_auto_hides_and_ignores_stale_timer(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {})
    page.locator(".speech .notice.toast").wait_for(state="hidden")
    page.clock.install()
    page.locator("[data-configure]").click()
    heading = page.locator(".content h1").first
    box = heading.bounding_box()
    assert box is not None
    top = box["y"]
    page.locator('[data-field="port"]').fill("10102")
    save = page.get_by_role("button", name="Сохранить", exact=True)
    save.click()
    toast = page.locator("main .content > .notice.toast[role=status]")
    expect(toast).to_have_text("Настройки сохранены.")
    expect(toast).to_have_css("position", "fixed")
    page.evaluate("document.querySelector('main').scrollTop = 0")
    moved = heading.bounding_box()
    assert moved is not None
    assert abs(moved["y"] - top) <= 1
    page.clock.fast_forward(2500)
    expect(toast).to_have_count(1)
    page.locator('[data-field="port"]').fill("10103")
    save.click()
    expect(toast).to_have_text("Настройки сохранены.")
    page.clock.fast_forward(1000)
    expect(toast).to_have_count(1)
    page.clock.fast_forward(2100)
    expect(toast).to_have_count(0)


def test_speech_hub_license_modal_actions(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {})
    page.locator('[data-audio-tab="models"]').click()
    page.locator("[data-add]").click()
    form = page.locator("[data-install]")
    form.locator("input").fill(_VOICE)
    form.locator("[data-install-check]").click()
    panel = form.locator("[data-license]")
    expect(panel).to_contain_text("Лицензия · CC0")
    expect(panel).not_to_contain_text("No Copyright")
    panel.locator("[data-license-terms]").click()
    dialog = page.get_by_role("alertdialog")
    text = dialog.locator("[data-license-text]")
    expect(text).to_contain_text("No Copyright")
    dialog.locator("[data-license-copy]").click()
    expect(dialog.locator("[data-license-note]")).to_have_text("Текст лицензии скопирован.")
    copied = transport.inputs["copiedText"]
    assert copied.startswith("CC0 1.0 Universal")
    dialog.locator("[data-license-save]").click()
    expect(dialog.locator("[data-license-note]")).to_have_text("Лицензия сохранена.")
    assert transport.inputs["savedText"] == ["テスト音声.txt", copied]
    dialog.locator("[data-license-source]").click()
    assert transport.inputs["openedUrl"] == f"https://hub.aivis-project.com/aivm-models/{_VOICE}"
    dialog.get_by_role("button", name="Закрыть", exact=True).click()
    expect(dialog).to_have_count(0)
    transport.inputs["scenario"] = "speech-license-url"
    form.locator("input").fill("voice-2")
    form.locator("[data-install-check]").click()
    expect(form.locator("[data-license-url]")).to_be_visible()
    form.locator("[data-license-url]").click()
    assert transport.inputs["openedUrl"] == "https://example.org/license"


def test_speech_model_license_summary_and_modal(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {"profiles": {"old": {"style_id": 7, "model": _VOICE}}})
    page.locator('[data-audio-tab="models"]').click()
    card = page.locator(f'[data-model="{_VOICE}"]')
    card.locator("summary").click()
    expect(card).to_contain_text("CC-BY-4.0")
    expect(card.locator("[data-model-license]")).to_have_count(0)
    card.locator("[data-model-source]").click()
    assert transport.inputs["openedUrl"] == f"https://hub.aivis-project.com/aivm-models/{_VOICE}"
    open_speech_config(
        page,
        transport,
        {"profiles": {"old": {"style_id": 7, "model": _VOICE}}},
        scenario="speech-long-license",
    )
    page.locator('[data-audio-tab="models"]').click()
    card.locator("summary").click()
    expect(card).to_contain_text("Пользовательская лицензия")
    expect(card).not_to_contain_text("Attribution is required")
    card.locator("[data-model-license]").click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog.locator("[data-license-text]")).to_contain_text("Attribution is required")
    dialog.get_by_role("button", name="Закрыть", exact=True).click()
    expect(dialog).to_have_count(0)


def test_speech_late_hub_result_is_ignored_after_connection_change(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(page, transport, {})
    page.locator('[data-audio-tab="models"]').click()
    page.locator("[data-add]").click()
    form = page.locator("[data-install]")
    form.locator("input").fill("voice")
    page.evaluate("""() => {
        const send = window.ankiToolkitTransport;
        window.finishHub = null;
        window.ankiToolkitTransport = (request, receive) => {
            if (request.action === 'audio' && request.args.operation === 'hub') {
                send(request, reply => { window.finishHub = () => receive(reply); });
                return;
            }
            return send(request, receive);
        };
    }""")
    form.get_by_role("button", name="Проверить").click()
    page.wait_for_function("() => !!window.finishHub")
    page.locator('[data-audio-tab="settings"]').click()
    page.locator("[data-configure]").click()
    page.locator('[data-field="port"]').fill("10102")
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    assert transport.config.audio.port == 10102
    page.evaluate("window.finishHub()")
    page.locator(".speech [role=status]").wait_for(state="hidden")
    page.locator('[data-audio-tab="models"]').click()
    expect(page.locator("[data-license]")).to_have_count(0)
    expect(form.get_by_role("button", name="Проверить")).to_be_visible()
    expect(form.get_by_role("button", name="Установить")).to_have_count(0)


@pytest.mark.parametrize("state", ["ready", "stopped", "missing"])
def test_speech_support_clears_missing_flag(
    visual_page: tuple[Page, Transport],
    state: str,
) -> None:
    page, transport = visual_page
    transport.inputs["scenario"] = "speech-ready"
    engines = {
        "ready": _status_value(
            {
                "state": "ready",
                "restart_required": False,
                "devices": {"cpu": True, "cuda": False},
                "version": "1.0.0",
                "device": "cpu",
                "endpoint": "http://127.0.0.1:10101",
                "pid": 4242,
                "executable": "C:/Program Files/AivisSpeech/run.exe",
                "port": 10101,
                "threads": 4,
            }
        ),
        "stopped": _status_value(
            {
                "state": "stopped",
                "version": "1.0.0",
                "executable": "C:/Program Files/AivisSpeech/run.exe",
                "installation": "managed",
            }
        ),
        "missing": _status_value({"state": "missing"}),
    }
    page.evaluate(
        """({state, engines}) => {
        const send = window.ankiToolkitTransport;
        window.audioCalls = [];
        window.ankiToolkitTransport = (request, receive) => {
            if (request.action === 'audio') {
                window.audioCalls.push(request.args.operation);
                if (request.args.operation === 'status' && !window.psutilReady) {
                    receive({ok: false, error: {
                        kind: 'audio.psutil', message: 'Требуется psutil'
                    }});
                    return;
                }
                if (request.args.operation === 'support') {
                    window.psutilReady = true;
                    receive({ok: true, value: {
                        engine: engines[state],
                        missing: [],
                    }});
                    return;
                }
            }
            return send(request, receive);
        };
    }""",
        {"state": state, "engines": engines},
    )
    page.locator('[data-section="speech"]').click()
    install = page.get_by_role("button", name="Установить psutil")
    expect(install).to_be_visible()
    install.click()
    expect(page.get_by_role("button", name="Установить psutil")).to_have_count(0)
    if state == "ready":
        expect(page.locator("[data-engine]")).to_contain_text("Готов")
    elif state == "stopped":
        expect(page.get_by_role("button", name="Запустить", exact=True)).to_be_enabled()
    else:
        expect(page.get_by_role("button", name="Установить", exact=True)).to_be_enabled()
    calls = page.evaluate("window.audioCalls")
    assert calls.count("status") == 1
    assert calls.count("support") == 1


def test_speech_long_valid_endpoint_saves_and_invalid_is_rejected(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    open_speech_config(
        page,
        transport,
        {"endpoint": "https://voice.example.org"},
        scenario="speech-external-long",
    )
    page.locator("[data-configure]").click()
    endpoint = page.locator('[data-field="endpoint"]')
    endpoint.fill(_VOICE_ENDPOINT_LONG)
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.locator("main")).to_contain_text("Настройки сохранены")
    assert transport.config.audio.endpoint == _VOICE_ENDPOINT_LONG
    endpoint.fill(_VOICE_ENDPOINT_INVALID)
    save = page.get_by_role("button", name="Сохранить", exact=True)
    expect(save).to_be_disabled()
    expect(endpoint).to_have_attribute("aria-invalid", "true")
    assert transport.config.audio.endpoint == _VOICE_ENDPOINT_LONG
    for address in (
        "http://[::ffff:127.0.0.1]:10101",
        "http://[0:0:0:0:0:0:0:1]:10101",
    ):
        endpoint.fill(address)
        expect(save).to_be_enabled()
    endpoint.fill("http://127.evil.example")
    expect(save).to_be_disabled()
    endpoint.fill("https://127.evil.example")
    expect(save).to_be_enabled()


def test_profile_delete_confirmation_keeps_description_visible_for_long_name(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    name = "Очень длинное имя профиля " * 12
    transport.inputs["scenario"] = "speech-ready"
    transport.config = Config.from_mapping(
        {"audio": {"profiles": {name: {"style_id": 7, "model": _VOICE}}}}
    )
    page.set_viewport_size({"width": 430, "height": 390})
    page.reload(wait_until="domcontentloaded")
    page.wait_for_selector("[data-ready]")
    page.locator('[data-section="speech"]').click()
    page.locator('[data-audio-tab="profiles"]').click()
    page.locator('[data-profile="delete"]').click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_be_visible()
    title = dialog.locator("[data-confirm-title]")
    body = dialog.locator("[data-confirm-body]")
    title_box = title.bounding_box()
    body_box = body.bounding_box()
    assert title_box is not None
    assert body_box is not None
    assert title_box["height"] <= 390 * 0.3 + 1
    assert body_box["height"] > 20
    expect(dialog).to_contain_text("Назначения этого профиля будут сняты")
    assert dialog.get_by_role("button", name="Удалить").is_visible()


def test_configuration_crud_and_appearance(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    page.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:theme', {detail: true}))")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    preview = page.get_by_test_id("appearance-preview")
    expect(preview.locator(".atk-contour-line path")).to_have_count(1)
    page.get_by_role("switch", name="Тональный акцент").click()
    expect(preview.locator(".atk-contour-line")).to_have_count(0)
    expect(preview.locator(".atk-contour-mora").first).to_be_visible()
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


PREVIEW = '[data-testid="appearance-preview"] .atk-contour'


def delay_bridge(page: Page, action: str) -> None:
    page.evaluate(
        """action => {
          const send = window.ankiToolkitTransport;
          window.heldRequests = [];
          window.ankiToolkitTransport = (request, receive) => {
            if (request.action === action) {
              window.heldRequests.push({
                request,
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


def test_removing_last_entry_refreshes_reopened_words_and_personal_preview(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.model.service.save_user_entry("客", "きゃく", (1,))
    nav = page.get_by_role("navigation")
    words = nav.get_by_role("button", name="Мои слова")
    appearance = nav.get_by_role("button", name="Оформление")
    analysis = nav.get_by_role("button", name="Проверка слов")
    preview = page.get_by_test_id("appearance-preview")
    choose(ChromiumSurface(page), "Пример предпросмотра", "Из моих слов")
    expect(preview.get_by_role("img")).to_be_visible()
    numeric(ChromiumSurface(page), "width", "4.125")
    analysis.click()
    page.locator("label[data-mode=raw]").click()
    query = page.locator("#analysis-input")
    query.fill("きゃく{客}")
    page.get_by_role("button", name="Проверить").click()
    result = page.get_by_test_id("analysis-result")
    expect(result).to_have_attribute("data-status", "found")
    words.click()
    page.get_by_label("Поиск по написанию или чтению").fill("客")
    page.get_by_role("button", name="Действия: 客 — きゃく").click()
    page.get_by_role("menuitem", name="Удалить запись…").click()
    delay_bridge(page, "removeEntry")
    page.get_by_role("button", name="Удалить", exact=True).click()
    appearance.click()
    words.click()
    expect(page.get_by_test_id("word-count")).to_have_text("Найдено 1 из 1")
    page.evaluate("window.heldRequests[0].run()")
    expect(page.get_by_text("Ваш словарь пока пуст.")).to_be_visible()
    expect(page.get_by_label("Поиск по написанию или чтению")).to_have_value("客")
    appearance.click()
    expect(preview).to_contain_text("пока нет записей")
    expect(page.get_by_label("Толщина, точное значение")).to_have_value("4.125")
    analysis.click()
    expect(query).to_have_value("きゃく{客}")
    expect(result).to_have_attribute("data-status", "dictionary_unavailable")
    expect(page.locator(".analysis-results .atk-contour-line")).to_have_count(0)


@pytest.mark.parametrize(
    ("view", "late"),
    [
        ("analysis", "success"),
        ("analysis", "error"),
        ("analysis", "cleared"),
        ("analysis", "editor"),
        ("preview", "success"),
        ("preview", "changed"),
    ],
)
def test_priority_change_refreshes_only_the_submitted_query(
    visual_page: tuple[Page, Transport], tmp_path: Path, view: str, late: str
) -> None:
    page, transport = visual_page
    service = transport.model.service
    for source, position in (("local-first", 1), ("local-second", 0)):
        file = archive(
            tmp_path / f"{source}.zip", dictionary_index("1", title=source), [pitch(position)]
        )
        service.import_archive(file, source_id=source)
    service.priority(("local-first", "local-second"))
    nav = page.get_by_role("navigation")
    nav.get_by_role("button", name="Словари").click()
    page.get_by_text("Приоритет источников", exact=True).click()
    delay_bridge(page, "priority")
    page.get_by_role("button", name="Выше: local-second").click()
    page.evaluate("() => { window.releasePriority = window.heldRequests[0].run; }")
    if view == "analysis":
        nav.get_by_role("button", name="Проверка слов").click()
        page.locator("label[data-mode=raw]").click()
        field = page.locator("#analysis-input")
        submit = page.get_by_role("button", name="Проверить")
        panel = page.locator(".analysis-results")
    else:
        nav.get_by_role("button", name="Оформление").click()
        choose(ChromiumSurface(page), "Пример предпросмотра", "Свой запрос")
        numeric(ChromiumSurface(page), "width", "4.125")
        field = page.get_by_label("Запрос для предпросмотра")
        submit = page.get_by_role("button", name="Показать")
        panel = page.get_by_test_id("appearance-preview")
    query = "もんく{文句}"
    field.fill(query)
    submit.click()
    contour = panel.get_by_role("img")
    expect(contour).to_have_attribute("aria-label", re.compile("Тоны мор: H L L"))
    old = transport.send({"action": "analyze", "args": {"query": query}})
    if late == "editor":
        delay_bridge(page, "existing")
        page.get_by_role("button", name="Добавить в мои слова").click()
        page.evaluate("() => { window.releaseEditor = window.heldRequests[0].run; }")
    delay_bridge(page, "analyze")
    if late != "editor":
        submit.click()
    if late == "cleared":
        page.get_by_role("button", name="Очистить").click()
    if late == "changed":
        field.fill("まゆげ{眉毛}")
    page.evaluate("window.releasePriority()")
    expect(page.get_by_text("Изменения применены.")).to_be_visible()
    if late in ("success", "error", "editor"):
        index = 0 if late == "editor" else 1
        page.wait_for_function(f"window.heldRequests.length === {index + 1}", timeout=3000)
        expect(contour).to_have_count(0)
        page.evaluate("(index) => window.heldRequests[index].run()", index)
        expect(contour).to_have_attribute("aria-label", re.compile("Тоны мор: L H H"))
    else:
        ready_frame(page)
        assert page.evaluate("window.heldRequests.length") == 1
    value = (
        {"ok": False, "error": {"kind": "storage", "message": "Старый ответ анализа."}}
        if late == "error"
        else old
    )
    if late == "editor":
        page.evaluate("window.releaseEditor()")
        expect(page.get_by_role("button", name="Сохранить запись")).to_have_count(0)
    else:
        page.evaluate("reply => window.heldRequests[0].receive(reply)", value)
    ready_frame(page)
    expect(page.get_by_text("Старый ответ анализа.")).to_have_count(0)
    if late == "cleared":
        expect(field).to_have_value("")
        expect(contour).to_have_count(0)
    elif late == "changed":
        expect(field).to_have_value("まゆげ{眉毛}")
        expect(contour).to_have_count(0)
    else:
        expect(field).to_have_value(query)
        expect(contour).to_have_attribute("aria-label", re.compile("Тоны мор: L H H"))
    if view == "preview":
        expect(page.get_by_label("Толщина, точное значение")).to_have_value("4.125")


def test_saving_from_analysis_refreshes_once_and_respects_a_new_query(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    service = transport.model.service
    service.save_user_entry("客", "きゃく", ("HL",))
    service.save_user_entry("眉毛", "まゆげ", ("HLL",))
    nav = page.get_by_role("navigation")
    analysis = nav.get_by_role("button", name="Проверка слов")
    analysis.click()
    field = page.get_by_label("Написание", exact=True)
    field.fill("客")
    page.get_by_role("button", name="Проверить").click()
    page.get_by_role("button", name="Изменить мой вариант").click()
    page.get_by_role("button", name="1. きゃ — низкий").click()
    delay_bridge(page, "analyze")
    page.get_by_role("button", name="Сохранить запись").click()
    expect(field).to_have_value("客")
    expect(page.get_by_test_id("analysis-result")).to_have_count(0)
    assert page.evaluate("window.heldRequests.map(item => item.request.args.query)") == ["{客}"]
    # Повторное открытие раздела использует уже отправленный запрос.
    nav.get_by_role("button", name="Мои слова").click()
    analysis.click()
    assert page.evaluate("window.heldRequests.length") == 1
    page.evaluate("window.heldRequests[0].run()")
    contour = page.locator(".analysis-results").get_by_role("img")
    expect(contour).to_have_attribute("aria-label", re.compile("Тоны мор: L L"))

    page.get_by_role("button", name="Изменить мой вариант").click()
    page.get_by_role("button", name="2. く — высокий").click()
    page.get_by_role("button", name="Сохранить запись").click()
    expect(field).to_have_value("客")
    field.fill("眉毛")
    page.get_by_role("button", name="Проверить").click()
    assert page.evaluate("window.heldRequests.map(item => item.request.args.query)") == [
        "{客}",
        "{客}",
        "{眉毛}",
    ]
    page.evaluate("window.heldRequests[2].run()")
    page.evaluate("window.heldRequests[1].run()")
    expect(contour).to_have_attribute("aria-label", re.compile("まゆげ. Тоны мор: H L L"))


def test_sources_ignore_an_older_snapshot_after_reload(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    service = transport.model.service
    service.save_user_entry("客", "きゃく", (1,))
    old = transport.model.sources()
    nav = page.get_by_role("navigation")
    dictionaries = nav.get_by_role("button", name="Словари")
    delay_bridge(page, "sources")
    dictionaries.click()
    service.remove("user")
    nav.get_by_role("button", name="Мои слова").click()
    dictionaries.click()
    page.evaluate("window.heldRequests[1].run()")
    expect(page.get_by_text("Словари ещё не установлены.", exact=False)).to_be_visible()
    page.evaluate("old => window.heldRequests[0].receive({ok: true, value: old})", old)
    expect(page.get_by_text("Пользовательский словарь")).to_have_count(0)


def test_confirmed_replacement_wins_over_preflight_and_old_check(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    page, transport = visual_page
    jmdict = jmdict_file(tmp_path / "source.gz")
    transport.model.service.import_archive(jmdict)
    page.get_by_role("navigation").get_by_role("button", name="Словари").click()
    row = page.locator(".source-row").filter(has_text="JMdict")
    actions = row.get_by_role("button", name="Действия: JMdict")
    options = page.get_by_role("menuitem", name="Проверить обновления")
    check = {
        "source_id": "jmdict",
        "status": "unknown",
        "external_revision": "2026-01-01",
        "error": {"kind": "conflict", "message": "Та же дата, но другой SHA-256."},
    }

    def replace() -> None:
        actions.click()
        page.get_by_role("menuitem", name="Заменить ту же ревизию…").click()
        page.get_by_role("alertdialog").get_by_role("button", name="Заменить").click()

    delay_bridge(page, "update")
    replace()
    page.evaluate(
        "check => window.heldRequests[0].receive({ok: true, value: {check, result: null}})", check
    )
    expect(row).to_contain_text(check["error"]["message"])  # type: ignore[index]
    page.evaluate("""() => {
      const send = window.ankiToolkitTransport;
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'check') window.oldCheck = receive;
        else send(request, receive);
      };
    }""")
    actions.click()
    options.click()
    expect(row).to_contain_text("Проверяем обновления…")
    replace()
    assert page.evaluate("window.heldRequests[1].request.args.replace === true")
    page.evaluate(
        "check => window.heldRequests[1].receive({ok: true, value: {check, result: {}}})", check
    )
    expect(page.get_by_text("Словарь обновлён.")).to_be_visible()
    page.evaluate("check => window.oldCheck({ok: true, value: [check]})", check)
    expect(row).not_to_contain_text("Та же дата, но другой SHA-256.")
    expect(row).not_to_contain_text("Проверяем обновления…")


def test_failed_corpus_replacement_reloads_sources(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    page, transport = visual_page
    corpus = tmp_path / "jpn.tsv"
    corpus.write_text("1\tjpn\t雪が降る。\n", encoding="utf8")
    transport.model.service.import_archive(corpus, source_id="tatoeba-jpn")
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Словари").click()
    page.evaluate("""() => {
      const send = window.ankiToolkitTransport;
      window.sourceCalls = 0;
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'sources') window.sourceCalls++;
        return send(request, receive);
      };
    }""")
    row = page.locator(".source-row").filter(has_text="Tatoeba 日本語")
    row.get_by_role("button", name="Действия: Tatoeba 日本語").click()
    page.get_by_role("menuitem", name="Скачать и установить").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Скачать и установить").click()
    page.wait_for_function("window.sourceCalls >= 1")
    expect(page.get_by_text("Истекло время загрузки.")).to_be_visible()


def test_failed_install_keeps_primary_error_when_sources_fail(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    page, transport = visual_page
    corpus = tmp_path / "jpn.tsv"
    corpus.write_text("1\tjpn\t雪が降る。\n", encoding="utf8")
    transport.model.service.import_archive(corpus, source_id="tatoeba-jpn")
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Словари").click()
    page.evaluate("""() => {
      const send = window.ankiToolkitTransport;
      let failed = false;
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'install') failed = true;
        if (request.action === 'sources' && failed) {
          receive({ok: false, error: {kind: 'unexpected', message: 'Источники недоступны'}});
          return;
        }
        return send(request, receive);
      };
    }""")
    row = page.locator(".source-row").filter(has_text="Tatoeba 日本語")
    row.get_by_role("button", name="Действия: Tatoeba 日本語").click()
    page.get_by_role("menuitem", name="Скачать и установить").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Скачать и установить").click()
    expect(page.get_by_text("Истекло время загрузки.")).to_be_visible()
    expect(page.get_by_text("Источники недоступны")).to_have_count(0)


def test_late_automatic_claim_does_not_start_a_check(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    page, transport = visual_page
    jmdict = jmdict_file(tmp_path / "source.gz")
    transport.model.service.import_archive(jmdict)
    page.evaluate("""() => {
      const send = window.ankiToolkitTransport;
      window.claims = [];
      window.checks = 0;
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'sources') send(request, reply => {
          reply.value.sources.find(source => source.id === 'jmdict').channel = 'edrdg';
          receive(reply);
        });
        else if (request.action === 'claimCheck') window.claims.push(receive);
        else {
          if (request.action === 'check') window.checks++;
          send(request, receive);
        }
      };
    }""")
    nav = page.get_by_role("navigation")
    dictionaries = nav.get_by_role("button", name="Словари")
    dictionaries.click()
    page.wait_for_function("window.claims.length === 1")
    nav.get_by_role("button", name="Мои слова").click()
    dictionaries.click()
    page.wait_for_function("window.claims.length === 2")
    page.evaluate("window.claims[1]({ok: true, value: false})")
    page.evaluate("window.claims[0]({ok: true, value: true})")
    assert page.evaluate("window.checks") == 0


def test_import_progress_units(visual_page: tuple[Page, Transport]) -> None:
    page, _ = visual_page
    delay_bridge(page, "import")
    page.get_by_role("navigation").get_by_role("button", name="Словари").click()
    page.get_by_role("button", name="Импортировать файл…").click()
    cases = [
        (1, "records", "запись"),
        (2, "records", "записи"),
        (11, "records", "записей"),
        (21, "records", "запись"),
        # Формы байтов заданы независимо от реализации общего механизма единиц.
        (1, "bytes", "байт"),
        (2, "bytes", "байта"),
        (5, "bytes", "байт"),
        (11, "bytes", "байт"),
        (21, "bytes", "байт"),
        (22, "bytes", "байта"),
        (1024, "bytes", "байта"),
    ]
    for total, unit, expected in cases:
        page.evaluate(
            """({total, unit}) => window.dispatchEvent(new CustomEvent('anki-toolkit:progress', {
          detail: {id: window.heldRequests[0].request.id, phase: 'import',
                   unit, completed: 1, total}
        }))""",
            {"total": total, "unit": unit},
        )
        expect(page.locator(".operation small")).to_have_text(
            f"1 / {total:,}".replace(",", "\u00a0") + f" {expected}"
        )


def test_import_waits_for_matching_decision_and_late_reply(
    visual_page: tuple[Page, Transport],
) -> None:
    page, _ = visual_page
    page.clock.install()
    delay_bridge(page, "import")
    page.get_by_role("navigation").get_by_role("button", name="Словари").click()
    page.get_by_role("button", name="Импортировать файл…").click()
    page.evaluate("""() => {
      const request = window.heldRequests[0].request;
      window.dispatchEvent(new CustomEvent('anki-toolkit:confirmImport', {
        detail: {id: request.id + 1, source: 'устаревший'}
      }));
    }""")
    expect(page.get_by_role("alertdialog")).to_have_count(0)
    page.evaluate("""() => {
      const send = window.ankiToolkitTransport;
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'importDecision') window.importDecision = request.args;
        send(request, receive);
      };
      window.dispatchEvent(new CustomEvent('anki-toolkit:confirmImport', {
        detail: {id: window.heldRequests[0].request.id, source: 'существующий'}
      }));
    }""")
    expect(page.get_by_role("alertdialog")).to_contain_text("существующий")
    page.clock.fast_forward(601_000)
    expect(page.get_by_role("alertdialog")).to_contain_text("существующий")
    page.get_by_role("button", name="Заменить", exact=True).click()
    expect(page.get_by_role("alertdialog")).to_have_count(0)
    assert page.evaluate("""window.importDecision.confirmed &&
        window.importDecision.id === window.heldRequests[0].request.id""")
    page.evaluate("window.heldRequests[0].receive({ok: true, value: {installation: {}}})")
    expect(page.get_by_text("Словарь импортирован.")).to_be_visible()


@pytest.mark.parametrize("operation", ["entries", "entry", "removeEntry"])
def test_words_failure_retries_the_right_operation(
    visual_page: tuple[Page, Transport], operation: str
) -> None:
    page, transport = visual_page
    saved = transport.model.service.save_user_entry("客", "きゃく", (1,))
    if operation == "entries":
        delay_bridge(page, operation)
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    if operation != "entries":
        page.get_by_test_id("word-count").wait_for()
        delay_bridge(page, operation)
        if operation == "entry":
            page.get_by_role("button", name="Изменить 客 — きゃく").click()
        else:
            page.get_by_role("button", name="Действия: 客 — きゃく").click()
            page.get_by_role("menuitem", name="Удалить запись…").click()
            page.get_by_role("button", name="Удалить", exact=True).click()
    page.wait_for_function("window.heldRequests.length === 1")
    page.evaluate("""window.heldRequests[0].receive({
      ok: false, error: {kind: 'test', message: 'Временный отказ.'}
    })""")
    alert = page.get_by_role("alert")
    expect(alert).to_contain_text("Временный отказ.")
    labels = {
        "entries": "Обновить список",
        "entry": "Повторить открытие",
        "removeEntry": "Повторить удаление…",
    }
    alert.get_by_role("button", name=labels[operation]).click()
    if operation == "removeEntry":
        expect(page.get_by_role("alertdialog")).to_be_visible()
        assert transport.model.service.user_entries() == (saved,)
        page.get_by_role("button", name="Удалить", exact=True).click()
    page.wait_for_function("window.heldRequests.length === 2")
    page.evaluate("window.heldRequests[1].run()")
    if operation == "entries":
        expect(page.get_by_test_id("word-count")).to_have_text("Записей: 1")
    elif operation == "entry":
        expect(page.get_by_role("heading", name="Редактирование записи")).to_be_visible()
    else:
        expect(page.get_by_text("Ваш словарь пока пуст.")).to_be_visible()


def test_transport_distinguishes_used_real_and_synthetic_inputs(tmp_path: Path) -> None:
    words = tmp_path / "words.json"
    words.write_text(
        json.dumps([{"term": "語", "reading": "ご", "positions": [1], "source": "Проверка"}]),
        "utf-8",
    )
    kanjium = archive(tmp_path / "kanjium.zip", dictionary_index("1"), [pitch()])
    empty = Transport(tmp_path / "empty", {"empty": True, "words": tmp_path / "missing.json"})
    assert empty.data == "empty"
    assert not empty.input_hashes
    assert not empty.model.service.user_entries()
    synthetic = Transport(tmp_path / "synthetic", {})
    assert synthetic.data == "synthetic"
    assert synthetic.input_hashes == Transport(tmp_path / "repeat", {}).input_hashes
    mixed = Transport(tmp_path / "mixed", {"words": words})
    assert mixed.data == "mixed"
    assert mixed.origins == {"words": "real", "kanjium": "synthetic"}
    real = Transport(tmp_path / "real", {"words": words, "kanjium": kanjium})
    assert real.data == "real"
    assert set(real.origins.values()) == {"real"}
    assert real.input_hashes["words"] == mixed.input_hashes["words"]
    assert real.model.service.user_entries()[0].term == "語"


@pytest.mark.parametrize("status", ["invalid_input", "dictionary_error"])
def test_missing_accent_scenario_rejects_errors(
    visual_page: tuple[Page, Transport], status: str
) -> None:
    page, transport = visual_page
    transport.model.service.save_user_entry("来客", "らいきゃく", (1,))
    surface = ChromiumSurface(page)
    perform(surface, "analysis-missing", "light", "")
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.evaluate(
        """status => {
      const send = window.ankiToolkitTransport;
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'analyze') {
          receive({ok: true, value: {status, readings: [], candidates: [], diagnostic: null}});
        } else send(request, receive);
      };
    }""",
        status,
    )
    with pytest.raises(AssertionError, match=status):
        perform(surface, "analysis-missing", "light", "")


def test_exact_width_scenario_measures_painted_stroke(visual_page: tuple[Page, Transport]) -> None:
    page, _ = visual_page
    surface = ChromiumSurface(page)
    perform(surface, "appearance-edit", "light", "")
    page.add_style_tag(content=f"{PREVIEW} .atk-contour-line path {{ stroke-width: 4px }}")
    with pytest.raises(AssertionError, match=r"'paint': 4"):
        perform(surface, "appearance-edit", "light", "")
    expect(page.get_by_label("Толщина, точное значение")).to_have_value("4.125")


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


def test_escape_leaves_composition_and_local_layers_in_control(
    visual_page: tuple[Page, Transport],
) -> None:
    page, _ = visual_page
    numeric(ChromiumSurface(page), "width", "4.125")
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    search = page.get_by_label("Поиск по написанию или чтению")
    search.dispatch_event("compositionstart")
    search.dispatch_event(
        "keydown", {"key": "Escape", "isComposing": True, "bubbles": True, "cancelable": True}
    )
    expect(page.get_by_role("alertdialog")).to_have_count(0)
    search.dispatch_event("compositionend")
    search.press("Escape")
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_contain_text("Закрыть окно?")
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    expect(page.locator('button[aria-label="Тема оформления"]')).to_have_count(0)
    page.locator("nav button").first.click()
    examples = page.get_by_role("combobox", name="Пример предпросмотра")
    examples.click()
    expect(examples).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Escape")
    expect(examples).to_have_attribute("aria-expanded", "false")
    expect(dialog).to_have_count(0)


def test_rebuild_user_index_from_the_interface(
    visual_page: tuple[Page, Transport], tmp_path: Path
) -> None:
    page, transport = visual_page
    service = transport.model.service
    initial = service.save_user_entry("客", "きゃく", (1,))
    (tmp_path / "dict" / INDEX_NAME).unlink()
    page.get_by_role("navigation").get_by_role("button", name="Словари").click()
    row = page.locator(".source-row").filter(has_text="Пользовательский словарь")
    expect(row).to_contain_text("Индекс отсутствует")
    row.get_by_role("button", name="Восстановить").click()
    expect(row.locator("[data-state]")).to_have_attribute("data-state", "installed")
    row.get_by_role("button", name="Мои слова").click()
    page.get_by_role("button", name="Изменить 客 — きゃく").click()
    page.get_by_label("Написание").fill("来客")
    page.get_by_role("button", name="Сохранить запись").click()
    expect(page.get_by_text("Запись сохранена.")).to_be_visible()
    assert service.user_entries()[0].reading == initial.reading
    page.get_by_role("button", name="Действия: 来客 — きゃく").click()
    page.get_by_role("menuitem", name="Удалить запись…").click()
    page.get_by_role("button", name="Удалить", exact=True).click()
    expect(page.get_by_text("Ваш словарь пока пуст.")).to_be_visible()
    assert not service.user_entries()


def test_long_stored_entry_can_be_edited_and_removed_in_a_compact_window(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    page.set_viewport_size({"width": 430, "height": 390})
    service = transport.model.service
    entry = service.save_user_entry("客", "あ" * 1025, (0,))
    service.save_user_entry("語", "ご", (0,))
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    expect(page.get_by_test_id("word-count")).to_have_text("Записей: 2")
    scroller = page.locator("tbody tr").filter(has_text=entry.term).locator(".atk-contour")
    assert scroller.evaluate("(el) => el.scrollWidth > el.clientWidth")
    page.get_by_label("Поиск по написанию или чтению").fill(entry.reading)
    expect(page.get_by_test_id("word-count")).to_have_text("Найдено 1 из 2")
    page.get_by_role("button", name=f"Изменить {entry.term} — {entry.reading}").click()
    expect(page.get_by_label("Чтение")).to_have_value(entry.reading)
    page.get_by_label("Написание").fill("来客")
    page.get_by_role("button", name="Сохранить запись").click()
    expect(page.get_by_text("Запись сохранена.")).to_be_visible()
    page.locator('button[aria-label^="Действия: 来客"]').click()
    page.get_by_role("menuitem", name="Удалить запись…").click()
    dialog = page.get_by_role("alertdialog")
    text = dialog.locator("[data-confirm-body]")
    page.wait_for_function(
        """() => {
            const el = document.querySelector('[data-confirm-body]');
            return el && el.scrollHeight > el.clientHeight;
        }"""
    )
    expect(text).to_contain_text(entry.reading)
    expect(dialog.get_by_text("Прокрутите текст, чтобы прочитать его целиком.")).to_be_visible()
    text.focus()
    expect(text).to_be_focused()
    text.press("End")
    page.wait_for_function("""() => {
        const el = document.querySelector('[data-confirm-body]');
        return el.scrollHeight - el.clientHeight - el.scrollTop <= 1;
    }""")
    expect(dialog.get_by_role("heading")).to_be_in_viewport(ratio=1)
    for label in ("Отмена", "Удалить"):
        expect(dialog.get_by_role("button", name=label, exact=True)).to_be_in_viewport()
    assert_window_width(ChromiumSurface(page))
    dialog.get_by_role("button", name="Удалить", exact=True).focus()
    page.keyboard.press("Enter")
    expect(page.get_by_text("По этому запросу ничего не найдено.")).to_be_visible()


def test_small_light_contour_keeps_accessible_colors_and_dialog_focus(
    visual_page: tuple[Page, Transport],
) -> None:
    page, _ = visual_page
    page.emulate_media(reduced_motion="reduce")
    surface = ChromiumSurface(page)
    colors = ("#a23864", "#2759bd")
    page.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:theme', {detail: false}))")
    for label, color in zip(("Высокий тон", "Низкий тон"), colors, strict=True):
        page.get_by_role("button", name=f"{label}: {color}", exact=True).click()
    numeric(surface, "scale", "50")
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
    page.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:theme', {detail: true}))")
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
    unknown = contour_metrics(surface, "[data-variant] .atk-contour", "LHH")
    assert unknown["beyondWord"] == pytest.approx(0, abs=0.1)
    assert page.get_by_role("group", name="Вариант 1.", exact=False).count() == 1
    for label, line in (("Высокий", "высокий"), ("Низкий", "низкий")):
        page.get_by_role("button", name=label, exact=True).click()
        ready_frame(page)
        known = contour_metrics(surface, "[data-variant] .atk-contour", "LHH")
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
    normal = Image.open(BytesIO(contour.screenshot())).convert("RGB")
    for selector in (".atk-contour-line", ".atk-contour-row"):
        hidden = page.add_style_tag(content=f"{PREVIEW} {selector} {{ visibility: hidden }}")
        try:
            without = Image.open(BytesIO(contour.screenshot())).convert("RGB")
            assert ImageChops.difference(normal, without).getbbox(), f"Не отрисован {selector}"
        finally:
            hidden.evaluate("(sheet) => sheet.remove()")
    css = page.add_style_tag(
        content='[data-testid="appearance-preview"] { background: black } '
        f"{PREVIEW} {{ background: black }} "
        f"{PREVIEW} .atk-contour-row {{ color: white }} "
        f"{PREVIEW} .atk-contour-line path {{ stroke: white }} "
        f"{PREVIEW} .atk-contour-line {{ visibility: hidden }}"
    )
    text = Image.open(BytesIO(contour.screenshot())).convert("L")
    css.evaluate(
        "(sheet, selector) => sheet.textContent += "
        "' ' + selector + ' .atk-contour-line { visibility: visible } ' "
        "+ selector + ' .atk-contour-row { visibility: hidden }'",
        PREVIEW,
    )
    stroke = Image.open(BytesIO(contour.screenshot())).convert("L")
    css.evaluate("(sheet) => sheet.remove()")
    threshold = [0] * 32 + [255] * 224
    assert text.point(threshold).getbbox(), "Пустая маска текста"
    assert stroke.point(threshold).getbbox(), "Пустая маска линии"
    assert ImageChops.darker(text, stroke).point(threshold).getbbox() is None


def test_screen_geometry_and_independent_controls(visual_page: tuple[Page, Transport]) -> None:
    page, _ = visual_page
    surface = ChromiumSurface(page)

    def geometry(tones: str = "HLL") -> dict:
        ready_frame(page)
        return contour_metrics(surface, PREVIEW, tones)

    default = geometry()
    numeric(surface, "padding", "20")
    padding = geometry()
    assert padding["width"] == pytest.approx(default["width"])
    assert padding["bottom"] - padding["top"] == pytest.approx(
        default["bottom"] - default["top"] + 20, abs=0.1
    )
    numeric(surface, "padding", "10")
    numeric(surface, "radius", "0")
    assert geometry()["shape"] != default["shape"]
    numeric(surface, "radius", "6")
    numeric(surface, "width", "8")
    assert geometry()["paint"] == 8
    numeric(surface, "width", "0")
    expect(page.locator(PREVIEW).locator(".atk-contour-line")).to_have_count(0)
    expect(page.locator(PREVIEW).locator(".atk-contour-glyph").first).to_be_visible()
    numeric(surface, "width", "8")
    numeric(surface, "padding", "0")
    assert_ink_clear(page)
    hidden = page.add_style_tag(content=f"{PREVIEW} .atk-contour-line {{ visibility: hidden }}")
    try:
        with pytest.raises(AssertionError, match=r"Не отрисован \.atk-contour-line"):
            assert_ink_clear(page)
    finally:
        hidden.evaluate("(sheet) => sheet.remove()")
    numeric(surface, "scale", "50")
    assert geometry()["font"] == pytest.approx(default["font"] * 0.5)
    assert_ink_clear(page)
    numeric(surface, "scale", "150")
    assert geometry()["font"] == pytest.approx(default["font"] * 1.5)
    numeric(surface, "width", "2.5")
    numeric(surface, "scale", "100")
    numeric(surface, "padding", "10")
    choose(surface, "Пример предпросмотра", "星空")
    assert geometry("LHHH")["beyondWord"] == pytest.approx(0, abs=0.05)
    choose(surface, "Пример предпросмотра", "物理学")
    assert geometry("LHHLL")["beyondWord"] > 8

    # Сдвиг полотна не должен маскироваться совпадением локальных SVG-координат.
    mutant = page.add_style_tag(content=f"{PREVIEW} .atk-contour-line {{ left: -12px }}")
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
        page.locator(f"{selector} .atk-contour-line path").first.wait_for()
        ready_frame(page)
        return contour_metrics(surface, selector, "HLL")

    def all_surfaces() -> dict[str, dict]:
        preview = measure(PREVIEW)
        navigate("Мои слова")
        words = measure("tbody .atk-contour")
        page.get_by_role("button", name="Изменить 眉毛 — まゆげ").click()
        editor = measure("[data-variant] .atk-contour")
        page.get_by_role("button", name="Отмена", exact=True).click()
        navigate("Проверка слов")
        page.get_by_label("Написание", exact=True).fill("眉毛")
        page.get_by_role("button", name="Проверить").click()
        result = measure("[data-reading] .atk-contour")
        navigate("Оформление")
        return {"предпросмотр": preview, "слова": words, "редактор": editor, "проверка": result}

    numeric(surface, "radius", "0")
    default = all_surfaces()
    numeric(surface, "radius", "1.25")
    rounded = all_surfaces()
    assert all(not frame["turns"] for frame in default.values())
    assert all(len(frame["turns"]) == 2 and min(frame["turns"]) > 0.5 for frame in rounded.values())

    numeric(surface, "padding", "20")
    padded = all_surfaces()
    for name, frame in padded.items():
        original = rounded[name]
        assert frame["paint"] == original["paint"], name
        assert frame["stops"] == original["stops"], name
        assert frame["font"] == original["font"], name
        assert frame["bottom"] - frame["top"] == pytest.approx(
            original["bottom"] - original["top"] + 20, abs=0.1
        ), name

    custom_style(surface)
    custom = all_surfaces()
    for name, frame in custom.items():
        assert frame["stops"] == list(CUSTOM_COLORS), name
        assert frame["paint"] == 4, name
        assert len(frame["turns"]) == 2, name
        assert min(frame["turns"]) > 1.25, name
        assert frame["font"] == pytest.approx(default[name]["font"] * 1.25), name

    page.get_by_role("switch", name="Тональный акцент").click()
    expect(page.locator(f"{PREVIEW} .atk-contour-line")).to_have_count(0)
    navigate("Мои слова")
    expect(page.locator("tbody .atk-contour-glyph").first).to_be_visible()
    expect(page.locator("tbody .atk-contour-line")).to_have_count(0)
    page.get_by_role("button", name="Изменить 眉毛 — まゆげ").click()
    assert measure("[data-variant] .atk-contour")["stops"] == list(CUSTOM_COLORS)
    page.get_by_role("button", name="Отмена", exact=True).click()
    navigate("Проверка слов")
    assert measure("[data-reading] .atk-contour")["stops"] == list(CUSTOM_COLORS)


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


def test_defaults_preserve_audio_settings(visual_page: tuple[Page, Transport]) -> None:
    page, transport = visual_page
    audio = {
        "profiles": {"учебный": {"speed": 0.9}},
        "word_profile": "учебный",
        "endpoint": None,
        "executable": None,
        "port": 10202,
        "device": "cpu",
        "threads": 4,
        "timeout": 240,
    }
    mapping = transport.config.to_mapping()
    mapping["display"]["outline_width"] = 4
    transport.config = Config.from_mapping(mapping | {"audio": audio})
    expected_audio = transport.config.to_mapping()["audio"]
    page.reload()
    page.wait_for_selector("[data-ready]")
    page.get_by_role("button", name="По умолчанию").click()
    page.get_by_role("alertdialog").get_by_role("button", name="По умолчанию").click()
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Настройки сохранены")
    stored = transport.config.to_mapping()
    assert stored["audio"] == expected_audio
    assert stored["display"]["outline_width"] == 2.5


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
    numeric(surface, "scale", "300")
    page.locator('nav [aria-label="Мои слова"]').click()
    page.get_by_role("button", name="Добавить слово").first.click()
    page.get_by_label("Написание").fill("国際空港")
    page.get_by_label("Чтение").fill("こくさいくうこう")
    for index, (mora, tone) in enumerate(zip("こくさいくうこう", "LHHHHHLL", strict=True), 1):
        label = "высокий" if tone == "H" else "низкий"
        page.get_by_role("button", name=f"{index}. {mora} — {label}").click()
    page.get_by_role("button", name="Высокий", exact=True).click()
    ready_frame(page)
    contour = page.locator("[data-variant] .atk-contour")
    assert contour.evaluate("(el) => el.scrollWidth > el.clientWidth")
    expect(contour).to_have_attribute("tabindex", "0")
    metrics = contour_metrics(surface, "[data-variant] .atk-contour", "LHHHHHLL")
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


@pytest.mark.parametrize(
    ("language", "locale", "theme", "title", "pitch", "save", "error"),
    [
        (
            "ru_RU",
            "ru",
            "light",
            "Оформление",
            "Тональный акцент",
            "Сохранить",
            "Укажите запрос в формате",
        ),
        ("en_GB", "en", "dark", "Appearance", "Pitch Accent", "Save", "Use {spelling}"),
        ("zh_CN", "zh-Hans", "inherit", "外观", "音高重音", "保存", "请使用 {写法}"),
        ("zh_TW", "en", "light", "Appearance", "Pitch Accent", "Save", "Use {spelling}"),
    ],
)
def test_host_settings(
    browser: Browser,
    tmp_path: Path,
    language: str,
    locale: str,
    theme: str,
    title: str,
    pitch: str,
    save: str,
    error: str,
) -> None:
    transport = Transport(tmp_path / "dict", {"language": language, "dark": theme != "dark"})
    transport.config = Config.from_mapping({"appearance": {"theme": theme}})
    with browser.new_context(locale="de-DE") as context:
        provide_bundle(context, resources_dir() / "configuration", transport.send, language)
        page = context.new_page()
        page.goto(URL)
        expect(page.get_by_role("heading", name=title, exact=True)).to_be_visible()
        expect(page.locator("html")).to_have_attribute("lang", locale)
        expect(page.locator("html")).to_have_attribute(
            "data-theme", "light" if theme == "dark" else "dark"
        )
        expect(page.get_by_role("switch", name=pitch)).to_be_visible()
        expect(page.locator("header button")).to_have_count(0)
        surface = ChromiumSurface(page)
        perform(surface, "analysis", "inherit", "まゆげ{眉毛}")
        result = page.get_by_test_id("analysis-result")
        before = result.get_attribute("data-request")
        page.evaluate(
            "dark => window.dispatchEvent(new CustomEvent('anki-toolkit:theme', {detail: dark}))",
            theme == "dark",
        )
        expect(page.locator("html")).to_have_attribute(
            "data-theme", "dark" if theme == "dark" else "light"
        )
        assert before
        assert result.get_attribute("data-request") == before
        expect(page.locator("#analysis-input")).to_have_value("まゆげ{眉毛}")
        expect(page.locator("footer .discard-long")).to_have_count(0)
        analysis(surface, "語", "invalid_input", "raw")
        expect(result).to_contain_text(error)
        page.get_by_role("navigation").get_by_role("button", name=title).click()
        numeric(surface, "width", "4.125")
        page.get_by_role("button", name=save, exact=True).click()
        expect(page.locator("footer .discard-long")).to_have_count(0)
        assert transport.config.appearance.theme == theme
        assert transport.config.display.outline_width == 4.125


def test_theme_change_keeps_the_unsaved_draft_and_saved_state(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    surface = ChromiumSurface(page)
    draft = page.get_by_label("Толщина, точное значение")
    stored = transport.config.display.outline_width
    numeric(surface, "width", "4.125")
    expect(draft).to_have_value("4.125")
    dirty = page.get_by_text("Есть несохранённые настройки", exact=True)
    expect(dirty).to_be_visible()
    assert transport.config.display.outline_width == stored != 4.125
    background = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert contour_metrics(surface, PREVIEW, "HLL")["paint"] == pytest.approx(4.125)

    page.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:theme', {detail: true}))")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert page.evaluate("getComputedStyle(document.body).backgroundColor") != background
    expect(draft).to_have_value("4.125")
    expect(dirty).to_be_visible()
    expect(page.get_by_role("heading", name="Оформление", exact=True)).to_be_visible()
    assert transport.config.display.outline_width == stored
    assert contour_metrics(surface, PREVIEW, "HLL")["paint"] == pytest.approx(4.125)

    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("status")).to_contain_text("Настройки сохранены")
    expect(dirty).to_have_count(0)
    assert transport.config.display.outline_width == 4.125

    numeric(surface, "width", "6.5")
    page.get_by_role("button", name="Отменить правки").click()
    page.get_by_role("alertdialog").get_by_role("button", name="Отменить правки").click()
    expect(draft).to_have_value("4.125")
    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
    assert transport.config.display.outline_width == 4.125

    # Существенное несохранённое состояние редактора личного словаря.
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    page.get_by_role("button", name="Добавить слово").first.click()
    page.get_by_label("Написание").fill("客")
    page.get_by_label("Чтение").fill("きゃく")
    page.get_by_role("button", name="1. きゃ — высокий").click()
    page.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:theme', {detail: false}))")
    expect(page.locator("html")).to_have_attribute("data-theme", "light")
    expect(page.get_by_label("Написание")).to_have_value("客")
    expect(page.get_by_label("Чтение")).to_have_value("きゃく")
    page.get_by_role("button", name="2. く — низкий").click()
    page.get_by_role("button", name="Сохранить запись").click()
    expect(page.get_by_test_id("word-count")).to_have_text("Записей: 1")
    assert transport.model.service.user_entries()[0].positions == ("HL",)


@pytest.mark.parametrize(
    ("language", "locale"),
    [("ru_RU", "ru"), ("en_GB", "en"), ("zh_CN", "zh-Hans")],
)
def test_archive_size_unit_is_selected_independently(
    browser: Browser, tmp_path: Path, language: str, locale: str
) -> None:
    transport = Transport(tmp_path / "dict", {"language": language})
    sizes = {item.archive.size for item in transport.model.service.list()}
    with browser.new_context() as context:
        provide_bundle(context, resources_dir() / "configuration", transport.send, language)
        page = context.new_page()
        page.goto(URL)
        page.wait_for_selector("[data-ready]")
        perform(ChromiumSurface(page), "dictionaries", "light", "まゆげ{眉毛}")
        checked = set()
        for row in page.locator(".source-row").all():
            if not row.locator("dd.tabular-nums").count():
                continue
            row.locator(".source-details").evaluate("node => { node.open = true; }")
            text = row.locator("dd.tabular-nums").text_content() or ""
            exact, _, unit = text.partition("·")[2].strip().partition(" ")
            size = int(re.sub(r"\D", "", exact))
            assert unit == byte_unit(size, locale), (size, unit)
            checked.add(size)
        assert checked == sizes


def test_source_issue_keeps_the_machine_code_and_shows_a_description(
    visual_page: tuple[Page, Transport], monkeypatch: pytest.MonkeyPatch
) -> None:
    page, transport = visual_page
    original = transport.model.sources

    def sources() -> dict:
        data = original()
        data["sources"][0]["issue"] = "storage_corrupt"
        data["sources"][1]["issue"] = "unknown_code"
        return data

    monkeypatch.setattr(transport.model, "sources", sources)
    page.get_by_role("navigation").get_by_role("button", name="Словари").click()
    rows = page.locator(".source-row")
    expect(rows.first).to_be_visible()
    for index, expected in ((0, "Хранилище повреждено."), (1, "Неизвестен")):
        row = rows.nth(index)
        row.locator(".source-details").evaluate("node => { node.open = true; }")
        expect(row).to_contain_text(expected)
        assert "storage_corrupt" not in row.inner_text()
        assert "unknown_code" not in row.inner_text()
    # Машинное значение остаётся в ответе моста, а описание лежит рядом.
    reply = transport.send({"action": "sources", "args": {}})["value"]["sources"]
    assert [item["issue"] for item in reply[:2]] == ["storage_corrupt", "unknown_code"]
    assert [item["issueMessage"] for item in reply[:2]] == ["Хранилище повреждено.", "Неизвестен"]


def test_progress_scenario_keeps_install_available(tmp_path: Path) -> None:
    """Загрузка готовит собственный источник: реальные входы каталога не мешают."""
    kanjium = archive(tmp_path / "kanjium.zip", dictionary_index("1"), [pitch(0)])
    jmdict = jmdict_file(tmp_path / "jmdict.gz")
    inputs = {"kanjium": str(kanjium), "jmdict": str(jmdict)}
    shared = Transport(tmp_path / "shared", inputs)
    installed = shared.send({"action": "sources", "args": {}})["value"]["sources"]
    assert {item["id"]: item["state"] for item in installed}["jmdict"] == "installed"
    progress = scenario_transport(tmp_path / "progress", "progress", inputs, "ru_RU")
    assert progress is not None
    states = {
        item["id"]: item["state"]
        for item in progress.send({"action": "sources", "args": {}})["value"]["sources"]
    }
    assert states["kanjium"] == states["jmdict"] == "absent"
    assert progress.input_hashes == {}


@pytest.fixture(scope="module")
def components() -> str:
    node = shutil.which("node")
    assert node
    return subprocess.check_output(
        [
            node,
            "--input-type=module",
            "-e",
            """
        import { build } from 'vite';
        import { svelte } from '@sveltejs/vite-plugin-svelte';
        import path from 'node:path';
        const [result] = await build({
          define: { 'process.env.NODE_ENV': JSON.stringify('production') },
          configFile: false, logLevel: 'error', plugins: [svelte()],
          resolve: { dedupe: ['svelte'], alias: { $lib: path.resolve('src') + '/lib' } },
          build: {
            write: false,
            lib: { entry: '../tests/components.svelte.js', name: 'components', formats: ['iife'] },
          },
        });
        process.stdout.write(result.output[0].code);
        """,
        ],
        cwd=Path(__file__).resolve().parents[1] / "frontend",
        encoding="utf-8",
    )


@pytest.fixture
def component_page(browser: Browser, components: str) -> Iterator[Page]:
    with browser.new_context() as context:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.add_script_tag(content=components)
        assert not errors
        yield page
        page.evaluate("window.dispose?.()")
        assert not errors


def test_text_resolution(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('resolution')")
    save = page.locator("[data-save-decisions]")
    expect(save).to_be_disabled()
    expect(page.locator("[data-edit]")).to_have_count(2)
    expect(page.locator("[data-edit]").first).to_have_text("Open note")
    expect(page.locator("[data-resolution]")).not_to_contain_text("Context")
    page.locator("[data-edit]").first.click()
    assert page.evaluate("window.edited") == 1
    page.get_by_role("radio", name="colour").first.check()
    page.evaluate("window.blockFits = true")
    page.get_by_role("radio", name="color").first.click()
    expect(page.get_by_role("radio", name="color").first).not_to_be_checked()
    expect(page.get_by_role("radio", name="colour").first).to_be_checked()
    page.get_by_role("button", name="Skip", exact=True).last.click()
    expect(page.get_by_role("alert")).to_contain_text("Too many decisions")
    expect(page.locator("progress")).to_have_attribute("value", "1")
    page.evaluate("window.blockFits = false")
    page.get_by_role("button", name="Skip", exact=True).last.click()
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(page.locator("progress")).to_have_attribute("value", "2")
    save.click()
    panel = page.locator("[data-resolution]")
    expect(panel).to_contain_text("Ready to apply: 2")
    expect(panel).to_contain_text("To skip: 1")
    expect(panel).to_contain_text("Remaining in queue: 3")
    page.locator("[data-apply]").click()
    expect(page.get_by_role("alert")).to_be_visible()
    save.click()
    page.locator("[data-apply]").click()
    expect(save).to_be_disabled()
    assert page.evaluate("window.decisions") == [
        dict(id=1, action="choose", option="colour"),
        dict(id=2, action="skip"),
    ]


def test_resolution_focuses_loaded_cases(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('resolution', 50)")
    expect(page.locator("[data-case]")).to_have_count(2)
    expect(page.locator("[data-resolution] [tabindex='-1']")).to_be_focused()


def test_resolution_ignores_escape_while_loading(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('resolution', {holdLoad: true})")
    panel = page.locator("[data-resolution]")
    expect(panel).to_be_visible()
    cancel = page.get_by_role("button", name="Cancel", exact=True)
    expect(cancel).to_be_visible()
    expect(page.locator("[data-case]")).to_have_count(0)
    page.keyboard.press("Escape")
    expect(panel).to_be_visible()
    expect(cancel).to_be_visible()
    expect(page.locator("[data-case]")).to_have_count(0)
    page.evaluate("window.resolutionHold.load()")
    expect(page.locator("[data-case]")).to_have_count(2)
    expect(cancel).to_have_count(0)
    expect(page.locator("[data-resolution] [tabindex='-1']")).to_be_focused()


def test_resolution_ignores_escape_while_applying(component_page: Page) -> None:
    page = component_page
    page.evaluate("window.attempt = true")
    page.evaluate("components.show('resolution', {holdApply: true})")
    expect(page.locator("[data-case]")).to_have_count(2)
    page.get_by_role("radio", name="colour").first.check()
    page.locator("[data-save-decisions]").click()
    panel = page.locator("[data-resolution]")
    expect(panel).to_contain_text("Ready to apply: 1")
    page.locator("[data-apply]").click()
    cancel = page.get_by_role("button", name="Cancel", exact=True)
    expect(cancel).to_be_visible()
    page.keyboard.press("Escape")
    expect(panel).to_be_visible()
    expect(cancel).to_be_visible()
    assert page.evaluate("window.decisions") is None
    page.evaluate("window.resolutionHold.apply()")
    page.wait_for_function("window.decisions?.length === 1")
    expect(page.locator("[data-save-decisions]")).to_be_disabled()
    expect(cancel).to_have_count(0)
    expect(page.locator("[data-case]")).to_have_count(2)


def test_resolution_reloads_after_edit_and_discards_stale_draft(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('resolution', {staleAfterEdit: true})")
    expect(page.locator("[data-case]")).to_have_count(2)
    # Первичный фокус и обычный клик без редактирования не перезагружают очередь.
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.locator("[data-case='1'] input[type=radio]").first.check()
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    assert page.evaluate("window.loadCount") == 1
    expect(page.locator("[data-save-decisions]")).to_be_enabled()
    page.locator("[data-case='1'] [data-edit]").click()
    assert page.evaluate("window.edited") == 1
    assert page.evaluate("window.loadCount") == 1
    expect(page.locator("[data-save-decisions]")).to_be_enabled()
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.wait_for_function("window.loadCount === 2")
    expect(page.locator("[data-resolution]")).to_contain_text(
        "Changed notes were removed from the queue."
    )
    expect(page.locator("[data-save-decisions]")).to_be_disabled()


def test_resolution_discards_stale_cases_when_refocus_load_fails(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('resolution')")
    expect(page.locator("[data-case]")).to_have_count(2)
    page.locator("[data-case='1'] input[type=radio]").first.check()
    page.locator("[data-case='1'] [data-edit]").click()
    assert page.evaluate("window.edited") == 1
    # Сбой загрузки: запись счётчика в тестовой очереди выбрасывает ошибку.
    page.evaluate("""() => {
      let count = window.loadCount;
      window.failResolutionLoad = true;
      Object.defineProperty(window, 'loadCount', {
        configurable: true,
        get() { return count; },
        set(value) {
          if (window.failResolutionLoad) throw new Error('queue refresh failed');
          count = value;
        },
      });
    }""")
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page.get_by_role("alert")).to_contain_text("Could not complete the operation.")
    expect(page.locator("[data-case]")).to_have_count(0)
    expect(page.locator("[data-save-decisions]")).to_be_disabled()
    assert page.evaluate("window.decisions") is None
    page.evaluate("window.failResolutionLoad = false")
    page.get_by_role("button", name="Retry").click()
    expect(page.locator("[data-case]")).to_have_count(2)
    expect(page.locator("[data-save-decisions]")).to_be_enabled()
    page.evaluate("window.attempt = true")
    page.locator("[data-save-decisions]").click()
    page.locator("[data-apply]").click()
    page.wait_for_function("window.decisions?.length === 1")
    assert page.evaluate("window.decisions") == [dict(id=1, option="color", action="choose")]


def _open_frequency_review(page: Page, transport: Transport, rows: int) -> None:
    transport.config = _batch_rule_config()
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Инструменты").click()
    delay_bridge(page, "scan")
    page.locator("[data-scan]").click()
    page.evaluate(
        """rows => heldRequests[0].receive({ok:true,value:{id:"plan",valid:true,
        state:"scanned",counts:{review:rows,total:rows,ambiguous:rows}}})""",
        rows,
    )
    expect(page.locator("[data-review]")).to_be_enabled()
    page.evaluate("""() => {
      const send = window.ankiToolkitTransport;
      window.reviewHeld = [];
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'reviewPage' || request.action === 'reviewApply') {
          window.reviewHeld.push({ request, receive });
        } else send(request, receive);
      };
    }""")
    page.locator("[data-review]").click()
    page.wait_for_function("window.reviewHeld.length === 1")


def test_frequency_review_rebuilds_queue_and_keeps_session(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    _open_frequency_review(page, transport, 16)
    page.evaluate("""() => {
      const cases = Array.from({length: 16}, (_, i) => i + 1).map(id => ({
        id, category: 'ambiguous', status: 'ambiguous', source: '語' + id,
        fields: [], prefix: null, tags: [], overwrite: false,
        choices: [{id: 'c' + id, identity: null, meanings: [], score: 10, preliminary: null}],
      }));
      window.reviewHeld[0].receive({ok: true, value: {
        cases, next: null, stale: [],
        summary: {id: 'plan', valid: true, state: 'scanned', counts: {review: 16, total: 16}},
        jmdict: true, matched: 16,
      }});
    }""")
    expect(page.locator("[data-case]")).to_have_count(16)
    for case_id in range(1, 8):
        page.locator(f"[data-case='{case_id}'] [data-skip]").click()
    page.locator("[data-save-decisions]").click()
    panel = page.locator("[data-resolution]")
    expect(panel).to_contain_text("Останется в очереди 9")
    page.locator("[data-apply]").click()
    page.wait_for_function("window.reviewHeld.length === 2")
    finished = {str(case_id): "skipped" for case_id in range(1, 8)}
    page.evaluate(
        """finished => window.reviewHeld[1].receive({ok: true, value: {
        summary: {id: 'plan', valid: true, state: 'scanned', counts: {review: 9, total: 16}},
        finished, state: 'done',
      }})""",
        finished,
    )
    page.wait_for_function("window.reviewHeld.length === 3")
    page.evaluate("""() => {
      const cases = Array.from({length: 9}, (_, i) => i + 8).map(id => ({
        id, category: 'ambiguous', status: 'ambiguous', source: '語' + id,
        fields: [], prefix: null, tags: [], overwrite: false,
        choices: [{id: 'c' + id, identity: null, meanings: [], score: 10, preliminary: null}],
      }));
      window.reviewHeld[2].receive({ok: true, value: {
        cases, next: null, stale: [],
        summary: {id: 'plan', valid: true, state: 'scanned', counts: {review: 9, total: 16}},
        jmdict: true, matched: 9,
      }});
    }""")
    expect(page.locator("[data-case]")).to_have_count(9)
    expect(page.locator("[data-case='1']")).to_have_count(0)
    page.locator("[data-case='8'] [data-skip]").click()
    page.locator("[data-save-decisions]").click()
    expect(panel).to_contain_text("Останется в очереди 8")
    assert page.evaluate("window.reviewHeld.map(item => item.request.args.id)") == [
        "plan",
        "plan",
        "plan",
    ]


def test_frequency_review_empty_stale_page_keeps_next_case(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    _open_frequency_review(page, transport, 9)
    page.evaluate("""() => {
      const stale = [1,2,3,4,5,6,7,8];
      window.reviewHeld[0].receive({ok: true, value: {
        cases: [], next: 9, stale,
        summary: {id: 'plan', valid: true, state: 'scanned', counts: {review: 1, total: 9}},
        jmdict: true, matched: 1,
      }});
    }""")
    page.wait_for_function("window.reviewHeld.length === 2")
    assert page.evaluate("window.reviewHeld[1].request.args") == {
        "id": "plan",
        "after": 0,
        "category": "",
    }
    page.evaluate("""() => {
      window.reviewHeld[1].receive({ok: true, value: {
        cases: [{id: 9, category: 'ambiguous', status: 'ambiguous', source: '語9',
          fields: [], prefix: null, tags: [], overwrite: false,
          choices: [{id: 'c9', identity: null, meanings: [], score: 10, preliminary: null}]}],
        next: null, stale: [],
        summary: {id: 'plan', valid: true, state: 'scanned', counts: {review: 1, total: 9}},
        jmdict: true, matched: 1,
      }});
    }""")
    expect(page.locator("[data-case='9']")).to_be_visible()


def test_text_resolution_keeps_existing_value(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('resolution')")
    page.get_by_role("button", name="Keep existing values").click()
    expect(page.locator("[data-case='1']").get_by_role("status")).to_have_text(
        "Existing values will be kept"
    )
    page.locator("[data-save-decisions]").click()
    panel = page.locator("[data-resolution]")
    expect(panel).to_contain_text("Ready to apply: 1")
    expect(panel).to_contain_text("To skip: 0")
    expect(panel).to_contain_text("Remaining in queue: 4")
    page.locator("[data-apply]").click()
    expect(page.get_by_role("alert")).to_be_visible()
    page.locator("[data-save-decisions]").click()
    page.locator("[data-apply]").click()
    page.wait_for_function("window.decisions?.length === 1")
    assert page.evaluate("window.decisions") == [dict(id=1, action="keep")]


def test_analysis_clear_discards_pending_error(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('analysis')")
    submit = page.locator("button[type=submit]")
    term = page.locator("#analysis-term")
    readings = page.get_by_label("Comma-separated readings")
    submit.click()
    expect(submit).to_be_disabled()
    assert page.evaluate("requests.map(c => c.request.args)") == [
        {"query": "こうば,こうじょう{工場}"}
    ]
    page.get_by_role("button", name="Clear", exact=True).click()
    page.evaluate("requests[0].receive({ok:false,error:{kind:'storage',message:'Сбой'}})")
    expect(page.get_by_role("alert")).to_have_count(0)
    expect(submit).to_be_disabled()
    expect(term).to_have_value("")
    expect(readings).to_have_value("")


def test_analysis_success_renders_the_contour(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('analysis')")
    page.locator("button[type=submit]").click()
    assert page.evaluate("requests.map(c => c.request.args)") == [
        {"query": "こうば,こうじょう{工場}"}
    ]
    page.evaluate("""requests[0].receive({ok: true, value: {
        status: 'found',
        readings: [{
          term: '工場', reading: 'こうじょう', display_reading: 'こうじょう',
          status: 'found', selected: 0, diagnostic: null,
          morae: ['こ', 'う', 'じょ', 'う'],
          variants: [{
            source: 'jmdict', revision: 'test',
            contour: { tones: ['L', 'H', 'H', 'L'], following_tone: 'L' },
            diagnostic: null,
          }],
        }],
        diagnostic: null, reason: null, candidates: [],
    }})""")
    expect(page.locator(".atk-contour-line")).to_have_count(1)


def test_editor_success_renders_the_variant(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('editor')")
    reading = page.locator("input").nth(1)
    reading.fill("ごい")
    assert page.evaluate("requests.map(c => c.request.args.reading)") == ["ごい"]
    page.evaluate("requests[0].receive({ok:true, value:{morae:['ご','い']}})")
    expect(page.locator("[data-variant]")).to_have_count(1)
    expect(page.locator("[data-variant] .atk-contour")).to_have_count(1)
    expect(page.locator("[data-variant] .atk-contour-glyph")).to_have_text(["ご", "い"])
    page.locator("[data-variant] .tone-point[data-tone=L]").first.click()
    page.locator("[data-variant] .tone-point[data-tone=H]").last.click()
    expect(page.locator("[data-variant] .atk-contour-line")).to_have_count(1)


def test_editor_ignores_stale_segmentation(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('editor')")
    reading = page.locator("input").nth(1)
    submit = page.locator("button[type=submit]")
    reading.fill("ご")
    reading.fill("ごい")
    expect(submit).to_be_disabled()
    assert page.evaluate("requests.map(c => c.request.args.reading)") == ["ご", "ごい"]
    page.evaluate("requests[0].receive({ok:true,value:{morae:['ご']}})")
    expect(submit).to_be_disabled()
    expect(page.locator("[data-variant]")).to_have_count(0)
    page.evaluate("requests[1].receive({ok:false,error:{kind:'invalid',message:'Ошибка чтения'}})")
    expect(submit).to_be_enabled()
    expect(reading).to_have_value("ごい")
    expect(page.get_by_text("Ошибка чтения")).to_be_visible()


def test_editor_removing_last_variant_with_empty_reading_clears_morae(
    component_page: Page,
) -> None:
    page = component_page
    page.evaluate("components.show('editor')")
    inputs = page.locator("input")
    term, reading, frequency = inputs.nth(0), inputs.nth(1), inputs.nth(2)
    term.fill("語")
    reading.fill("ごい")
    page.evaluate("requests[0].receive({ok:true,value:{morae:['ご','い']}})")
    variant = page.locator("[data-variant]")
    expect(variant).to_have_count(1)
    variant.locator(".tone-point[data-tone=L]").first.click()
    variant.locator(".tone-point[data-tone=H]").last.click()
    reading.fill("")
    expect(page.get_by_text("Enter a reading.", exact=True)).to_be_visible()
    page.get_by_role("button", name="Delete pattern", exact=True).click()
    expect(variant).to_have_count(0)
    expect(page.get_by_text("Enter a reading.", exact=True)).to_have_count(0)
    expect(page.get_by_text("Enter a reading to set the pitch of each mora.")).to_be_visible()
    frequency.fill("50")
    page.get_by_role("button", name="Save entry", exact=True).click()
    page.wait_for_function(
        "requests.some(item => item.request.action === 'saveEntry')", timeout=3000
    )
    saved = page.evaluate(
        "requests.find(item => item.request.action === 'saveEntry').request.args.entry"
    )
    assert saved["term"] == "語"
    assert saved["reading"] == ""
    assert saved["positions"] == []
    assert saved["frequency"] == 50


def test_editor_back_label_returns_to_tools(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('editor', { returnTo: 'tools' })")
    expect(page.get_by_role("button", name="Tools", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="My Words", exact=True)).to_have_count(0)


def test_manual_candidate_without_sublemma_sends_exact_identity(
    component_page: Page,
) -> None:
    page = component_page
    page.evaluate("components.show('manual')")
    field = page.get_by_role("textbox", name="Word or expression")
    field.fill("端")
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 1"
    )
    page.evaluate("""() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'ambiguous', normalized: '端', unit: 'word', score: null, preliminary: null,
        identity: null,
        candidates: [
          {unit: 'word', origin: 'lexical', lemma: '端', reading: 'はし', pos: '名詞',
            sublemma: null},
          {unit: 'word', origin: 'lexical', lemma: '端', reading: 'はし', pos: '名詞',
            sublemma: 'A'},
        ],
        profile: {version: 'suw-1'}, reference: 'bccwj-cejc', evidence: [], revisions: {},
      }});
    }""")
    candidates = page.locator("[data-frequency] button")
    expect(candidates).to_have_count(2)
    candidates.first.click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 2"
    )
    assert page.evaluate(
        "requests.filter(item => item.request.action === 'frequency').at(-1).request.args"
    ) == {
        "text": "端",
        "unit": "word",
        "reading": "はし",
        "pos": "名詞",
        "sublemma": None,
        "lemma": "端",
        "exact_sublemma": True,
    }
    page.evaluate("""() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'complete', normalized: '端', unit: 'word', score: 100, preliminary: null,
        identity: {unit: 'word', origin: 'lexical', lemma: '端', reading: 'はし',
          pos: '名詞', sublemma: null},
        candidates: [], profile: {version: 'suw-1'}, reference: 'bccwj-cejc',
        evidence: [{source: 'bccwj-suw', status: 'match', count: 10, tokens: 100},
          {source: 'cejc-suw', status: 'match', count: 5, tokens: 100}],
        revisions: {},
      }});
    }""")
    expect(page.locator("[data-frequency]")).to_have_attribute("data-frequency", "complete")
    expect(page.locator("[data-frequency] [data-score] strong")).to_have_text("100")


def test_manual_candidate_lemma_replaces_and_clears_on_text_change(
    component_page: Page,
) -> None:
    page = component_page
    page.evaluate("components.show('manual')")
    field = page.get_by_role("textbox", name="Word or expression")
    field.fill("はし")
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 1"
    )
    ambiguous = """() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'ambiguous', normalized: 'はし', unit: 'word', score: null, preliminary: null,
        identity: null,
        candidates: [
          {unit: 'word', origin: 'lexical', lemma: '橋', reading: 'はし', pos: '名詞',
            sublemma: null},
          {unit: 'word', origin: 'lexical', lemma: '箸', reading: 'はし', pos: '名詞',
            sublemma: null},
        ],
        profile: {version: 'suw-1'}, reference: 'bccwj-cejc', evidence: [], revisions: {},
      }});
    }"""
    page.evaluate(ambiguous)
    candidates = page.locator("[data-frequency] button")
    expect(candidates).to_have_count(2)
    candidates.nth(1).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 2"
    )
    assert field.input_value() == "はし"
    assert page.evaluate(
        "requests.filter(item => item.request.action === 'frequency').at(-1).request.args"
    ) == {
        "text": "はし",
        "unit": "word",
        "reading": "はし",
        "pos": "名詞",
        "sublemma": None,
        "lemma": "箸",
        "exact_sublemma": True,
    }
    page.evaluate(ambiguous)
    expect(page.locator("progress")).to_have_count(0)
    expect(candidates).to_have_count(2)
    candidates.first.click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 3"
    )
    assert (
        page.evaluate(
            "requests.filter(item => item.request.action === 'frequency').at(-1).request.args.lemma"
        )
        == "橋"
    )
    page.evaluate("""() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'complete', normalized: 'はし', unit: 'word', score: 100, preliminary: null,
        identity: {unit: 'word', origin: 'lexical', lemma: '橋', reading: 'はし',
          pos: '名詞', sublemma: null},
        candidates: [], profile: {version: 'suw-1'}, reference: 'bccwj-cejc',
        evidence: [{source: 'bccwj-suw', status: 'match', count: 10, tokens: 100},
          {source: 'cejc-suw', status: 'match', count: 5, tokens: 100}],
        revisions: {},
      }});
    }""")
    expect(page.locator("progress")).to_have_count(0)
    field.fill("橋")
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 4"
    )
    args = page.evaluate(
        "requests.filter(item => item.request.action === 'frequency').at(-1).request.args"
    )
    assert "lemma" not in args
    assert args == {
        "text": "橋",
        "unit": "auto",
        "reading": None,
        "pos": None,
        "sublemma": None,
    }


def test_manual_expression_unit_omits_candidate_lemma(component_page: Page) -> None:
    page = component_page
    page.evaluate("components.show('manual')")
    field = page.get_by_role("textbox", name="Word or expression")
    field.fill("はし")
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 1"
    )
    page.evaluate("""() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'ambiguous', normalized: 'はし', unit: 'word', score: null, preliminary: null,
        identity: null,
        candidates: [
          {unit: 'word', origin: 'lexical', lemma: '橋', reading: 'はし', pos: '名詞',
            sublemma: null},
        ],
        profile: {version: 'suw-1'}, reference: 'bccwj-cejc', evidence: [], revisions: {},
      }});
    }""")
    page.locator("[data-frequency] button").click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 2"
    )
    page.evaluate("""() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'complete', normalized: 'はし', unit: 'word', score: 100, preliminary: null,
        identity: {unit: 'word', origin: 'lexical', lemma: '橋', reading: 'はし',
          pos: '名詞', sublemma: null},
        candidates: [], profile: {version: 'suw-1'}, reference: 'bccwj-cejc',
        evidence: [{source: 'bccwj-suw', status: 'match', count: 10, tokens: 100},
          {source: 'cejc-suw', status: 'match', count: 5, tokens: 100}],
        revisions: {},
      }});
    }""")
    expect(page.locator("progress")).to_have_count(0)
    page.locator("form select").select_option("expression")
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 3"
    )
    args = page.evaluate(
        "requests.filter(item => item.request.action === 'frequency').at(-1).request.args"
    )
    assert "lemma" not in args
    assert "exact_sublemma" not in args
    assert args["unit"] == "expression"


def _manual_select_hidden_candidate(page: Page) -> None:
    page.evaluate("components.show('manual')")
    field = page.get_by_role("textbox", name="Word or expression")
    field.fill("はし")
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 1"
    )
    page.evaluate("""() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'ambiguous', normalized: 'はし', unit: 'word', score: null, preliminary: null,
        identity: null,
        candidates: [
          {unit: 'word', origin: 'lexical', lemma: '端', reading: 'はし', pos: '名詞',
            sublemma: null},
        ],
        profile: {version: 'suw-1'}, reference: 'bccwj-cejc', evidence: [], revisions: {},
      }});
    }""")
    candidate = page.locator("[data-frequency] button")
    expect(candidate).to_have_count(1)
    candidate.click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 2"
    )
    assert page.evaluate(
        "requests.filter(item => item.request.action === 'frequency').at(-1).request.args"
    ) == {
        "text": "はし",
        "unit": "word",
        "reading": "はし",
        "pos": "名詞",
        "sublemma": None,
        "lemma": "端",
        "exact_sublemma": True,
    }
    page.evaluate("""() => {
      const request = requests.filter(item => item.request.action === 'frequency').at(-1);
      request.receive({ok: true, value: {
        status: 'complete', normalized: 'はし', unit: 'word', score: 100, preliminary: null,
        identity: {unit: 'word', origin: 'lexical', lemma: '端', reading: 'はし',
          pos: '名詞', sublemma: null},
        candidates: [], profile: {version: 'suw-1'}, reference: 'bccwj-cejc',
        evidence: [{source: 'bccwj-suw', status: 'match', count: 10, tokens: 100},
          {source: 'cejc-suw', status: 'match', count: 5, tokens: 100}],
        revisions: {},
      }});
    }""")
    expect(page.locator("progress")).to_have_count(0)


@pytest.mark.parametrize(
    ("label", "value", "field", "expected"),
    [
        ("Reading", "はし!", "reading", "はし!"),
        ("Part of speech", "動詞", "pos", "動詞"),
        ("Sublemma", "A", "sublemma", "A"),
    ],
)
def test_manual_refinement_edit_clears_hidden_candidate_filters(
    component_page: Page,
    label: str,
    value: str,
    field: str,
    expected: str,
) -> None:
    page = component_page
    _manual_select_hidden_candidate(page)
    page.get_by_label(label, exact=True).fill(value)
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 3"
    )
    args = page.evaluate(
        "requests.filter(item => item.request.action === 'frequency').at(-1).request.args"
    )
    assert "lemma" not in args
    assert "exact_sublemma" not in args
    assert args[field] == expected


def test_manual_unit_change_clears_hidden_candidate_filters(
    component_page: Page,
) -> None:
    page = component_page
    _manual_select_hidden_candidate(page)
    page.locator("form select").select_option("auto")
    page.get_by_role("button", name="Check", exact=True).click()
    page.wait_for_function(
        "requests.filter(item => item.request.action === 'frequency').length === 3"
    )
    assert page.evaluate(
        "requests.filter(item => item.request.action === 'frequency').at(-1).request.args"
    ) == {
        "text": "はし",
        "unit": "auto",
        "reading": "はし",
        "pos": "名詞",
        "sublemma": None,
    }


def test_frequency_rules_validate_persist_and_do_not_duplicate(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    page.get_by_role("navigation").get_by_role("button", name="Инструменты").click()
    page.get_by_role("button", name="Добавить").click()
    dialog = page.get_by_role("alertdialog")
    selects = dialog.locator("select")
    expect(selects.nth(1)).to_be_disabled()
    selects.nth(0).select_option("7")
    selects.nth(1).select_option("2")
    selects.nth(2).select_option("Слово")
    selects.nth(0).select_option("8")
    expect(selects.nth(1)).to_have_value("")
    expect(selects.nth(1).locator('option[value="2"]')).to_have_count(0)
    expect(selects.nth(2)).to_be_disabled()
    selects.nth(0).select_option("7")
    selects.nth(1).select_option("1")
    selects.nth(2).select_option("表")
    selects.nth(3).select_option("補足")
    expect(dialog.get_by_role("checkbox", name="補足")).to_be_disabled()
    selects.nth(3).select_option("")
    dialog.get_by_role("checkbox", name="裏").check()
    expect(dialog.get_by_text("78", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Сохранить").click()
    expect(dialog).to_have_count(0)

    page.get_by_role("button", name="Добавить").click()
    dialog = page.get_by_role("alertdialog")
    selects = dialog.locator("select")
    selects.nth(0).select_option("7")
    assert selects.nth(1).locator('option[value="1"]').is_disabled()
    selects.nth(1).select_option("2")
    selects.nth(2).select_option("Слово")
    dialog.get_by_role("checkbox", name="Частотность").check()
    dialog.get_by_label("Расширенный режим").check()
    dialog.get_by_label("Записывать в поля заметки").uncheck()
    dialog.get_by_label("Добавлять тег").check()
    dialog.get_by_label("Префикс тега").fill("Частота\u200b")
    expect(dialog.get_by_role("button", name="Сохранить")).to_be_disabled()
    expect(dialog).to_be_visible()
    dialog.get_by_label("Префикс тега").fill("a:b")
    expect(dialog.get_by_role("button", name="Сохранить")).to_be_disabled()
    expect(dialog).to_be_visible()
    dialog.get_by_label("Префикс тега").fill("Частотность")
    expect(dialog.get_by_role("button", name="Сохранить")).to_be_enabled()
    expect(dialog.get_by_text("Частотность::78", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Сохранить").click()

    expect(page.get_by_role("button", name="Сканировать")).to_be_disabled()
    expect(page.get_by_role("button", name="Заполнить", exact=True)).to_be_disabled()
    page.get_by_role("button", name="Добавить").click()
    dialog = page.get_by_role("alertdialog")
    dialog.locator("select").nth(0).select_option("7")
    assert dialog.locator("select").nth(1).locator('option[value="1"]').is_disabled()
    assert dialog.locator("select").nth(1).locator('option[value="2"]').is_disabled()
    dialog.get_by_role("button", name="Отмена").click()

    page.get_by_label("Переопределять существующие значения").check()
    page.locator(".footer-actions").get_by_role("button", name="Сохранить").click()
    expect(page.locator(".footer-actions").get_by_role("button", name="Сохранить")).to_have_count(0)
    assert transport.config.frequency.overwrite is True
    assert [
        (rule.deck, rule.model, rule.source, rule.targets, rule.prefix)
        for rule in transport.config.frequency.rules
    ] == [
        ("7", "1", "表", ("裏",), None),
        ("7", "2", "Слово", (), "Частотность"),
    ]

    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Инструменты").click()
    cards = page.locator("main section article")
    expect(cards).to_have_count(2)
    expect(cards.first.locator("dd")).to_have_text(["表", "裏"])
    expect(cards.last.locator("dt")).to_have_text(["Исходное поле", "Тег"])
    expect(cards.last.locator("dd")).to_have_text(["Слово", "Частотность::…"])
    cards.first.get_by_role("button", name="Удалить").click()
    page.locator(".footer-actions").get_by_role("button", name="Сохранить").click()
    expect(page.locator(".footer-actions").get_by_role("button", name="Сохранить")).to_have_count(0)
    assert [(rule.deck, rule.model) for rule in transport.config.frequency.rules] == [("7", "2")]
    delay_bridge(page, "scan")
    page.locator("[data-scan]").click()
    page.evaluate("""heldRequests[0].receive({ok:true,value:{id:"plan",valid:true,
        state:"scanned",counts:{ready:2,total:5,replacements:1}}})""")
    expect(page.locator("[data-batch]")).to_contain_text("Найдено 5")
    page.locator("[data-fill]").click()
    expect(dialog).to_contain_text("пропущено — 3")
    expect(dialog).to_contain_text("значений — 1")
    dialog.get_by_role("button", name="Отмена").click()
    delay_bridge(page, "fill")
    page.locator("[data-fill]").click()
    page.locator("[data-confirm-fill]").click()
    assert page.evaluate("heldRequests[0].request.args") == {"id": "plan", "confirmed": True}
    page.evaluate("""heldRequests[0].receive({ok:true,value:{id:"plan",valid:false,
        state:"cancelled",counts:{ready:1,total:5,written:1}}})""")
    expect(page.locator("[data-batch]")).to_contain_text("Изменено 1")
    expect(page.locator("[data-fill]")).to_be_disabled()


def test_frequency_rule_stays_usable_without_cards_of_its_type(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.deck_models = {"7": ["2"], "8": ["1"]}
    transport.config = _batch_rule_config()
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Инструменты").click()
    card = page.locator("main section article").first
    expect(card).not_to_contain_text("Проверьте колоду, тип заметки и поля.")
    expect(page.locator("[data-scan]")).to_be_enabled()
    card.get_by_role("button", name="Изменить").click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog.locator("select").nth(1)).to_have_value("1")


def test_legacy_rule_requires_deck_before_save(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    data = _batch_rule_config().to_mapping()
    del data["frequency"]["rules"][0]["deck"]
    transport.config = Config.from_mapping(data)
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Инструменты").click()
    page.locator("main section article").first.get_by_role("button", name="Изменить").click()
    dialog = page.get_by_role("alertdialog")
    save = dialog.get_by_role("button", name="Сохранить")
    expect(save).to_be_disabled()
    dialog.locator("select").nth(0).select_option("7")
    expect(save).to_be_enabled()


def _batch_rule_config() -> Config:
    return Config.from_mapping(
        {
            "frequency": {
                "rules": [
                    {
                        "collection": "test",
                        "deck": "7",
                        "model": "1",
                        "name": "基本",
                        "schema": "test",
                        "source": "表",
                        "targets": ["裏"],
                        "prefix": None,
                    }
                ],
                "overwrite": False,
            }
        }
    )


def test_batch_report_survives_navigation_and_draft_changes(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.config = _batch_rule_config()
    page.reload()
    page.locator("[data-ready]").wait_for()
    nav = page.get_by_role("navigation")
    nav.get_by_role("button", name="Инструменты").click()
    delay_bridge(page, "scan")
    page.locator("[data-scan]").click()
    nav.get_by_role("button", name="О дополнении").click()
    page.evaluate("""heldRequests[0].receive({ok:true,value:{id:"plan",valid:true,
        state:"scanned",counts:{ready:1,total:3,replacements:0}}})""")
    expect(page.locator(".operation")).to_have_count(0)
    nav.get_by_role("button", name="Инструменты").click()
    expect(page.locator("[data-batch]")).to_contain_text("Найдено 3")
    delay_bridge(page, "fill")
    page.locator("[data-fill]").click()
    page.locator("[data-confirm-fill]").click()
    page.get_by_label("Переопределять существующие значения").check()
    page.evaluate("""heldRequests[0].receive({ok:true,value:{id:"plan",valid:false,
        state:"cancelled",counts:{ready:0,total:3,written:1}}})""")
    expect(page.locator("[data-batch]")).to_contain_text("Изменено 1")
    expect(page.locator("[data-fill]")).to_be_disabled()


def test_confirmed_frequency_save_invalidates_batch_plan(
    visual_page: tuple[Page, Transport],
) -> None:
    page, transport = visual_page
    transport.config = _batch_rule_config()
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Инструменты").click()
    delay_bridge(page, "scan")
    page.locator("[data-scan]").click()
    page.evaluate("""heldRequests[0].receive({ok:true,value:{id:"plan",valid:true,
        state:"scanned",counts:{ready:1,total:3,replacements:0}}})""")
    expect(page.locator("[data-batch]")).to_contain_text("Найдено 3")
    expect(page.locator("[data-fill]")).to_be_enabled()
    overwrite = page.get_by_label("Переопределять существующие значения")
    save = page.locator(".footer-actions").get_by_role("button", name="Сохранить")
    overwrite.check()
    expect(page.locator("[data-batch]")).to_contain_text("Найдено 3")
    expect(page.locator("[data-fill]")).to_be_disabled()
    save.click()
    expect(save).to_have_count(0)
    expect(page.locator("[data-batch]")).to_have_count(0)
    overwrite.uncheck()
    save.click()
    expect(save).to_have_count(0)
    expect(page.locator("[data-batch]")).to_have_count(0)
    expect(page.locator("[data-fill]")).to_be_disabled()
    assert transport.config.frequency.overwrite is False


def test_failed_mutation_clears_local_batch_plan(
    visual_page: tuple[Page, Transport],
    tmp_path: Path,
) -> None:
    page, transport = visual_page
    transport.config = _batch_rule_config()
    fixture = archive(tmp_path / "fixture.zip", dictionary_index("1"), [pitch(0)])
    transport.model.service.import_archive(fixture, source_id="fixture")
    page.reload()
    page.locator("[data-ready]").wait_for()
    nav = page.get_by_role("navigation")
    nav.get_by_role("button", name="Инструменты").click()
    delay_bridge(page, "scan")
    page.locator("[data-scan]").click()
    page.evaluate("""heldRequests[0].receive({ok:true,value:{id:"plan",valid:true,
        state:"scanned",counts:{ready:1,total:3,review:1}}})""")
    expect(page.locator("[data-batch]")).to_contain_text("Найдено 3")
    expect(page.locator("[data-review]")).to_be_enabled()
    nav.get_by_role("button", name="Словари").click()
    delay_bridge(page, "verify")
    page.locator('[data-source="fixture"]').get_by_role(
        "button", name="Проверить", exact=True
    ).click()
    page.wait_for_function("window.heldRequests.length === 1")
    assert page.evaluate("window.heldRequests[0].request.action") == "verify"
    page.evaluate(
        """heldRequests[0].receive({ok:false,error:{kind:"storage",message:"Сбой проверки"}})"""
    )
    expect(page.locator(".notice.error")).to_contain_text("Сбой проверки")
    nav.get_by_role("button", name="Инструменты").click()
    expect(page.locator("[data-batch]")).to_have_count(0)
    expect(page.locator("[data-review]")).to_have_count(0)
    expect(page.locator("[data-fill]")).to_be_disabled()


def test_late_failed_mutation_reload_does_not_discard_new_scan(
    visual_page: tuple[Page, Transport],
    tmp_path: Path,
) -> None:
    page, transport = visual_page
    transport.config = _batch_rule_config()
    fixture = archive(tmp_path / "fixture.zip", dictionary_index("1"), [pitch(0)])
    transport.model.service.import_archive(fixture, source_id="fixture")
    page.reload()
    page.locator("[data-ready]").wait_for()
    nav = page.get_by_role("navigation")
    nav.get_by_role("button", name="Словари").click()
    row = page.locator('[data-source="fixture"]')
    expect(row).to_be_visible()
    page.evaluate("""() => {
      const send = window.ankiToolkitTransport;
      window.heldRequests = [];
      window.heldSources = [];
      window.releaseSource = index => new Promise(resolve => {
        const item = window.heldSources[index];
        send(item.request, reply => {
          item.receive(reply);
          resolve();
        });
      });
      window.ankiToolkitTransport = (request, receive) => {
        if (request.action === 'verify' || request.action === 'scan') {
          window.heldRequests.push({ request, receive });
        } else if (request.action === 'sources') {
          window.heldSources.push({ request, receive });
        } else send(request, receive);
      };
    }""")
    row.get_by_role("button", name="Проверить", exact=True).click()
    page.wait_for_function("window.heldRequests.length === 1")
    assert page.evaluate("window.heldRequests[0].request.action") == "verify"
    page.evaluate("""() => window.heldRequests[0].receive({
      ok: false, error: {kind: 'storage', message: 'Сбой проверки'}
    })""")
    expect(page.locator(".notice.error")).to_contain_text("Сбой проверки")
    page.wait_for_function("window.heldSources.length === 1")
    nav.get_by_role("button", name="Инструменты").click()
    page.locator("[data-scan]").click()
    page.wait_for_function("window.heldRequests.length === 2")
    assert page.evaluate("window.heldRequests[1].request.action") == "scan"
    page.evaluate("""() => window.heldRequests[1].receive({ok: true, value: {
      id: 'plan', valid: true, state: 'scanned', counts: {ready: 1, total: 3, replacements: 0}
    }})""")
    expect(page.locator("[data-batch]")).to_contain_text("Найдено 3")
    page.evaluate("window.releaseSource(0)")
    page.wait_for_function("window.heldSources.length === 2")
    page.evaluate("window.releaseSource(1)")
    expect(page.locator("[data-batch]")).to_contain_text("Найдено 3")
    expect(page.locator("[data-fill]")).to_be_enabled()


def test_manual_frequency_uses_real_analysis_and_personal_override(
    visual_page: tuple[Page, Transport], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anki_toolkit.dictionaries.user import validated
    from tests.test_frequency_analysis import install

    page, transport = visual_page
    install(tmp_path, monkeypatch, "bccwj-suw", 100)
    transport.model.service.import_archive(tmp_path / "bccwj-suw.tsv")
    install(tmp_path, monkeypatch, "cejc-suw", 101)
    transport.model.service.import_archive(tmp_path / "cejc-suw.tsv")
    transport.model.service.save_user_entries([validated("学校", "", (), 0)])
    page.get_by_role("navigation").get_by_role("button", name="Инструменты").click()
    field = page.get_by_role("textbox", name="Слово или выражение")
    submit = page.get_by_role("button", name="Проверить", exact=True)
    article = page.locator("[data-frequency]")

    field.fill("食べた")
    submit.click()
    expect(article).to_have_attribute("data-frequency", "complete")
    expect(article.locator("[data-score] strong")).to_have_text("80")
    expect(article).to_contain_text("По данным BCCWJ и CEJC")
    expect(article.get_by_text("Редкое", exact=True)).to_be_visible()
    expect(article.get_by_text("Частое", exact=True)).to_be_visible()

    field.fill("端")
    submit.click()
    expect(article).to_have_attribute("data-frequency", "ambiguous")
    expect(article.locator("[data-score] strong")).to_have_count(0)
    candidates = article.locator("button")
    assert candidates.count() >= 2
    article.get_by_role("button", name=re.compile(r"^端 · はし ·")).click()
    expect(article).to_have_attribute("data-frequency", "complete")

    field.fill("雪が降る")
    expect(page.locator("main form select")).to_have_value("auto")
    submit.click()
    expect(article).to_have_attribute("data-frequency", "unavailable")
    for mode, value in (("word", 0), ("expression", 91)):
        transport.model.service.save_user_entries([validated("雪が降る", "", (), value, mode)])
    submit.click()
    expect(article).to_have_attribute("data-frequency", "ambiguous")
    expect(candidates).to_have_count(2)
    article.get_by_role("button", name=re.compile("Выражение")).click()
    expect(article.locator("[data-score] strong")).to_have_text("91")
    field.dispatch_event("compositionstart")
    field.fill("学校")
    expect(submit).to_be_disabled()
    field.dispatch_event("compositionend")
    expect(page.locator("main form select")).to_have_value("auto")
    submit.click()
    expect(article).to_have_attribute("data-frequency", "personal")
    expect(article.locator("[data-score] strong")).to_have_text("0")
    expect(article).to_contain_text("Из моих слов")

    field.fill("猫")
    submit.click()
    expect(article).to_have_attribute("data-frequency", "not_listed")
    expect(article.locator("[data-score] strong")).to_have_count(0)

    field.fill("。")
    submit.click()
    expect(article).to_have_attribute("data-frequency", "unresolved")
    expect(article.get_by_text("Слово", exact=True)).to_have_count(0)
    transport.model.service.remove("cejc-suw")
    field.fill("食べた")
    submit.click()
    expect(article).to_have_attribute("data-frequency", "preliminary")
    expect(article).to_contain_text("CEJC недоступен")
    expect(article.locator("[data-score] strong")).to_have_text("80")


def test_frequency_only_entry_create_edit_and_list(
    visual_page: tuple[Page, Transport],
) -> None:
    from anki_toolkit.dictionaries.user import validated

    page, transport = visual_page
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    page.get_by_role("button", name="Добавить слово").first.click()
    page.locator("form input[lang=ja]").first.fill("学校")
    page.locator("form input[type=number]").fill("0")
    page.get_by_role("button", name="Сохранить запись").click()
    row = page.locator("tbody tr").filter(has_text="学校")
    expect(row).to_be_visible()
    expect(row.locator("td").nth(1)).to_contain_text("Акцент не задан")
    expect(row.locator("td").nth(2)).to_have_text("0")
    entry = transport.model.service.user_entries()[0]
    assert (entry.term, entry.reading, entry.positions, entry.frequency) == ("学校", "", (), 0)

    row.get_by_role("button").first.click()
    page.locator("form input[type=number]").fill("28")
    page.get_by_role("button", name="Сохранить запись").click()
    expect(page.locator("tbody tr").filter(has_text="学校").locator("td").nth(2)).to_have_text("28")
    entry = transport.model.service.user_entries()[0]
    assert entry.frequency == 28
    assert entry.positions == ()

    transport.model.service.save_user_entries(
        [
            validated("眉毛", "まゆげ", ("HLL",)),
            validated("客", "きゃく", (1,), 50),
            validated("猫", "ねこ", (), 10),
        ]
    )
    page.reload()
    page.locator("[data-ready]").wait_for()
    page.get_by_role("navigation").get_by_role("button", name="Мои слова").click()
    expect(page.locator("tbody tr")).to_have_count(4)
    expect(page.locator("tbody tr").filter(has_text="眉毛").locator("td").nth(2)).to_have_text("—")
    expect(page.locator("tbody tr").filter(has_text="客").locator("td").nth(2)).to_have_text("50")
    reading = page.locator("tbody tr").filter(has_text="猫").locator("td").nth(1)
    expect(reading.locator('span[lang="ja"]')).to_have_text("ねこ")
    expect(reading.locator('span[lang="ja"] .text-meta')).to_have_count(0)
    expect(reading.locator(".text-meta")).to_have_text("Акцент не задан")


def test_visual_report_section_labels(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.e2e import visual_report
    from tests.test_visual_report import NEW, OLD, capture, report

    monkeypatch.setattr(visual_report, "LOCAL", tmp_path)
    monkeypatch.setattr(visual_report, "revision", lambda ref: dict(head=ref, version="1.0"))
    scenarios = [
        "about",
        "analysis-invalid",
        "appearance",
        "card-front",
        "close",
        "dictionaries",
        "dictionary-remove-long",
        "editor-variants",
        "file-dialog",
        "frequency-rule",
        "progress",
        "recover-user",
        "report-viewer",
        "search-empty",
        "style-words",
        "tools",
        "word-remove-long",
        "words-error",
    ]
    args = []
    for scenario in scenarios:
        args.extend(
            [
                "--before",
                capture(tmp_path, OLD, scenario),
                "--after",
                capture(tmp_path, NEW, scenario),
            ]
        )
    folder = report(tmp_path, *args)
    with browser.new_context(offline=True) as context:
        page = context.new_page()
        page.goto((folder / "index.html").as_uri())
        options = (
            page.get_by_label("Все разделы")
            .locator("option")
            .evaluate_all("els => els.map(e => [e.value, e.textContent])")
        )
    assert dict(options) == {
        "": "Все разделы",
        "about": "О дополнении",
        "analysis": "Проверка слов",
        "appearance": "Оформление",
        "card": "Карточка",
        "close": "Закрытие",
        "dictionaries": "Словари",
        "dictionary": "Словари",
        "editor": "Редактор",
        "file": "Диалог импорта",
        "frequency": "Частотность",
        "progress": "Загрузка",
        "recover": "Восстановление",
        "report": "Обозреватель отчёта",
        "search": "Поиск",
        "style": "Общий стиль",
        "tools": "Инструменты",
        "word": "Мои слова",
        "words": "Мои слова",
    }


def test_offline_visual_report(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from zipfile import ZipFile

    from tests.e2e import visual_report
    from tests.test_visual_report import NEW, OLD, capture, report

    monkeypatch.setattr(visual_report, "LOCAL", tmp_path)
    monkeypatch.setattr(visual_report, "revision", lambda ref: dict(head=ref, version="1.0"))
    first = capture(tmp_path, OLD)
    last = capture(tmp_path, NEW, pixel=3)
    args = []
    for index in range(275):
        args.extend(["--before", f"Снимок {index}={first}", "--after", f"Снимок {index}={last}"])
    folder = report(
        tmp_path,
        *args,
        "--after",
        capture(tmp_path, NEW, "words"),
        "--added",
        "words",
        "--before",
        capture(tmp_path, OLD, "analysis"),
    )
    unpacked = tmp_path / "Новая папка 日本"
    with ZipFile(visual_report.archive(folder)) as archive:
        archive.extractall(unpacked)
    with browser.new_context(offline=True, viewport={"width": 1280, "height": 800}) as context:
        page = context.new_page()
        errors = []
        requests = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto((unpacked / "index.html").as_uri())
        expect(page.locator("#list button")).to_have_count(277)
        expect(page.locator("#stage img")).to_have_count(2)
        assert len([url for url in requests if url.endswith(".png")]) == 2
        page.evaluate("""() => {
            current.after.path = 'https://invalid.example/other.png';
            current.diff = '../other.png';
            select(current);
        }""")
        expect(page.locator("#links a").last).to_have_attribute(
            "href", re.compile(r"^\./after/[a-f0-9]{64}\.png$")
        )
        page.locator("#in").click()
        stage = page.locator("#stage")
        stage.hover()
        page.mouse.down()
        page.mouse.move(600, 450)
        page.mouse.up()
        transforms = stage.locator("img").evaluate_all("imgs => imgs.map(i=>i.style.transform)")
        assert transforms[0] == transforms[1]
        assert "scale(1.25)" in transforms[0]
        assert "translate(0px, 0px)" not in transforms[0]
        page.get_by_text("Граница", exact=True).first.click()
        page.locator("#amount").press("ArrowRight")
        expect(page.locator("#mask")).to_have_css("clip-path", "inset(0px 0px 0px 51%)")
        page.get_by_text("Наложение", exact=True).click()
        expect(page.locator("#mask")).to_have_css("opacity", "0.51")
        for mode, part in (("После", "after/"), ("До", "before/"), ("Различия", "diff.png")):
            page.locator("#modes").get_by_text(mode, exact=True).click()
            expect(stage.locator("img")).to_have_attribute("src", re.compile(part))
        page.locator("#full").click()
        expect(page.locator("#review:fullscreen")).to_have_count(1)
        page.locator("#full").click()
        expect(page.locator("#review:fullscreen")).to_have_count(0)
        page.keyboard.press("ArrowRight")
        expect(page.locator("#title")).to_contain_text("Снимок 1")
        for field in ("Все языки", "Все темы", "Все окна", "Все среды", "Все разделы"):
            page.get_by_label(field).select_option(index=1)
        page.locator("#search").fill("Снимок 274")
        expect(page.locator("#list button")).to_have_count(1)
        page.locator("#reset").click()
        page.get_by_label("Все статусы").select_option("added")
        expect(stage.locator("img")).to_have_count(1)
        expect(page.locator("#links a")).to_have_attribute("href", re.compile("after/"))
        with context.expect_page() as opened:
            page.locator("#links a").click()
        expect(opened.value.locator("img")).to_have_js_property("naturalWidth", 10)
        page.get_by_label("Все статусы").select_option("missing")
        expect(page.locator("#reason")).to_be_visible()
        expect(page.locator("#modes button").last).to_be_disabled()
        page.set_viewport_size({"width": 680, "height": 540})
        page.locator("#toggle").click()
        expect(page.locator("#search")).to_be_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
        assert all(url.startswith("file:") for url in requests)
