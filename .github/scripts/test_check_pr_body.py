"""Регрессии контракта описания PR и доверенной проверки публикаций."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from check_pr_body import is_automation_pr, validate
from publication_fixtures import (
    CR_DELIMITER,
    CR_HEADER,
    CR_MARKER,
    CR_ROW,
    HEADINGS,
    MEASURED,
    NOT_APPLICABLE,
    NOT_MEASURED,
    body_with,
    replace_section,
    valid_body,
)

ROOT = Path(__file__).resolve().parents[2]
PR_TEMPLATE = ROOT / ".github" / "pull_request_template.md"
MEASURED_MULTIPLE = (
    MEASURED
    + """

### `stats.cold` · профиль `cold`

- Сценарий: `stats.cold` · cold · 100 запросов · n=5
- База: commit `bbbbbbbb`, проверенный результат
- Кандидат: commit `cccccccc`, проверенный результат
- Результат: время 120 ms → 110 ms (−8 %); разброс ±3 ms
- Вывод: сравнимые условия, улучшение больше разброса
- Регрессии: нет существенных
"""
)


def report_row():
    return "\n".join((CR_MARKER, CR_HEADER, CR_DELIMITER, CR_ROW))


def in_container(name, text):
    """Поместить блок в контейнер, сохранив относительные отступы строк."""
    lines = text.split("\n")
    if name == "document":
        return text
    if name == "list":
        return "\n".join(["- " + lines[0]] + ["  " + line for line in lines[1:]])
    if name == "quote":
        return "\n".join("> " + line for line in lines)
    if name == "quote-list":
        return "\n".join(["> - " + lines[0]] + [">   " + line for line in lines[1:]])
    if name == "list-quote":
        return "\n".join(["- > " + lines[0]] + ["  > " + line for line in lines[1:]])
    if name == "nested-quote":
        return "\n".join("> > " + line for line in lines)
    raise ValueError(name)


CONTAINERS = ("document", "list", "quote", "quote-list", "list-quote", "nested-quote")


class PrBodyContractTests(unittest.TestCase):
    def test_valid_and_normalized_line_endings(self):
        self.assertEqual(validate(valid_body()), [])
        self.assertEqual(validate(valid_body().replace("\n", "\r\n")), [])
        self.assertEqual(validate(valid_body().replace("\n", "\r")), [])

    def test_absent_and_hidden_headings(self):
        cases = {
            "absent": "## Что изменено\nСделано.",
            "fence": "```md\n" + valid_body() + "\n```",
            "tilde": "~~~md\n" + valid_body() + "\n~~~",
            "indent": "\n".join("    " + line for line in valid_body().split("\n")),
            "comment": "<!--\n" + valid_body() + "\n-->",
            "quote": "> " + valid_body().replace("\n", "\n> "),
            "list": "- " + valid_body().replace("\n", "\n  "),
            "html": "<div>\n" + valid_body() + "\n</div>",
            "heading-level": valid_body().replace("## Цель", "### Цель"),
        }
        for name, body in cases.items():
            with self.subTest(case=name):
                self.assertTrue(any("Цель" in error for error in validate(body)))

    def test_nested_info_string_does_not_close_fence(self):
        nested = "```text\n```md\n" + valid_body() + "\n```\n"
        self.assertTrue(any("Цель" in error for error in validate(nested)))

    def test_closing_fence_requires_bare_marker(self):
        body = "```\n" + valid_body() + "\n```python\n```\n"
        self.assertTrue(any("Цель" in error for error in validate(body)))

    def test_longer_fence_is_not_closed_by_shorter(self):
        body = "````md\n```\n" + valid_body() + "\n````"
        self.assertTrue(any("Цель" in error for error in validate(body)))

    def test_html_blocks_end_only_at_their_own_marker(self):
        for opening, closing in (
            ("<script>", "</script>"),
            ("<pre>", "</pre>"),
            ("<style>", "</style>"),
            ("<textarea>", "</textarea>"),
            ("<!--", "-->"),
            ("<?php", "?>"),
            ("<!DOCTYPE", ">"),
            ("<![CDATA[", "]]>"),
        ):
            with self.subTest(opening=opening):
                hidden = f"{opening}\n\n" + valid_body() + f"\n{closing}"
                self.assertTrue(any("Цель" in error for error in validate(hidden)), hidden)
        visible = "<script>\n</script>\n\n" + valid_body()
        self.assertEqual(validate(visible), [])

    def test_unterminated_comment_hides_rest(self):
        body = f"## Цель\nИнформация.\n<!-- {chr(10)}" + "\n\n".join(
            f"## {name}\nИнформация." for name in HEADINGS[1:]
        )
        self.assertTrue(any("Область изменений" in error for error in validate(body)))

    def test_comment_structure_follows_gfm_not_the_browser(self):
        # `--!>` завершает комментарий в HTML-парсере браузера, но не в GFM:
        # структуру определяет рендерер Markdown, а неоднозначный вход отклоняется.
        body = replace_section(valid_body(), "CI", "<!-- пояснение --!>\nФактическая информация.")
        errors = validate(body)
        self.assertTrue(any("«--!>" in error for error in errors), errors)
        self.assertTrue(any("Пустой обязательный раздел" in error for error in errors), errors)
        documented = replace_section(
            valid_body(), "CI", "<!-- пояснение -->\nФактическая информация."
        )
        self.assertEqual(validate(documented), [])

    def test_comment_marker_inside_fence_is_literal(self):
        # Внутри код-блока `<!--` — пример, а не комментарий, поэтому описанный
        # в примере заголовок не становится разделом реального описания.
        body = "```md\n<!--\n" + valid_body() + "\n-->\n```"
        self.assertEqual(len(validate(body)), len(HEADINGS))
        documented = valid_body() + "\n\n```md\n<!-- скрытый пример -->\n```"
        self.assertEqual(validate(documented), [])

    def test_inline_comment_keeps_section_text(self):
        body = replace_section(valid_body(), "CI", "<!-- пояснение -->\nФактическая информация.")
        self.assertEqual(validate(body), [])

    def test_comment_syntax_inside_inline_code_is_literal(self):
        # Буквальный `<!--` во встроенном коде не открывает скрытый блок.
        body = replace_section(
            valid_body(), "Реализация", "Маркер `<!--` и `-->` описаны в примере абзаца."
        )
        self.assertEqual(validate(body), [])

    def test_hidden_example_does_not_invalidate_document(self):
        documented = valid_body() + "\n\n```md\n<!-- скрытый пример -->\n```"
        self.assertEqual(validate(documented), [])

    def test_indented_code_keeps_comment_syntax_literal(self):
        # Четыре пробела отступа — буквальный код, а не начало комментария.
        self.assertEqual(validate("    <!--\n\n" + valid_body()), [])
        fenced = "```<!--\nпример\n```\n\n" + valid_body()
        self.assertEqual(validate(fenced), [])

    def test_nested_fence_closes_with_container_indent(self):
        for indent in ("    ", "     ", "\t"):
            with self.subTest(indent=indent):
                content = f"- Пример:\n\n{indent}```text\n{indent}Содержимое примера\n{indent}```"
                body = replace_section(valid_body(), "Реализация", content)
                self.assertEqual(validate(body), [], content)

    def test_fields_inside_list_nested_code_are_not_fields(self):
        content = "- Пример:\n\n      Статус: не применимо\n      Причина: изменена документация."
        errors = validate(body_with(content))
        self.assertTrue(any("Статус" in error for error in errors), errors)

    def test_html_block_interrupts_a_paragraph_only_where_gfm_allows(self):
        interrupts = "Описание реализации.\n<div>\n## Заголовок внутри HTML\n</div>"
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", interrupts)), [])
        complete_tag = "Описание реализации.\n<br>\nПродолжение описания."
        errors = validate(replace_section(valid_body(), "Реализация", complete_tag))
        self.assertTrue(any("переносом" in error for error in errors), errors)

    def test_setext_headings_are_recognised(self):
        for content in (
            "Дополнительный заголовок\n========================",
            "Дополнительный заголовок\n-----------------------",
            "Первая часть заголовка\nвторая часть заголовка\n---",
            "Заголовок\n=========\n\nОписание реализации.",
        ):
            with self.subTest(content=content):
                body = replace_section(valid_body(), "Реализация", content)
                self.assertEqual(validate(body), [], content)
        break_after_blank = "Факт.\n\n---\n\nЕщё факт."
        self.assertEqual(
            validate(replace_section(valid_body(), "Реализация", break_after_blank)), []
        )

    def test_lazy_list_continuation_is_not_a_paragraph_break(self):
        content = "- Начало пункта списка\nпродолжение пункта\nещё одна строка продолжения."
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", content)), [])
        separated = "- пункт списка\n\nПервая строка\nвторая строка"
        errors = validate(replace_section(valid_body(), "Реализация", separated))
        self.assertTrue(any("переносом" in error for error in errors), errors)

    def test_empty_quote_and_empty_table_are_not_content(self):
        for content in (">", "> ", "> TODO", "| | |\n| --- | --- |"):
            with self.subTest(content=content):
                errors = validate(replace_section(valid_body(), "Цель", content))
                self.assertTrue(any("заглушка" in error for error in errors), errors)

    def test_duplicate_and_reordered_headings(self):
        self.assertTrue(
            any("повторяется" in e for e in validate(valid_body() + "\n\n## Цель\nЕщё."))
        )
        first, second = "## Цель\n", "## Реализация\n"
        swapped = valid_body().replace(first, "TEMP\n").replace(second, first)
        self.assertTrue(any("порядке" in e for e in validate(swapped.replace("TEMP\n", second))))

    def test_atx_closing_hashes_are_not_part_of_heading_name(self):
        for closing in ("##", "###"):
            with self.subTest(closing=closing):
                body = "\n\n".join(
                    f"## {name} {closing}\n"
                    + (NOT_APPLICABLE if name == "Производительность" else "Факт.")
                    for name in HEADINGS
                )
                self.assertEqual(validate(body), [])

    def test_empty_and_placeholder_sections(self):
        for content in ("", "TODO", "**TODO**", "- TODO", "1. TBD", "—", "<placeholder>"):
            with self.subTest(content=content):
                body = replace_section(valid_body(), "Проверки", content)
                self.assertTrue(any("заглушка" in error for error in validate(body)), content)

    def test_fenced_content_does_not_make_section_nonempty(self):
        body = replace_section(valid_body(), "Проверки", "```md\nПример.\n```")
        self.assertTrue(any("Пустой" in error for error in validate(body)))

    def test_body_cap_counts_code_points(self):
        base = valid_body()
        self.assertLess(len(base), 10_000)
        exact = base + "😀" * (10_000 - len(base))
        self.assertEqual(validate(exact), [])
        self.assertTrue(any("10000" in error for error in validate(exact + "😀")))

    def test_paragraph_must_be_one_physical_line(self):
        body = replace_section(
            valid_body(), "Реализация", "Первая строка абзаца\nвторая строка абзаца."
        )
        self.assertTrue(any("переносом" in error for error in validate(body)), validate(body))

    def test_paragraph_rule_excludes_recognised_blocks(self):
        for content in (
            "- пункт списка\n  продолжение пункта",
            "1. первый\n2. второй",
            "Факт.\n\n- ```text\n  код\n  ```",
            "> цитата\n> продолжение",
            "Факт.\n\n```text\nпервая\nвторая\n```",
            "Факт.\n\n    первая\n    вторая",
            "| столбец | значение |\n| --- | --- |\n| один | два |",
            "Заголовок\n-----------",
        ):
            with self.subTest(content=content):
                body = replace_section(valid_body(), "Реализация", content)
                self.assertEqual(validate(body), [], content)

    def test_paragraph_rule_context_depends_on_the_block_marker(self):
        for content, expected in (
            ("Первая строка\n- пункт списка", False),
            ("Первая строка\n1. первый пункт", False),
            ("Первая строка\n2. второй пункт", True),
            ("Первая строка\n    продолжение", True),
            ("Первая строка\n| a | b |\n| три | четыре |", True),
        ):
            with self.subTest(content=content):
                body = replace_section(valid_body(), "Реализация", content)
                errors = validate(body)
                self.assertEqual(any("переносом" in error for error in errors), expected, errors)

    def test_paragraph_rule_is_checked_after_damaged_table(self):
        for content in (
            "| a | b |\nобычный абзац",
            "| a | b |\n| --- |\n| один | два |\nещё абзац",
        ):
            with self.subTest(content=content):
                body = replace_section(valid_body(), "Реализация", content)
                self.assertTrue(
                    any("переносом" in error for error in validate(body)), validate(body)
                )
        table = "| a | b |\n| --- | --- |\n| 1 |\nодна ячейка"
        body = replace_section(valid_body(), "Реализация", table)
        self.assertEqual(validate(body), [])

    def test_field_run_is_exempt_only_in_performance(self):
        fields = "Первая часть: описание изменения,\nвторая часть: продолжение описания."
        body = replace_section(valid_body(), "Реализация", fields)
        self.assertTrue(any("переносом" in error for error in validate(body)), validate(body))
        self.assertEqual(validate(body_with(NOT_APPLICABLE)), [])

    def test_quote_continuation_does_not_hide_the_next_heading(self):
        tail = "\n\n".join(
            f"## {name}\n"
            + (NOT_APPLICABLE if name == "Производительность" else f"Факт раздела {name}.")
            for name in HEADINGS[2:]
        )
        body = (
            "## Цель\nПричина изменения.\n> Текст цитаты.\n"
            "## Область изменений\nОбласть.\n\n" + tail
        )
        errors = validate(body)
        self.assertFalse(any("Отсутствует обязательный заголовок" in e for e in errors), errors)
        self.assertEqual(errors, [])

    def test_unclosed_comment_inside_a_container_is_diagnosed(self):
        # GFM завершает комментарий с контейнером, а рендерер GitHub может скрыть
        # остаток документа: конструкция неоднозначна и требует явной закрывающей «-->».
        errors = validate("> <!--\n\n" + valid_body())
        self.assertTrue(any("не закрыт до конца контейнера" in e for e in errors), errors)
        hidden = "<!--\n\n" + valid_body()
        self.assertTrue(any("Цель" in error for error in validate(hidden)))

    def test_heading_closes_the_previous_paragraph(self):
        # ATX-заголовок завершает предыдущий абзац: отступные строки после него —
        # код, а не поля «Производительности».
        parts = []
        for name in HEADINGS:
            parts.append(f"## {name}")
            if name == "Производительность":
                parts.extend(("    Статус: не применимо", "    Причина: изменена документация."))
            else:
                parts.append("Текст раздела.")
        errors = validate("\n".join(parts))
        self.assertTrue(
            any("Пустой обязательный раздел: ## Производительность" in e for e in errors),
            errors,
        )

    def test_rule_and_setext_close_the_previous_paragraph(self):
        for separator in ("---", "==="):
            with self.subTest(separator=separator):
                content = (
                    "Описание.\n"
                    f"{separator}\n"
                    "    Статус: не применимо\n"
                    "    Причина: изменена документация."
                )
                errors = validate(body_with(content))
                self.assertTrue(
                    any("нужна ровно одна строка «Статус:»" in e for e in errors), errors
                )

    def test_table_inside_a_container_does_not_supply_fields(self):
        content = (
            "| A | B |\n"
            "| --- | --- |\n"
            "| Статус | не применимо |\n"
            "| Причина | изменена документация. |"
        )
        for name in ("document", "list", "quote", "quote-list", "list-quote", "nested-quote"):
            with self.subTest(container=name):
                errors = validate(body_with(in_container(name, content)))
                self.assertTrue(
                    any("нужна ровно одна строка «Статус:»" in e for e in errors), errors
                )

    def test_nested_quote_code_and_html_are_not_section_content(self):
        for content in (
            "> > ```text\n> > Скрытый пример.\n> > ```",
            "> - <script>\n>   скрытое содержимое\n>   </script>",
            "- > <script>\n  > скрытое содержимое\n  > </script>",
        ):
            with self.subTest(content=content[:24]):
                errors = validate(replace_section(valid_body(), "Цель", content))
                self.assertTrue(any("Пустой обязательный раздел" in e for e in errors), errors)

    def test_heading_inside_a_list_does_not_open_a_paragraph(self):
        content = "- ## Заголовок\nПервая строка обычного абзаца\nвторая строка обычного абзаца."
        errors = validate(replace_section(valid_body(), "Реализация", content))
        self.assertTrue(any("переносом" in error for error in errors), errors)

    def test_block_type_by_container_matrix(self):
        hidden = (
            ("fence", "```text\nкод\n```"),
            ("indented", "    код"),
            ("html", "<script>скрыто</script>"),
            ("comment", "<!-- скрыто -->"),
            ("rule", "---"),
        )
        for name in CONTAINERS:
            for block, content in hidden:
                with self.subTest(container=name, block=block):
                    errors = validate(
                        replace_section(valid_body(), "Цель", in_container(name, content))
                    )
                    self.assertTrue(any("Пустой обязательный раздел" in e for e in errors), errors)
            for block, content in (
                ("paragraph", "Видимый текст."),
                ("setext", "Видимый текст.\n==="),
                ("table", "| A | B |\n| --- | --- |\n| 1 | 2 |"),
            ):
                with self.subTest(container=name, block=block):
                    self.assertEqual(
                        validate(
                            replace_section(valid_body(), "Цель", in_container(name, content))
                        ),
                        [],
                    )

    def test_heading_inside_a_container_is_not_structure(self):
        for name in ("list", "quote", "quote-list", "list-quote", "nested-quote"):
            with self.subTest(container=name):
                body = valid_body().replace("## Цель", in_container(name, "## Цель"), 1)
                errors = validate(body)
                self.assertTrue(
                    any("Отсутствует обязательный заголовок: ## Цель" in e for e in errors),
                    errors,
                )

    def test_container_fields_matrix(self):
        content = "Статус: не применимо\nПричина: изменена документация."
        for name in CONTAINERS:
            with self.subTest(container=name):
                if name in ("document", "list"):
                    self.assertEqual(validate(body_with(in_container(name, content))), [])
                else:
                    errors = validate(body_with(in_container(name, content)))
                    self.assertTrue(
                        any("нужна ровно одна строка «Статус:»" in e for e in errors), errors
                    )

    def test_unterminated_list_fence_does_not_capture_outer_structure(self):
        # Вложенное ограждение завершается вместе с пунктом списка, а внешний
        # заголовок обрабатывается в действительном контексте.
        unfenced = '- Пример:\n\n  ```python\n  print("example")'
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", unfenced)), [])
        fake_heading = "- Пример:\n\n  ```md\n  ## Цель\n  Подделка."
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", fake_heading)), [])

    def test_html_after_list_marker_does_not_supply_performance_fields(self):
        for content in (
            "- <script>\n  Статус: не применимо\n  Причина: изменена документация.\n  </script>",
            "- пункт\n  <div>\n  Статус: не применимо\n  Причина: изменена документация.\n  </div>",
            "- <br>\n  Статус: не применимо\n  Причина: изменена документация.",
            "- <span>\n  Статус: не применимо\n  Причина: изменена документация.",
        ):
            with self.subTest(content=content):
                errors = validate(body_with(content + "\n\nФактическое описание."))
                self.assertTrue(any("Статус" in error for error in errors), errors)
        visible = body_with("- <script>\n  Статус: не применимо\n  </script>\n" + NOT_APPLICABLE)
        self.assertEqual(validate(visible), [])

    def test_list_marker_spacing_sets_the_container_content_start(self):
        # 1–4 пробела после маркера задают содержимое пункта, пять и более —
        # отступный код, который полей не поставляет.
        for content in (
            "-     Статус: не применимо\n      Причина: изменена документация.",
            "-     <script>\n      скрыто",
        ):
            with self.subTest(content=content):
                errors = validate(body_with(content))
                self.assertTrue(any("Производительность" in e for e in errors), errors)
        accepted = "-    Статус: не применимо\n     Причина: изменена документация."
        self.assertEqual(validate(body_with(accepted)), [])

    def test_hidden_html_after_list_marker_does_not_supply_structure(self):
        content = (
            "- пункт\n\n  <div>\n  ## Цель\n  | поле | значение |\n  | --- | --- |\n\n"
            "Фактическая реализация."
        )
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", content)), [])

    def test_unterminated_nested_block_ends_with_its_container(self):
        # Выход из пункта завершает HTML-блок или комментарий без терминатора,
        # поэтому внешний заголовок снова виден.
        for content in (
            "- <script>\n  скрыто\n\n## Проверки\nПодделка.",
            "- <!--\n  скрыто\n\n## Проверки\nПодделка.",
        ):
            with self.subTest(content=content[:20]):
                errors = validate(replace_section(valid_body(), "Реализация", content))
                self.assertTrue(any("повторяется" in e and "Проверки" in e for e in errors), errors)

    def test_quote_with_only_hidden_comment_is_empty(self):
        for content in (
            ">\n> <!-- Скрытый комментарий -->",
            ">\n> <!--\n> Скрытый комментарий\n> -->",
            "> <!-- Скрытый комментарий -->",
        ):
            with self.subTest(content=content):
                errors = validate(replace_section(valid_body(), "Цель", content))
                self.assertTrue(any("Пустой обязательный раздел" in e for e in errors), errors)

    def test_quote_text_is_content_but_not_structure(self):
        self.assertEqual(
            validate(replace_section(valid_body(), "Цель", "> Видимый <!-- скрыто --> текст.")),
            [],
        )
        hidden_fields = body_with("> Статус: не применимо\n> Причина: текст причины.")
        self.assertTrue(any("Производительность" in e for e in validate(hidden_fields)))
        hidden_heading = valid_body().replace("## Цель", "> ## Цель", 1)
        errors = validate(hidden_heading)
        self.assertTrue(any("Отсутствует обязательный заголовок: ## Цель" in e for e in errors))

    def test_nested_containers_do_not_leak_into_the_outer_document(self):
        for content in (
            "- Внешний пункт\n  - Внутренний пункт\n\n    ```text\n    код\n\n"
            "  Продолжение внешнего пункта\n\nФактическая реализация.",
            "- Внешний пункт\n  - Внутренний пункт\n\n    <div>\n    скрыто\n\n"
            "  Продолжение внешнего пункта\n\nФактическая реализация.",
        ):
            with self.subTest(content=content[:40]):
                self.assertEqual(validate(replace_section(valid_body(), "Реализация", content)), [])

    def test_prose_after_a_nested_block_is_outside_the_container(self):
        for content in (
            "- Пункт\n\n  ```text\n  код\n  ```\n\nПервая строка\nвторая строка.",
            "> ```text\n> код\n> ```\n\nПервая строка\nвторая строка.",
        ):
            with self.subTest(content=content[:40]):
                errors = validate(replace_section(valid_body(), "Реализация", content))
                self.assertTrue(any("переносом" in error for error in errors), errors)

    def test_fenced_heading_inside_a_quote_is_not_structure(self):
        content = "> ```md\n> ## Цель\n> ```\n\nФактическая реализация."
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", content)), [])

    def test_quote_laziness_applies_only_to_paragraph_continuation(self):
        # Абзац вложенного в цитату пункта продолжается лениво, поэтому поля из
        # цитаты не извлекаются.
        hidden = body_with("> - пункт\nСтатус: не применимо\nПричина: причина.")
        self.assertTrue(any("Производительность" in e for e in validate(hidden)))
        nested = "> 1. > Текст\nленивое продолжение"
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", nested)), [])
        # После цитаты с заголовком ленивого продолжения нет: строки вне цитаты
        # видны и поставляют настоящие поля.
        after_heading = body_with("> # Заголовок\nСтатус: не применимо\nПричина: причина.")
        self.assertEqual(validate(after_heading), [])
        after_fence = body_with(
            "> Текст\n> ```\n> код\n> ```\nСтатус: не применимо\nПричина: причина."
        )
        self.assertEqual(validate(after_fence), [])
        after_html = body_with("> Текст\n> <![CDATA[x]]>\nСтатус: не применимо\nПричина: причина.")
        self.assertEqual(validate(after_html), [])
        after_setext = body_with("> Заголовок\n> ===\nСтатус: не применимо\nПричина: причина.")
        self.assertEqual(validate(after_setext), [])

    def test_performance_three_statuses(self):
        for performance in (NOT_APPLICABLE, MEASURED, NOT_MEASURED):
            with self.subTest(performance=performance[:20]):
                self.assertEqual(validate(body_with(performance)), [])

    def test_performance_requires_one_known_status(self):
        for performance in (
            "Измерения выполнены.",
            "Статус: N/A",
            "Статус: готово",
            "Статус: НЕ ПРИМЕНИМО\nПричина: текст причины.",
            NOT_APPLICABLE + "\nСтатус: измерено",
            "<!-- Статус: не применимо -->\nПричина: выполнены только тексты.",
        ):
            with self.subTest(performance=performance[:20]):
                self.assertTrue(
                    any("Статус" in error for error in validate(body_with(performance)))
                )

    def test_not_applicable_needs_concrete_reason(self):
        for performance in (
            "Статус: не применимо\nПричина:",
            "Статус: не применимо\nПричина: N/A",
            "Статус: не применимо\nПричина: не применимо",
            "Статус: не применимо\nПричина: <причина>",
            "Статус: не применимо\nПричина: текст причины.\nПричина: другой текст.",
        ):
            with self.subTest(performance=performance):
                self.assertTrue(
                    any("причины" in error for error in validate(body_with(performance)))
                )

    def test_not_measured_needs_all_fields(self):
        for line in (
            "Причина:",
            "Диагностика:",
            "Доказательство производительности:",
        ):
            with self.subTest(line=line):
                broken = "\n".join(x for x in NOT_MEASURED.splitlines() if not x.startswith(line))
                self.assertTrue(validate(body_with(broken)))
        for claimed in (
            NOT_MEASURED.replace("отсутствует", "есть"),
            NOT_MEASURED + "\nДоказательство производительности: имеется",
            NOT_MEASURED + "\nДиагностика: второй запуск",
        ):
            with self.subTest(claimed=claimed[-40:]):
                self.assertTrue(validate(body_with(claimed)))

    def test_measured_requires_every_field_and_numeric_unit(self):
        for name in ("Сценарий", "База", "Кандидат", "Результат", "Вывод", "Регрессии"):
            with self.subTest(name=name):
                missing = "\n".join(
                    line for line in MEASURED.splitlines() if not line.startswith("- " + name + ":")
                )
                self.assertTrue(any(name in error for error in validate(body_with(missing))), name)
        bad = MEASURED.replace("100 ms → 80 ms (−20 %); разброс ±2 ms", "вроде быстрее")
        self.assertTrue(any("числового" in error for error in validate(body_with(bad))))
        duplicated = MEASURED.replace(
            "- Вывод: сравнимые условия, улучшение больше разброса",
            "- Вывод: одно\n- Вывод: другое",
        )
        self.assertTrue(any("Вывод" in error for error in validate(body_with(duplicated))))

    def test_measured_scenarios_are_independent(self):
        mixed = MEASURED.replace("###", "- Сценарий: первый\n\n###")
        self.assertTrue(any("Регрессии" in p for p in validate(body_with(mixed))))
        secondary = "\n### `stats.cold` · профиль `cold`\n- Сценарий: `stats.cold`"
        problems = validate(body_with(MEASURED + secondary))
        self.assertTrue(any("stats.cold" in p and "Регрессии" in p for p in problems), problems)
        single = MEASURED.replace("### `lookup.batch` · профиль `warm`\n\n", "")
        self.assertEqual(validate(body_with(single)), [])

    def test_performance_fields_ignore_hidden_and_tabular_text(self):
        hidden = "    Статус: не применимо\n    Причина: изменена документация."
        cases = {
            "indented": hidden,
            "fenced": "```text\n" + hidden + "\n```",
            "html": "<div>\n" + hidden + "\n</div>",
            "quote": "> Статус: не применимо\n> Причина: изменена документация.",
            "table": "| поле | значение |\n| --- | --- |\n| Статус: не применимо | — |",
            "bare-table": "поле | значение\n--- | ---\nСтатус: не применимо | —",
        }
        for name, performance in cases.items():
            with self.subTest(case=name):
                errors = validate(body_with(performance))
                self.assertTrue(any("Производительность" in error for error in errors), errors)

    def test_performance_field_forms_in_lists_and_emphasis(self):
        for performance in (
            "Статус: **не применимо**\n- **Причина:** изменена документация, код не затронут.",
            "**Статус:** не применимо\n- **Причина:** перевод README, код и сборка не меняются.",
            "Статус: не применимо\nПричина: изменена только документация.\n\n"
            "```text\nСтатус: измерено\n```",
        ):
            with self.subTest(performance=performance[:30]):
                self.assertEqual(validate(body_with(performance)), [])

    def test_implicit_reference_pairs(self):
        invalid = (
            "`#123``",
            "``#123`",
            "#123",
            "owner/repo#123",
            "См. #123.",
            "См. owner/repo#123.",
        )
        for text in invalid:
            with self.subTest(text=text):
                body = replace_section(valid_body(), "Реализация", text)
                self.assertTrue(any("неявная ссылка" in e for e in validate(body)), text)
        allowed = (
            "№123",
            r"\#123",
            "`#123`",
            "``код ` #123``",
            "[PR №15](https://github.com/FlandreXXX/anki-toolkit/pull/15)",
            "[#123](https://github.com/FlandreXXX/anki-toolkit/issues/123)",
            "https://example.com/path#123",
            "C#7 и # отдельно",
        )
        for text in allowed:
            with self.subTest(text=text):
                body = replace_section(valid_body(), "Реализация", text)
                self.assertEqual(validate(body), [], text)

    def test_damaged_and_valid_gfm_tables(self):
        for table in (
            "| a | b |\n| --- |\n| 1 |",
            "| --- | --- |\n| 1 | 2 |",
        ):
            with self.subTest(table=table):
                body = replace_section(valid_body(), "Реализация", table)
                self.assertTrue(any("разделитель" in e for e in validate(body)), validate(body))
        valid = "| a | b | c |\n| --- | --- | --- |\n| 1 |"
        self.assertEqual(validate(replace_section(valid_body(), "Реализация", valid)), [])

    def test_nested_list_fences_do_not_supply_sections(self):
        nested = (
            "- ```markdown\n"
            + "\n".join("  " + line for line in valid_body().split("\n"))
            + "\n  ```"
        )
        self.assertTrue(any("Цель" in e for e in validate(nested)))

    def test_bot_exception_uses_actual_account_and_branch(self):
        def payload(login, branch):
            return {"pull_request": {"user": {"login": login}, "head": {"ref": branch}}}

        self.assertTrue(is_automation_pr(payload("renovate[bot]", "renovate/python-3.x")))
        self.assertFalse(is_automation_pr(payload("someone", "renovate/fake")))
        self.assertFalse(is_automation_pr(payload("renovate[bot]", "feat/other")))
        self.assertFalse(is_automation_pr(payload("Renovate[bot]", "renovate/x")))
        for broken in (
            {},
            {"pull_request": None},
            {"pull_request": {"user": 5, "head": {"ref": "renovate/x"}}},
            {"pull_request": {"user": {"login": "renovate[bot]"}, "head": 5}},
            {"pull_request": {"user": {"login": 5}, "head": {"ref": "renovate/x"}}},
            {"pull_request": {"user": {"login": "renovate[bot]"}, "head": {"ref": 5}}},
        ):
            with self.subTest(payload=broken), self.assertRaises(ValueError):
                is_automation_pr(broken)


class PullRequestTemplateTests(unittest.TestCase):
    def filled_template(self, performance: str) -> str:
        lines = []
        for line in PR_TEMPLATE.read_text(encoding="utf-8").splitlines():
            lines.append(line)
            if line.startswith("## "):
                name = line[3:]
                lines.append(
                    performance
                    if name == "Производительность"
                    else f"Содержательная информация для раздела «{name}»."
                )
        return "\n".join(lines)

    def test_template_itself_is_not_a_filled_description(self):
        errors = validate(PR_TEMPLATE.read_text(encoding="utf-8"))
        self.assertTrue(any("Пустой обязательный раздел" in error for error in errors), errors)
        self.assertTrue(
            any("Пустой обязательный раздел: ## Производительность" in error for error in errors),
            errors,
        )

    def test_template_hints_name_required_performance_fields(self):
        text = PR_TEMPLATE.read_text(encoding="utf-8")
        performance = text.split("## Производительность", 1)[1].split("\n## ", 1)[0]
        for name in ("Сценарий:", "База:", "Кандидат:", "Результат:", "Вывод:", "Регрессии:"):
            self.assertIn(name, performance)
        for fragment in (
            "единиц",
            "###",
            "Причина:",
            "Диагностика:",
            "Доказательство производительности: отсутствует",
            "измерено",
            "не применимо",
            "не измерено",
        ):
            self.assertIn(fragment, performance)
        self.assertIn("<!--", performance)
        self.assertIn("-->", performance)

    def test_filled_template_passes_validator_for_each_status(self):
        for name, performance in (
            ("не применимо", NOT_APPLICABLE),
            ("не измерено", NOT_MEASURED),
            ("измерено", MEASURED),
            ("несколько сценариев", MEASURED_MULTIPLE),
        ):
            with self.subTest(status=name):
                self.assertEqual(validate(self.filled_template(performance)), [])


class CommandLineTests(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name("check_pr_body.py")), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def write_event(self, directory, payload):
        event = Path(directory) / "event.json"
        event.write_text(json.dumps(payload), encoding="utf-8")
        return event

    def event_payload(self, body: str | None) -> dict:
        return {
            "action": "edited",
            "pull_request": {
                "body": body,
                "user": {"login": "someone"},
                "head": {"ref": "feat/x"},
            },
        }

    def test_body_file_and_event_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "body.md"
            path.write_text(valid_body(), encoding="utf-8")
            self.assertEqual(self.run_script("--body-file", str(path)).returncode, 0)
            event = self.write_event(tmp, self.event_payload(valid_body()))
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 0)
            event = self.write_event(tmp, self.event_payload(body="## Цель\nТолько цель."))
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 1)
            event = self.write_event(tmp, self.event_payload(body=None))
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 1)

    def test_bot_event_is_validated_before_the_exception(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = {
                "pull_request": {
                    "body": "",
                    "user": {"login": "renovate[bot]"},
                    "head": {"ref": "renovate/python"},
                }
            }
            event = self.write_event(tmp, payload)
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 0)
            payload["pull_request"]["head"]["ref"] = "feat/not-renovate"
            event = self.write_event(tmp, payload)
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 1)
            payload["pull_request"]["head"]["ref"] = "renovate/python"
            payload["pull_request"]["body"] = 5
            event = self.write_event(tmp, payload)
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 2)
            event = self.write_event(tmp, {"action": "edited"})
            result = self.run_script("--event-path", str(event))
            self.assertEqual(result.returncode, 2)
            self.assertIn("pull_request", result.stderr)

    def test_malformed_event_values_are_not_a_verdict(self):
        def body_number(payload):
            payload["pull_request"]["body"] = 5

        def body_list(payload):
            payload["pull_request"]["body"] = []

        def body_object(payload):
            payload["pull_request"]["body"] = {"markdown": "текст"}

        def body_false(payload):
            payload["pull_request"]["body"] = False

        def user_number(payload):
            payload["pull_request"]["user"] = 5

        def head_number(payload):
            payload["pull_request"]["head"] = 5

        def login_number(payload):
            payload["pull_request"]["user"]["login"] = 5

        def ref_number(payload):
            payload["pull_request"]["head"]["ref"] = 5

        def payload_is_list(payload):
            payload.clear()
            payload.update([])

        for mutate in (
            body_number,
            body_list,
            body_object,
            body_false,
            user_number,
            head_number,
            login_number,
            ref_number,
            payload_is_list,
        ):
            with self.subTest(case=mutate.__name__):
                payload = self.event_payload(valid_body())
                mutate(payload)
                with tempfile.TemporaryDirectory() as tmp:
                    event = self.write_event(tmp, payload)
                    result = self.run_script("--event-path", str(event))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_missing_file_is_not_a_validation_success(self):
        self.assertEqual(self.run_script("--body-file", "missing-body.md").returncode, 2)


class TrustedBoundaryTests(unittest.TestCase):
    """Доверенный процесс исполняет только модули из base, а не из head.

    Это локальная имитация разрешения импортов, а не живой запуск GitHub Actions.
    """

    MODULES = ("check_coderabbit_comment.py", "check_pr_body.py", "markdown_subset.py")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.root = root
        self.base_scripts = root / "base" / ".github" / "scripts"
        self.head_scripts = root / "head" / ".github" / "scripts"
        shim = root / "shim"
        for directory in (self.base_scripts, self.head_scripts, shim):
            directory.mkdir(parents=True)
        for name in self.MODULES:
            for directory in (self.base_scripts, self.head_scripts):
                shutil.copy(Path(__file__).with_name(name), directory / name)
        (shim / "sitecustomize.py").write_text(
            """\
import atexit
import io
import json
import os
import socket
import sys
import urllib.request
from pathlib import Path

def no_network(*args, **kwargs):
    raise AssertionError("Доступ к сети запрещён")
socket.socket.connect = no_network
socket.socket.connect_ex = no_network
socket.create_connection = no_network
socket.getaddrinfo = no_network

fixture = json.loads(Path(os.environ["API_FIXTURE"]).read_text(encoding="utf-8"))
requests = []
provenance = {}

class Response(io.BytesIO):
    status = 200
    headers = {}

class Opener:
    def open(self, request, timeout):
        provenance["entry"] = getattr(sys.modules["__main__"], "__file__", None)
        for module in ("check_pr_body", "markdown_subset"):
            provenance[module] = getattr(sys.modules.get(module), "__file__", None)
        url = request.full_url
        requests.append(url)
        if request.get_header("Authorization") != "Bearer test-token" or timeout != 30:
            raise AssertionError("Неожиданный запрос")
        if url.endswith("/pulls/17"):
            data = fixture["pr"]
        elif url.endswith("/issues/17/comments?per_page=100&page=1"):
            data = fixture["comments"]
        else:
            raise AssertionError("Неожиданный URL API: " + url)
        return Response(json.dumps(data).encode("utf-8"))

urllib.request.build_opener = lambda *args: Opener()

def record():
    Path(os.environ["TRACE_PATH"]).write_text(
        json.dumps({**provenance, "requests": requests}), encoding="utf-8"
    )

atexit.register(record)
""",
            encoding="utf-8",
        )
        self.sha = "a" * 40
        event = root / "event.json"
        event.write_text(
            json.dumps(
                {
                    "repository": {"full_name": "owner/repo"},
                    "pull_request": {"number": 17, "head": {"sha": self.sha}},
                }
            ),
            encoding="utf-8",
        )
        self.fixture = root / "api.json"
        self.trace = root / "trace.json"
        self.env = dict(os.environ)
        self.env.update(
            {
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": os.pathsep.join((str(shim), str(self.head_scripts))),
                "GITHUB_REPOSITORY": "owner/repo",
                "PR_NUMBER": "17",
                "GITHUB_TOKEN": "test-token",
                "GITHUB_EVENT_PATH": str(event),
                "API_FIXTURE": str(self.fixture),
                "TRACE_PATH": str(self.trace),
            }
        )
        self.pr = {
            "number": 17,
            "user": {"id": 1, "login": "someone"},
            "head": {"ref": "feat/x", "sha": self.sha},
            "body": valid_body(),
        }
        self.comment = {
            "id": 1,
            "user": {"id": 1},
            "body": report_row(),
        }

    def run_case(self, body, current_comment, cwd="base"):
        self.fixture.write_text(
            json.dumps({"pr": {**self.pr, "body": body}, "comments": [current_comment]}),
            encoding="utf-8",
        )
        if self.trace.exists():
            self.trace.unlink()
        return subprocess.run(
            [sys.executable, ".github/scripts/check_coderabbit_comment.py"],
            cwd=self.root / cwd,
            env=self.env,
            capture_output=True,
            text=True,
        )

    def assert_base_provenance(self, result):
        provenance = json.loads(self.trace.read_text(encoding="utf-8"))
        self.assertIsNotNone(provenance["entry"], result.stderr)
        self.assertEqual(
            Path(provenance["entry"]).resolve(),
            self.base_scripts / "check_coderabbit_comment.py",
        )
        for module in ("check_pr_body", "markdown_subset"):
            self.assertIsNotNone(provenance[module], result.stderr)
            self.assertEqual(
                Path(provenance[module]).resolve(),
                self.base_scripts / f"{module}.py",
            )
        self.assertEqual(
            provenance["requests"],
            [
                "https://api.github.com/repos/owner/repo/pulls/17",
                "https://api.github.com/repos/owner/repo/issues/17/comments?per_page=100&page=1",
                "https://api.github.com/repos/owner/repo/pulls/17",
                "https://api.github.com/repos/owner/repo/issues/17/comments?per_page=100&page=1",
            ],
        )

    def cases(self):
        return (
            ("valid", valid_body(), self.comment, 0, ""),
            (
                "invalid_body",
                "## Цель\nТолько цель.",
                self.comment,
                1,
                "Отсутствует обязательный",
            ),
            (
                "invalid_comment",
                valid_body(),
                {**self.comment, "body": CR_MARKER + "\nнет таблицы"},
                1,
                "заголовок накопительной таблицы",
            ),
        )

    def replace(self, directory, name, content):
        (directory / name).write_text(content, encoding="utf-8")

    def test_replaced_head_modules_do_not_change_the_trusted_result(self):
        baseline = {}
        for name, body, current_comment, status, diagnostic in self.cases():
            with self.subTest(case=name, head="original"):
                result = self.run_case(body, current_comment)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assert_base_provenance(result)
                baseline[name] = (result.returncode, result.stdout, result.stderr)

        for name, content in (
            ("check_coderabbit_comment.py", "print('ТОЧКА ВХОДА HEAD ВЫПОЛНЕНА')\n"),
            ("check_pr_body.py", "raise RuntimeError('ВАЛИДАТОР HEAD ИМПОРТИРОВАН')\n"),
            ("markdown_subset.py", "raise RuntimeError('РАЗБОР HEAD ИМПОРТИРОВАН')\n"),
        ):
            self.replace(self.head_scripts, name, content)

        for name, body, current_comment, _, _ in self.cases():
            with self.subTest(case=name, head="replaced"):
                result = self.run_case(body, current_comment)
                self.assertEqual((result.returncode, result.stdout, result.stderr), baseline[name])
                self.assert_base_provenance(result)

        entry = self.run_case(valid_body(), self.comment, cwd="head")
        self.assertEqual(entry.returncode, 0, entry.stderr)
        self.assertIn("ТОЧКА ВХОДА HEAD ВЫПОЛНЕНА", entry.stdout)

        for name in ("check_coderabbit_comment.py", "check_pr_body.py"):
            shutil.copy(self.base_scripts / name, self.head_scripts / name)
        replacement = self.run_case(valid_body(), self.comment, cwd="head")
        self.assertNotEqual(replacement.returncode, 0, replacement.stdout)
        self.assertIn("РАЗБОР HEAD ИМПОРТИРОВАН", replacement.stderr)


if __name__ == "__main__":
    unittest.main()
