"""Общие литералы контрактов публикации для обоих наборов регрессий.

Значения заданы здесь независимо от проверяемой реализации: тесты не выводят
ожидаемый формат из кода валидаторов и общего разбора Markdown. Помощник не
содержит проверок и не собирается discovery как тест.
"""

CR_MARKER = "<!-- coderabbit-disposition -->"
CR_COLUMNS = (
    "Итерация / reviewed HEAD",
    "Уровень",
    "Файл",
    "Влияние",
    "Решение",
    "Исправление",
)
CR_HEADER = "| " + " | ".join(CR_COLUMNS) + " |"
CR_DELIMITER = "| " + " | ".join(["---"] * len(CR_COLUMNS)) + " |"
CR_ROW = "| 1 · `01234567` | — | — | 0 замечаний | clean | — |"

HEADINGS = (
    "Цель",
    "Область изменений",
    "Реализация",
    "Проверки",
    "Производительность",
    "CI",
    "Готовность",
    "Ограничения",
)

NOT_APPLICABLE = (
    "Статус: не применимо\n"
    "Причина: изменены только тексты постоянных инструкций, исполняемый код не затронут."
)

MEASURED = """Статус: измерено

### `lookup.batch` · профиль `warm`

- Сценарий: `lookup.batch` · warm · 1000 запросов · n=10
- База: commit `bbbbbbbb`, проверенный результат
- Кандидат: commit `cccccccc`, проверенный результат
- Результат: время 100 ms → 80 ms (−20 %); разброс ±2 ms
- Вывод: сравнимые условия, улучшение больше разброса
- Регрессии: нет существенных
"""

NOT_MEASURED = """Статус: не измерено

Причина: `lookup.batch` · `warm`: Docker недоступен в окружении исполнителя
Диагностика: benchmark-runner check вернул код 5, прогонов 0
Доказательство производительности: отсутствует
"""


def body_with(performance: str = NOT_APPLICABLE) -> str:
    """Валидное описание со всеми обязательными разделами."""
    return "\n\n".join(
        f"## {name}\n"
        + (
            performance
            if name == "Производительность"
            else f"Содержательная фактическая информация для раздела {name}."
        )
        for name in HEADINGS
    )


def valid_body() -> str:
    return body_with()


def replace_section(body: str, name: str, content: str) -> str:
    """Заменить содержимое раздела, сохранив заголовок и порядок разделов."""
    marker = f"## {name}\n"
    start = body.index(marker) + len(marker)
    end = body.index("\n\n", start) if "\n\n" in body[start:] else len(body)
    return body[:start] + content + body[end:]


def report(*rows: str) -> str:
    """Отчёт из маркера, канонического заголовка и перечисленных строк."""
    return "\n".join((CR_MARKER, CR_HEADER, CR_DELIMITER, *rows))
