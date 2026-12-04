"""Действия пользователя, общие для Chromium и AnkiWebView."""

import json
from typing import Any, Protocol

SCENARIOS = {
    "appearance": "Оформление",
    "appearance-disabled": "Отключённый модуль и длинное чтение",
    "appearance-custom": "Цвета и крайние значения",
    "appearance-samples": "Характерные контуры",
    "dictionaries": "Словари и сведения об источнике",
    "words": "Мои слова",
    "search-empty": "Поиск без результатов",
    "editor": "Незавершённый редактор",
    "editor-variants": "Независимые варианты контура",
    "analysis": "Найденный акцент",
    "analysis-invalid": "Неверный синтаксис",
    "analysis-missing": "Акцент отсутствует",
    "close": "Подтверждение закрытия",
    "about": "О дополнении",
}
NATIVE_SCENARIOS = {
    "card-front": "Лицевая сторона исходной карточки",
    "card-back": "Оборотная сторона исходной карточки",
    "file-dialog": "Системный диалог импорта",
}


class Surface(Protocol):
    def evaluate(self, expression: str) -> Any: ...
    def wait(self, expression: str) -> None: ...
    def click(self, selector: str) -> None: ...
    def fill(self, selector: str, value: str) -> None: ...


def literal(value: object) -> str:
    return json.dumps(value, ensure_ascii=True)


def element(selector: str) -> str:
    return f"document.querySelector({literal(selector)})"


def button(surface: Surface, label: str, scope: str = "button") -> None:
    code = (
        f"Array.from(document.querySelectorAll({literal(scope)})).find(e => "
        f"e.textContent.trim() === {literal(label)} && !e.disabled && e.getClientRects().length)"
    )
    surface.wait(f"Boolean({code})")
    surface.evaluate(f"({code}).click()")


def shown(surface: Surface, selector: str) -> None:
    surface.wait(f"Boolean({element(selector)}?.getClientRects().length)")


def contains(surface: Surface, selector: str, text: str) -> None:
    surface.wait(f"{element(selector)}?.textContent.includes({literal(text)}) === true")


def choose(surface: Surface, label: str, option: str) -> None:
    """Открыть Select Bits UI и выбрать вариант.

    Bits UI активирует пункт по последовательности указателя: программный
    ``click()`` без координат выделение не меняет, поэтому событие отправляется
    с настоящими координатами пункта.
    """
    surface.click(f'button[aria-label="{label}"]')
    finder = (
        "Array.from(document.querySelectorAll('[data-slot=\"select-item\"]'))"
        f".find(e => e.textContent.trim() === {literal(option)})"
    )
    surface.wait(f"Boolean({finder})")
    surface.evaluate(
        f"(() => {{ const target = {finder};"
        " const box = target.getBoundingClientRect();"
        " const base = {bubbles: true, cancelable: true, pointerId: 1, pointerType: 'mouse',"
        " button: 0, clientX: box.left + 4, clientY: box.top + 4};"
        " target.dispatchEvent(new PointerEvent('pointerdown', base));"
        " target.dispatchEvent(new PointerEvent('pointerup', base));"
        " target.dispatchEvent(new MouseEvent('click', base)); })()"
    )
    surface.wait(
        "(Array.from(document.querySelectorAll('[data-slot=\"select-item\"]'))"
        f".find(e => e.textContent.trim() === {literal(option)})) === undefined"
    )


def write(surface: Surface, selector: str, value: str) -> None:
    """Записать значение в поле через нативный сеттер контрола."""
    surface.evaluate(
        "(() => { const field = document.querySelector(" + literal(selector) + ");"
        " const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
        f" setter.call(field, {literal(value)});"
        " field.dispatchEvent(new Event('input', { bubbles: true })); })()"
    )


def section(surface: Surface, name: str) -> None:
    surface.click(f'nav button[aria-label="{name}"]')
    contains(surface, "h1", name)


def draft(surface: Surface) -> None:
    section(surface, "Мои слова")
    button(surface, "Добавить слово")
    shown(surface, "form input[lang=ja]")
    surface.evaluate(
        "(() => { const fields = document.querySelectorAll('form input[lang=ja]');"
        " const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;"
        " setter.call(fields[0], '来客');"
        " fields[0].dispatchEvent(new Event('input', { bubbles: true }));"
        " setter.call(fields[1], 'きゃく');"
        " fields[1].dispatchEvent(new Event('input', { bubbles: true })); })()"
    )
    shown(surface, ".tone-point")


def analysis(
    surface: Surface, query: str, status: str | None = None, mode: str | None = None
) -> str:
    result = '[data-testid="analysis-result"]'
    section(surface, "Проверка слов")
    chosen = mode or ("raw" if "{" in query else "auto")
    # Переключение режима: скрытый радиоинпут не меняет состояние по программному
    # click(), поэтому нажимается подпись нужного режима.
    surface.click(f'label[data-mode="{chosen}"]')
    surface.wait(f"{element(f'label[data-mode="{chosen}"] input')}.checked")
    write(surface, "#analysis-input" if chosen == "raw" else "#analysis-term", query)
    button(surface, "Проверить")
    if status:
        surface.wait(f"{element(result)}?.dataset.status === {literal(status)}")
    else:
        surface.wait(f"Boolean({element(result)} && {element(result)}.dataset.status !== 'found')")
    return result


def perform(surface: Surface, scenario: str, theme: str, request: str) -> None:
    shown(surface, '[data-ready="true"]')
    choose(
        surface,
        "Тема оформления",
        {
            "inherit": "Как в Anki",
            "light": "Светлая",
            "dark": "Тёмная",
        }[theme],
    )
    if theme != "inherit":
        surface.wait(f"document.documentElement.dataset.theme === {literal(theme)}")
    match scenario:
        case "appearance" | "appearance-samples":
            shown(surface, '[data-testid="appearance-preview"]')
            shown(surface, ".contour-line path")
            if scenario == "appearance-samples":
                choose(surface, "Пример предпросмотра", "物理学 · ぶつりがく")
        case "appearance-disabled":
            choose(surface, "Пример предпросмотра", "国際空港 · こくさいくうこう")
            surface.click('button[aria-label="Тональный акцент"]')
            surface.wait("!document.querySelector('.contour-line')")
            shown(surface, ".contour-mora")
        case "appearance-custom":
            surface.fill('input[aria-label="HEX: Высокий тон"]', "#ad416e")
            surface.fill('input[aria-label="HEX: Низкий тон"]', "#2759bd")
            surface.fill('input[aria-label="Толщина, точное значение"]', "8")
            surface.fill('input[aria-label="Скругление, точное значение"]', "24")
            surface.fill('input[aria-label="Отступ, точное значение"]', "32")
            surface.fill('input[aria-label="Масштаб, точное значение"]', "3")
            surface.evaluate(
                "(document.activeElement?.blur(), document.querySelector('main').scrollTop = 0)"
            )
        case "dictionaries":
            section(surface, "Словари")
            shown(surface, ".source-row")
            surface.click(".source-details summary")
        case "words" | "search-empty":
            section(surface, "Мои слова")
            shown(surface, '[data-testid="word-count"]')
            if scenario == "search-empty":
                write(
                    surface,
                    'input[aria-label="Поиск по написанию или чтению"]',
                    "見つからない項目Q",
                )
                contains(surface, ".empty", "По этому запросу ничего не найдено")
        case "editor" | "editor-variants":
            draft(surface)
            surface.click('.tone-point[aria-label^="1. きゃ — высокий"]')
            if scenario == "editor":
                button(surface, "Сохранить запись")
                contains(surface, "[data-variant] .text-destructive", "Задайте тон")
            else:
                surface.click('.tone-point[aria-label^="2. く — низкий"]')
                button(surface, "Добавить вариант")
                surface.click(
                    '[data-variant]:nth-of-type(2) .tone-point[aria-label^="1. きゃ — низкий"]'
                )
                surface.click(
                    '[data-variant]:nth-of-type(2) .tone-point[aria-label^="2. く — высокий"]'
                )
                button(surface, "Высокий", "[data-variant]:nth-of-type(2) button")
        case "analysis" | "analysis-invalid" | "analysis-missing":
            query, status, mode = {
                "analysis": (request, "found", None),
                "analysis-invalid": ("語", "invalid_input", "raw"),
                "analysis-missing": ("ぬ{来客}", None, None),
            }[scenario]
            analysis(surface, query, status, mode)
        case "close":
            surface.click('button[aria-label="Тональный акцент"]')
            surface.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:closeRequested'))")
            shown(surface, '[role="alertdialog"]')
        case "about":
            section(surface, "О дополнении")
        case _:
            raise ValueError(f"Неизвестный сценарий: {scenario}")
