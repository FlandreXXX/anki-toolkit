"""Действия пользователя, общие для Chromium и AnkiWebView."""

import json
from typing import Any, Protocol

SCENARIOS = {
    "appearance": "Оформление",
    "appearance-disabled": "Отключённый модуль и длинное чтение",
    "appearance-custom": "Цвета и крайние значения",
    "dictionaries": "Словари и сведения об источнике",
    "words": "Мои слова",
    "search-empty": "Поиск без результатов",
    "editor": "Незавершённый редактор",
    "editor-variants": "Независимые варианты графика",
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


def select(surface: Surface, selector: str, value: str) -> None:
    node = element(selector)
    surface.evaluate(
        f"(() => {{ const e = {node}; e.value = {literal(value)}; "
        "e.dispatchEvent(new Event('change', {bubbles:true})); })()"
    )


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


def section(surface: Surface, name: str) -> None:
    surface.click(f'nav button[aria-label="{name}"]')
    contains(surface, "h1", name)


def draft(surface: Surface) -> None:
    section(surface, "Мои слова")
    button(surface, "Добавить слово")
    surface.fill(".editor-fields label:first-child input", "来客")
    surface.fill(".editor-fields label:nth-child(2) input", "きゃく")
    shown(surface, ".tone-point")


def analysis(surface: Surface, query: str, status: str | None = None) -> str:
    result = '[data-testid="analysis-result"]'
    old = surface.evaluate(f"{element(result)}?.outerHTML ?? ''")
    section(surface, "Проверка слов")
    surface.fill("#analysis-input", query)
    button(surface, "Проверить")
    if status:
        shown(surface, f'{result}[data-status="{status}"]')
    else:
        surface.wait(
            f"Boolean({element(result)} && {element(result)}.outerHTML !== {literal(old)})"
        )
    return result


def perform(surface: Surface, scenario: str, theme: str, request: str) -> None:
    shown(surface, '[data-ready="true"]')
    select(surface, 'select[aria-label="Тема оформления"]', theme)
    if theme != "inherit":
        surface.wait(f"document.documentElement.dataset.theme === {literal(theme)}")
    match scenario:
        case "appearance":
            shown(surface, '[data-testid="appearance-preview"]')
        case "appearance-disabled":
            select(surface, 'select[aria-label="Пример предпросмотра"]', "2")
            surface.click(".switch input")
            assert not surface.evaluate("document.querySelector('.preview .plot')")
        case "appearance-custom":
            surface.fill('input[aria-label="HEX: Высокий тон"]', "#ad416e")
            surface.fill('input[aria-label="HEX: Низкий тон"]', "#2759bd")
            surface.fill('input[aria-label="Толщина, точное значение"]', "8")
            surface.fill('input[aria-label="Скругление, точное значение"]', "24")
            surface.fill('input[aria-label="Отступ, точное значение"]', "32")
            surface.fill('input[aria-label="Масштаб, точное значение"]', "300")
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
                surface.fill(".search input", "見つからない項目Q")
                contains(surface, ".empty", "По этому запросу ничего не найдено")
        case "editor" | "editor-variants":
            draft(surface)
            surface.click('.tone-point[aria-label^="1. きゃ — высокий"]')
            if scenario == "editor":
                button(surface, "Сохранить запись")
                contains(surface, ".variant .error", "Задайте тон")
            else:
                surface.click('.tone-point[aria-label^="2. く — низкий"]')
                button(surface, "Добавить вариант")
                surface.click('.variant:nth-of-type(2) .tone-point[aria-label^="1. きゃ — низкий"]')
                surface.click('.variant:nth-of-type(2) .tone-point[aria-label^="2. く — высокий"]')
                button(surface, "Высокий", ".variant:nth-of-type(2) button")
        case "analysis":
            analysis(surface, request, "found")
        case "analysis-invalid":
            analysis(surface, "語", "invalid_input")
        case "analysis-missing":
            analysis(surface, "ぬ{来客}")
        case "close":
            surface.click(".switch input")
            surface.evaluate("window.dispatchEvent(new CustomEvent('anki-toolkit:closeRequested'))")
            shown(surface, '[role="alertdialog"]')
        case "about":
            section(surface, "О дополнении")
        case _:
            raise ValueError(f"Неизвестный сценарий: {scenario}")
