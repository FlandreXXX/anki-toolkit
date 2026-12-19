"""Регрессии формата, истории и сетевого режима отчёта CodeRabbit."""

import copy
import http.client
import io
import json
import tempfile
import traceback
import unittest
import urllib.error
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

import check_coderabbit_comment as check
from publication_fixtures import (
    CR_DELIMITER,
    CR_HEADER,
    CR_MARKER,
    CR_ROW,
    report,
    valid_body,
)

SHA = "a" * 40
REPO = "example/project"
NUMBER = 7
MARKED = report(CR_ROW)


def comment(identifier, author=1, body=MARKED):
    return {"id": identifier, "user": {"id": author, "login": "any-name"}, "body": body}


def pr():
    return {
        "number": NUMBER,
        "user": {"id": 1, "login": "author"},
        "head": {"sha": SHA, "ref": "feature/example"},
        "body": valid_body(),
    }


def event():
    return {
        "repository": {"full_name": REPO},
        "pull_request": {"number": NUMBER, "head": {"sha": SHA}, "body": "устаревшее описание"},
    }


def link(page, host="api.github.com", path=None):
    path = path or f"/repos/{REPO}/issues/{NUMBER}/comments"
    return f'<https://{host}{path}?per_page=100&page={page}>; rel="next"'


class ReportFormatTests(unittest.TestCase):
    def test_valid_absent_and_accumulated(self):
        self.assertEqual(check.validate_comments([], 1), [])
        rows = (
            "| 1 · `01234567` | major | `a.py` | эффект | confirmed | исправлено |",
            "| 1 · `01234567` | minor | `b.py` | эффект | false positive | — |",
            "| 2 · `89abcdef` | — | — | 0 замечаний | clean | — |",
        )
        self.assertEqual(check.validate_comment(report(*rows)), [])

    def test_clean_row_shape(self):
        self.assertEqual(
            check.validate_comment(report("| 1 · `01234567` | — | — | 0 замечаний | clean | — |")),
            [],
        )
        for row in (
            "| 1 · `01234567` | major | — | 0 замечаний | clean | — |",
            "| 1 · `01234567` | — | — | 1 замечание | clean | — |",
            "| 1 · `01234567` | — | — | 0 замечаний | clean | `01234567` |",
        ):
            with self.subTest(row=row):
                self.assertTrue(check.validate_comment(report(row)))

    def test_clean_occupies_whole_iteration(self):
        rows = (
            "| 1 · `01234567` | — | — | 0 замечаний | clean | — |",
            "| 1 · `01234567` | major | `a.py` | эффект | confirmed | fix |",
        )
        self.assertTrue(any("clean" in e for e in check.validate_comment(report(*rows))))

    def test_marker_must_be_unique_own_line_and_visible(self):
        visible = "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW))
        for body in (
            report(CR_ROW) + "\n\n" + CR_MARKER,
            "```\n" + report(CR_ROW) + "\n```",
            "<!--\n" + CR_MARKER + "\n-->\n" + visible,
            "<!--\n" + CR_MARKER + "\n--!>\n" + visible,
            "> " + CR_MARKER + "\n" + visible,
            "    " + CR_MARKER + "\n" + visible,
            "<div>\n" + CR_MARKER + "\n</div>\n" + visible,
        ):
            with self.subTest(body=body[:40]):
                self.assertTrue(check.validate_comment(body), body)

    def test_hidden_constructs_do_not_supply_the_table(self):
        visible = "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW))
        for body in (
            CR_MARKER + "\n<script>\n\n" + visible + "\n</script>",
            CR_MARKER + "\n<pre>\n\n" + visible + "\n</pre>",
            CR_MARKER + "\n<style>\n\n" + visible + "\n</style>",
            CR_MARKER + "\n<textarea>\n\n" + visible + "\n</textarea>",
            CR_MARKER + "\n<?php\n\n" + visible + "\n?>",
            CR_MARKER + "\n<!DOCTYPE\n\n" + visible + "\n>",
            CR_MARKER + "\n<![CDATA[\n\n" + visible + "\n]]>",
            CR_MARKER + "\n<!--\n\n" + visible + "\n-->",
            CR_MARKER + "\n<div>\n" + visible + "\n</div>",
        ):
            with self.subTest(body=body[:40]):
                self.assertTrue(check.validate_comment(body), body)

    def test_visible_table_after_real_html_end_is_accepted(self):
        for body in (
            CR_MARKER
            + "\n<script>\nlet x = 1;\n</script>\n\n"
            + "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW)),
            CR_MARKER + "\n<pre>\nкод\n</pre>\n\n" + "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW)),
            CR_MARKER + "\n<?php echo 1;\n?>\n\n" + "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW)),
            CR_MARKER + "\n<![CDATA[данные]]>\n\n" + "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW)),
        ):
            with self.subTest(body=body[:40]):
                self.assertEqual(check.validate_comment(body), [])

    def test_browser_comment_terminator_is_ambiguous(self):
        body = "<!-- пояснение --!>\n" + report(CR_ROW)
        errors = check.validate_comment(body)
        self.assertTrue(any("«--!>" in error for error in errors), errors)

    def test_donor_format_is_rejected(self):
        donor_header = (
            "| Итерация / reviewed HEAD | Уровень | Путь | Влияние | Решение | Исправление |"
        )
        old = "\n".join(
            (
                CR_MARKER,
                donor_header,
                CR_DELIMITER,
                "| 1 · `0123456` | major | `a.py` | эффект | confirmed | fix |",
            )
        )
        self.assertTrue(any("заголовок" in e for e in check.validate_comment(old)))
        short = report("| 1 · `0123456` | major | `a.py` | эффект | confirmed | fix |")
        self.assertTrue(any("8-значный" in e for e in check.validate_comment(short)))

    def test_iterations_are_contiguous_and_share_sha(self):
        gap = report(
            "| 1 · `01234567` | major | `a.py` | x | confirmed | y |",
            "| 3 · `89abcdef` | major | `b.py` | x | confirmed | y |",
        )
        self.assertTrue(any("непрерывно" in e for e in check.validate_comment(gap)))
        different = report(
            "| 1 · `01234567` | major | `a.py` | x | confirmed | y |",
            "| 1 · `89abcdef` | minor | `b.py` | x | confirmed | y |",
        )
        self.assertTrue(any("разные SHA" in e for e in check.validate_comment(different)))
        repeat = report(
            "| 1 · `01234567` | major | `a.py` | x | confirmed | y |",
            "| 2 · `89abcdef` | minor | `b.py` | x | confirmed | y |",
            "| 1 · `01234567` | minor | `c.py` | x | confirmed | y |",
        )
        self.assertTrue(any("непрерывно" in e for e in check.validate_comment(repeat)))

    def test_severity_decision_file_and_cells(self):
        for row, phrase in (
            ("| 1 · `01234567` | blocker | `a.py` | x | confirmed | y |", "уровень"),
            ("| 1 · `01234567` | major | `a.py` | x | fixed | y |", "решение"),
            ("| 1 · `01234567` | major | `src/a.py` | x | confirmed | y |", "каталогов"),
            ("| 1 · `01234567` | major | `a.py:42` | x | confirmed | y |", "номера строки"),
            (
                "| 1 · `01234567` | major | `a.py` | <escape><span></span></escape> "
                "| confirmed | y |",
                "пустые",
            ),
            ("| 1 · `01234567` | major | | x | confirmed | y |", "пустые"),
            ("| 1 · `01234567` | major | `a.py` | x | confirmed |", "столбцов"),
            ("| 1 · `01234567` | major | ` ` | x | confirmed | y |", "Файл"),
        ):
            with self.subTest(row=row):
                errors = check.validate_comment(report(row))
                self.assertTrue(any(phrase in error for error in errors), errors)

    def test_escaped_pipe_is_one_cell(self):
        for row in (
            r"| 1 · `01234567` | minor | `a\|b.py` | разметка | false positive | — |",
            r"| 1 · `01234567` | minor | `a.py` | `x\|y` | false positive | — |",
            # Действующий контракт учитывает непосредственно предшествующую «\».
            r"| 1 · `01234567` | minor | `a.py` | текст a\\|b | false positive | — |",
            r"| 1 · `01234567` | minor | `a.py` | разметка | false positive | — \|",
        ):
            with self.subTest(row=row):
                self.assertEqual(check.validate_comment(report(row)), [], row)

    def test_outer_pipe_counts_as_a_cell_boundary(self):
        for row, columns in (
            ("|| 1 · `01234567` | — | — | 0 замечаний | clean | — ||", 8),
            ("|| 1 · `01234567` | — | — | 0 замечаний | clean | — |", 7),
            ("| 1 · `01234567` | — | — | 0 замечаний | clean | — ||", 7),
        ):
            with self.subTest(row=row):
                errors = check.validate_comment(report(row))
                self.assertTrue(any(f"{columns} столбцов" in error for error in errors), errors)

    def test_tables_without_outer_pipes_are_accepted(self):
        bare = [line.strip().strip("|").strip() for line in (CR_HEADER, CR_DELIMITER, CR_ROW)]
        self.assertEqual(check.validate_comment("\n".join((CR_MARKER, *bare))), [])
        aligned = "|:---|:---:|---:|---|---|---|"
        with_alignment = "\n".join((CR_MARKER, CR_HEADER, aligned, CR_ROW))
        self.assertEqual(check.validate_comment(with_alignment), [])

    def test_comment_does_not_change_cell_structure(self):
        hidden_bar = report(
            "| 1 · `01234567` | major | `a.py` | Ошибка <!-- | --> | confirmed | Исправлено |"
        )
        self.assertTrue(any("7 столбцов" in e for e in check.validate_comment(hidden_bar)))
        header = "\n".join(
            (
                CR_MARKER,
                "| Итерация / reviewed HEAD | <!-- x --> Уровень | Файл | Влияние | "
                "Решение | Исправление |",
                CR_DELIMITER,
                CR_ROW,
            )
        )
        self.assertTrue(any("заголовок" in e for e in check.validate_comment(header)))
        empty_cell = report(
            "| 1 · `01234567` | major | <!-- --> | эффект | confirmed | исправлено |"
        )
        self.assertTrue(any("пустые" in e for e in check.validate_comment(empty_cell)))

    def test_table_must_be_contiguous_and_unique(self):
        for body in (
            "\n".join((CR_MARKER, CR_HEADER, CR_DELIMITER)),
            "\n".join((CR_MARKER, CR_HEADER, CR_ROW)),
            "\n".join((CR_MARKER, CR_HEADER, CR_DELIMITER, CR_ROW, "", CR_ROW)),
            "\n".join(
                (CR_MARKER, CR_HEADER, CR_DELIMITER, CR_ROW, CR_HEADER, CR_DELIMITER, CR_ROW)
            ),
            "\n".join((CR_MARKER, "    " + CR_HEADER, "    " + CR_DELIMITER, "    " + CR_ROW)),
        ):
            with self.subTest(body=body[:40]):
                self.assertTrue(check.validate_comment(body))

    def test_rows_detached_from_the_table_are_rejected(self):
        for row in (
            "2 · `abcdef12` | minor | path | effect | confirmed | fix",
            "2 · `bad` | minor | path | effect | confirmed | fix",
            "2 · `bad` | обрыв",
            "| 2 · `abcdef12` | minor | `b.py` | effect | confirmed | fix |",
        ):
            with self.subTest(row=row):
                body = report(CR_ROW) + "\n\n" + row
                self.assertTrue(any("оторвана" in e for e in check.validate_comment(body)))

    def test_prose_after_the_table_is_not_a_row(self):
        for prose in ("Итог: см. `a|b`", "Команда: a | b", "Готово, блокирующих нет."):
            with self.subTest(prose=prose):
                body = report(CR_ROW) + "\n\n" + prose
                self.assertEqual(check.validate_comment(body), [], prose)

    def test_nested_list_fences_do_not_supply_the_table(self):
        for marker in ("```", "~~~", "~~~~"):
            for indent in ("    ", "     ", "\t"):
                with self.subTest(marker=marker, indent=indent):
                    rows = "\n".join(indent + line for line in (CR_HEADER, CR_DELIMITER, CR_ROW))
                    body = "\n".join(
                        (
                            CR_MARKER,
                            "- нет таблицы",
                            f"{indent}{marker}md",
                            f"{indent}<!-- `пример`",
                            rows,
                            f"{indent}{marker}",
                        )
                    )
                    self.assertTrue(
                        any("заголовок" in e for e in check.validate_comment(body)), body
                    )

    def test_report_after_an_unterminated_list_fence_is_visible(self):
        # Ограждение в пункте списка завершается при выходе из контейнера, поэтому
        # верхнеуровневые маркер и таблица снова видимы.
        body = "\n".join(
            (
                "- пункт",
                "  ```md",
                "  <!-- скрытый пример -->",
                "",
                CR_MARKER,
                CR_HEADER,
                CR_DELIMITER,
                CR_ROW,
            )
        )
        self.assertEqual(check.validate_comment(body), [])

    def test_unterminated_quote_fence_does_not_hide_the_table(self):
        body = "\n".join(
            (
                CR_MARKER,
                "> ```md",
                "> " + CR_HEADER,
                "",
                CR_HEADER,
                CR_DELIMITER,
                CR_ROW,
            )
        )
        self.assertEqual(check.validate_comment(body), [])

    def test_html_after_list_marker_hides_the_table_until_it_ends(self):
        visible = "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW))
        hidden = "\n".join(
            (
                CR_MARKER,
                "- <script>",
                "  " + CR_HEADER,
                "  " + CR_DELIMITER,
                "  " + CR_ROW,
                "  </script>",
            )
        )
        self.assertTrue(any("заголовок" in e for e in check.validate_comment(hidden)))
        self.assertEqual(check.validate_comment(hidden + "\n\n" + visible), [])

    def test_unterminated_list_html_ends_with_the_container(self):
        visible = "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW))
        body = "\n".join(
            (
                CR_MARKER,
                "- <script>",
                "  " + CR_HEADER,
                "  " + CR_DELIMITER,
                "  " + CR_ROW,
                "",
                visible,
            )
        )
        self.assertEqual(check.validate_comment(body), [])

    def test_quote_does_not_supply_marker_or_table(self):
        for body in (
            "> " + CR_MARKER + "\n" + "\n".join((CR_HEADER, CR_DELIMITER, CR_ROW)),
            CR_MARKER + "\n" + "\n".join("> " + line for line in (CR_HEADER, CR_DELIMITER, CR_ROW)),
        ):
            with self.subTest(body=body[:40]):
                self.assertTrue(check.validate_comment(body))

    def test_nested_table_does_not_supply_the_report(self):
        for name, lines in (
            ("list", ("- " + CR_HEADER, "  " + CR_DELIMITER, "  " + CR_ROW)),
            ("quote", ("> " + CR_HEADER, "> " + CR_DELIMITER, "> " + CR_ROW)),
            ("quote-list", ("> - " + CR_HEADER, ">   " + CR_DELIMITER, ">   " + CR_ROW)),
            ("list-quote", ("- > " + CR_HEADER, "  > " + CR_DELIMITER, "  > " + CR_ROW)),
        ):
            with self.subTest(container=name):
                body = CR_MARKER + "\n\n" + "\n".join(lines)
                errors = check.validate_comment(body)
                self.assertTrue(any("отсутствует заголовок" in e for e in errors), errors)

    def test_unclosed_comment_in_a_container_is_diagnosed(self):
        for lines in (
            ("- <!--", "  скрыто", "", CR_HEADER, CR_DELIMITER, CR_ROW),
            ("> <!--", "", CR_HEADER, CR_DELIMITER, CR_ROW),
        ):
            with self.subTest(content=lines[0]):
                body = "\n".join((CR_MARKER, *lines))
                errors = check.validate_comment(body)
                self.assertTrue(any("не закрыт до конца контейнера" in e for e in errors), errors)

    def test_history_is_append_only(self):
        first = report(
            "| 1 · `01234567` | major | `a.py` | исходный эффект | confirmed | "
            "исходное исправление |"
        )
        appended = first + "\n| 2 · `89abcdef` | minor | `b.py` | эффект | confirmed | fix |"
        self.assertEqual(check.validate_history(first, appended), [])
        changed = first.replace("исходный эффект", "другой эффект")
        self.assertTrue(any("изменена" in e for e in check.validate_history(first, changed)))
        added_to_done = first + "\n| 1 · `01234567` | minor | `b.py` | x | confirmed | y |"
        self.assertTrue(
            any("завершённую" in e for e in check.validate_history(first, added_to_done))
        )
        removed = first + "\n| 2 · `89abcdef` | minor | `b.py` | x | confirmed | y |"
        self.assertTrue(check.validate_history(removed, first))
        whitespace = first.replace(" | ", "|")
        self.assertEqual(check.validate_history(first, whitespace), [])

    def test_report_over_body_limit_is_valid(self):
        long = report(CR_ROW) + "\n\n" + ("Длинное пояснение. " * 1000)
        self.assertGreater(len(long), 10_000)
        self.assertEqual(check.validate_comment(long), [])

    def test_previous_format_must_be_valid(self):
        for previous in ("нет отчёта", MARKED.replace(CR_MARKER, ""), MARKED + "\n\n" + CR_ROW):
            self.assertTrue(check.validate_history(previous, MARKED), previous)
        broken = CR_MARKER + "\n\nнет таблицы"
        self.assertTrue(check.validate_history(broken, report(CR_ROW)))


class CommentIdentityTests(unittest.TestCase):
    def test_missing_marker(self):
        for marker in ("", "<!-- coderabbit-dispositio -->"):
            self.assertTrue(
                check.validate_comments([comment(1, body=MARKED.replace(CR_MARKER, marker))], 1)
            )
        self.assertEqual(check.validate_comments([comment(1, body="> " + CR_HEADER)], 1), [])

    def test_blank_cells(self):
        for value in ("&nbsp;", "&#160;", "<b>&#xA0;</b>"):
            self.assertTrue(
                check.validate_comment(
                    report(f"| 1 · `01234567` | major | a.py | {value} | confirmed | y |")
                )
            )

    def test_duplicate_and_author_id_not_login(self):
        self.assertTrue(check.validate_comments([comment(1), comment(2)], 1))
        self.assertTrue(check.validate_comments([comment(1, author=2)], 1))
        self.assertTrue(check.validate_comments([comment(1), comment(2, author=2)], 1))

    def test_marked_comment_requires_valid_author_id(self):
        for user in (None, {}, {"id": True}, {"id": 0}, {"id": "1"}, {"id": 2}):
            marked = comment(1)
            marked["user"] = user
            with self.subTest(user=user):
                self.assertTrue(check.validate_comments([marked], 1))


class PaginationTests(unittest.TestCase):
    @patch.object(check, "get_json")
    def test_unrelated_null_user_on_same_or_different_pages(self, get):
        ordinary = {"id": 2, "user": None, "body": "Обычный комментарий"}
        for pages in (
            ([ordinary, comment(1)],),
            ([ordinary], [comment(1)]),
            ([comment(1)], [ordinary]),
        ):
            with self.subTest(pages=pages):
                get.reset_mock()
                get.side_effect = [
                    (page, link(index + 2) if index + 1 < len(pages) else None)
                    for index, page in enumerate(pages)
                ]
                comments = check.list_comments(REPO, NUMBER, "token")
                self.assertEqual(len(comments), 2)
                self.assertEqual(check.validate_comments(comments, 1), [])
                self.assertEqual(get.call_count, len(pages))

    @patch.object(check, "get_json")
    def test_duplicates_on_different_pages_rejected_before_author_check(self, get):
        other = comment(2, author=2)
        get.side_effect = [([comment(1)], link(2)), ([other], None)]
        comments = check.list_comments(REPO, NUMBER, "token")
        self.assertEqual(
            check.validate_comments(comments, 1),
            ["Найдено несколько служебных комментариев CodeRabbit"],
        )

    @patch.object(check, "get_json")
    def test_follows_next_even_short_page_and_finds_duplicate(self, get):
        get.side_effect = [([comment(1)], link(2)), ([comment(2)], None)]
        comments = check.list_comments(REPO, NUMBER, "token")
        self.assertEqual(len(comments), 2)
        self.assertTrue(check.validate_comments(comments, 1))
        self.assertIn("page=2", get.call_args_list[1].args[0])

    @patch.object(check, "get_json")
    def test_canonical_repository_id_link_fetches_original_repository(self, get):
        get.side_effect = [
            ([comment(1)], link(2, path=f"/repositories/123/issues/{NUMBER}/comments")),
            ([comment(2, body="другой комментарий")], None),
        ]
        self.assertEqual(len(check.list_comments(REPO, NUMBER, "token")), 2)
        self.assertEqual(
            get.call_args_list[1].args[0],
            f"/repos/{REPO}/issues/{NUMBER}/comments?per_page=100&page=2",
        )

    @patch.object(check, "get_json")
    def test_full_page_without_link_fetches_next(self, get):
        get.side_effect = [
            ([comment(i, body="other") for i in range(1, 101)], None),
            ([comment(101)], None),
        ]
        self.assertEqual(len(check.list_comments(REPO, NUMBER, "token")), 101)
        self.assertEqual(get.call_count, 2)

    @patch.object(check, "get_json")
    def test_malformed_and_duplicate_comment_fail_closed(self, get):
        for response in (
            ({}, None),
            ([{"id": 1}], None),
            ([comment(1), comment(1)], None),
            ([comment(1, body=None)], None),
        ):
            with self.subTest(response=response):
                get.return_value = response
                with self.assertRaises(check.CheckError):
                    check.list_comments(REPO, NUMBER, "token")

    @patch.object(check, "get_json")
    def test_untrusted_links_and_errors_fail_closed(self, get):
        for value in (
            link(2, host="attacker.invalid"),
            link(3),
            link(2, path="/wrong"),
            link(2, path="/repositories/0/issues/7/comments"),
            link(2, path="/repositories/123/issues/8/comments"),
            "bad",
            link(2) + ", " + link(2),
        ):
            with self.subTest(link=value):
                get.return_value = ([comment(1)], value)
                with self.assertRaises(check.CheckError):
                    check.list_comments(REPO, NUMBER, "token")
        get.side_effect = check.CheckError("Ошибка API")
        with self.assertRaises(check.CheckError):
            check.list_comments(REPO, NUMBER, "token")

    @patch.object(check, "get_json")
    def test_broken_next_link_is_not_requested(self, get):
        get.return_value = (
            [comment(1)],
            '<https://[broken/issues/7/comments?per_page=100&page=2>; rel="next"',
        )
        with self.assertRaises(check.CheckError):
            check.list_comments(REPO, NUMBER, "token")
        self.assertEqual(get.call_count, 1)
        for params in (
            '<https://api.github.com/repos/example/project/issues/7/comments?page=2>; rel="next"',
            "<https://api.github.com/repos/example/project/issues/7/comments"
            '?per_page=100&page=2&extra=1>; rel="next"',
            "<https://api.github.com/repos/example/project/issues/7/comments"
            '?per_page=100&page=2&page=3>; rel="next"',
        ):
            with self.subTest(params=params), self.assertRaises(check.CheckError):
                check.next_page(params, f"/repos/{REPO}/issues/{NUMBER}/comments", current=1)


class RequestTests(unittest.TestCase):
    class Response(io.BytesIO):
        status = 200
        headers: ClassVar[dict] = {}

    @patch("urllib.request.build_opener")
    def test_request_headers_and_decode(self, opener):
        opener.return_value.open.return_value = self.Response(b'{"ok": true}')
        self.assertEqual(check.get_json("/test", "secret"), ({"ok": True}, None))
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/test")
        self.assertEqual(request.get_header("Authorization"), "Bearer secret")
        self.assertIs(opener.call_args.args[0], check.NoRedirect)
        self.assertIsNone(
            check.NoRedirect().redirect_request(None, None, 302, "", {}, "https://attacker.invalid")
        )

    @staticmethod
    def http_error(code):
        return urllib.error.HTTPError(
            "https://example.invalid/secret", code, "secret", {}, io.BytesIO(b"secret")
        )

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_transient_failures_then_success(self, opener, sleep):
        for failure in (
            self.http_error(500),
            self.http_error(503),
            urllib.error.URLError("unavailable"),
            TimeoutError(),
            OSError("network"),
        ):
            with self.subTest(failure=failure):
                opener.return_value.open.reset_mock(side_effect=True)
                sleep.reset_mock()
                opener.return_value.open.side_effect = [failure, self.Response(b'{"ok": true}')]
                self.assertEqual(check.get_json("/test", "secret"), ({"ok": True}, None))
                self.assertEqual(opener.return_value.open.call_count, 2)
                sleep.assert_called_once_with(0.1)
                if isinstance(failure, urllib.error.HTTPError):
                    self.assertTrue(failure.closed)

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_http_protocol_failures_retry_without_exposing_response(self, opener, sleep):
        for failure in (
            http.client.IncompleteRead(b"secret"),
            http.client.BadStatusLine("secret"),
            http.client.LineTooLong("secret"),
        ):
            with self.subTest(failure=type(failure).__name__):
                opener.return_value.open.reset_mock(side_effect=True)
                sleep.reset_mock()
                opener.return_value.open.side_effect = [failure, self.Response(b"{}")]
                self.assertEqual(check.get_json("/test", "token"), ({}, None))
                self.assertEqual(opener.return_value.open.call_count, 2)
                sleep.assert_called_once_with(0.1)
                opener.return_value.open.reset_mock(side_effect=True)
                sleep.reset_mock()
                opener.return_value.open.side_effect = [failure, failure, failure]
                with self.assertRaises(check.CheckError) as caught:
                    check.get_json("/test", "token")
                self.assertNotIn("secret", "".join(traceback.format_exception(caught.exception)))
                self.assertEqual(opener.return_value.open.call_count, 3)
                self.assertEqual([call.args for call in sleep.call_args_list], [(0.1,), (0.2,)])

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_incomplete_http_response_read_retries_and_closes(self, opener, sleep):
        class IncompleteResponse(self.Response):
            def read(self, *args):
                raise http.client.IncompleteRead(b"secret")

        response = IncompleteResponse(b"")
        opener.return_value.open.side_effect = [response, self.Response(b"{}")]
        self.assertEqual(check.get_json("/test", "token"), ({}, None))
        self.assertTrue(response.closed)
        self.assertEqual(opener.return_value.open.call_count, 2)
        sleep.assert_called_once_with(0.1)

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_transport_failure_while_reading_retries_and_closes_response(self, opener, sleep):
        class BrokenResponse(self.Response):
            def read(self, *args):
                raise TimeoutError("secret")

        response = BrokenResponse(b"")
        opener.return_value.open.side_effect = [response, self.Response(b"{}")]
        self.assertEqual(check.get_json("/test", "secret"), ({}, None))
        self.assertTrue(response.closed)
        self.assertEqual(opener.return_value.open.call_count, 2)
        sleep.assert_called_once_with(0.1)

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_persistent_failures_are_bounded_and_safe(self, opener, sleep):
        for failures in (
            [self.http_error(503) for _ in range(3)],
            [urllib.error.URLError("secret") for _ in range(3)],
            [TimeoutError("secret") for _ in range(3)],
            [OSError("secret") for _ in range(3)],
        ):
            with self.subTest(failure=type(failures[0]).__name__):
                opener.return_value.open.reset_mock(side_effect=True)
                sleep.reset_mock()
                opener.return_value.open.side_effect = failures
                with self.assertRaises(check.CheckError) as caught:
                    check.get_json("/test", "secret")
                self.assertNotIn("secret", "".join(traceback.format_exception(caught.exception)))
                self.assertEqual(opener.return_value.open.call_count, 3)
                self.assertEqual([call.args for call in sleep.call_args_list], [(0.1,), (0.2,)])
                for failure in failures:
                    if isinstance(failure, urllib.error.HTTPError):
                        self.assertTrue(failure.closed)

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_rate_limit_with_delay(self, opener, sleep):
        with patch.object(check.time, "time", return_value=100):
            headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "115"}
            self.assertEqual(check.rate_limit_delay(headers), 15)
        for invalid in ("61", "-1", "9" * 5000):
            self.assertIsNone(check.rate_limit_delay({"Retry-After": invalid}))
        for code in (403, 429):
            error = self.http_error(code)
            error.headers["Retry-After"] = "2"
            opener.return_value.open.side_effect = [error, self.Response(b"{}")]
            self.assertEqual(check.get_json("/test", "secret"), ({}, None))
            sleep.assert_called_once_with(2)
            sleep.reset_mock()

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_http_4xx_and_redirect_fail_without_retry(self, opener, sleep):
        for code in (302, 400, 403, 404, 429):
            with self.subTest(code=code):
                opener.return_value.open.reset_mock(side_effect=True)
                error = self.http_error(code)
                opener.return_value.open.side_effect = error
                with self.assertRaises(check.CheckError) as caught:
                    check.get_json("/test", "secret")
                self.assertNotIn("secret", "".join(traceback.format_exception(caught.exception)))
                self.assertTrue(error.closed)
                self.assertEqual(opener.return_value.open.call_count, 1)
        sleep.assert_not_called()

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_invalid_json_and_unicode_fail_without_retry(self, opener, sleep):
        for body in (b"bad-json secret", b'"\xff secret"'):
            with self.subTest(body=body):
                opener.return_value.open.reset_mock(side_effect=True)
                response = self.Response(body)
                opener.return_value.open.return_value = response
                with self.assertRaises(check.CheckError) as caught:
                    check.get_json("/test", "secret")
                self.assertNotIn("secret", "".join(traceback.format_exception(caught.exception)))
                self.assertTrue(response.closed)
                self.assertEqual(opener.return_value.open.call_count, 1)
        sleep.assert_not_called()

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_non_200_response_statuses(self, opener, sleep):
        response = self.Response(b"")
        response.status = 503
        opener.return_value.open.side_effect = [response, self.Response(b"{}")]
        self.assertEqual(check.get_json("/test", "secret"), ({}, None))
        self.assertTrue(response.closed)
        self.assertEqual(opener.return_value.open.call_count, 2)
        sleep.assert_called_once_with(0.1)
        opener.return_value.open.reset_mock(side_effect=True)
        sleep.reset_mock()
        response = self.Response(b"")
        response.status = 302
        opener.return_value.open.return_value = response
        with self.assertRaises(check.CheckError):
            check.get_json("/test", "secret")
        self.assertTrue(response.closed)
        self.assertEqual(opener.return_value.open.call_count, 1)
        sleep.assert_not_called()


class PublishedPrTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.event_path = Path(self.tmp.name) / "event.json"
        self.event_path.write_text(json.dumps(event()), encoding="utf-8")
        self.env = {
            "GITHUB_REPOSITORY": REPO,
            "PR_NUMBER": str(NUMBER),
            "GITHUB_TOKEN": "token",
            "GITHUB_EVENT_PATH": str(self.event_path),
        }

    def execute(self, actual, comments=None):
        responses = [
            (actual, None),
            (comments or [], None),
            (copy.deepcopy(actual), None),
            (comments or [], None),
        ]
        with patch.object(check, "get_json", side_effect=responses):
            return check.run(self.env)

    def test_actual_body_not_event_and_absent_comment(self):
        self.assertEqual(self.execute(pr()), [])
        actual = pr()
        actual["body"] = "некорректно"
        self.assertTrue(self.execute(actual))

    def test_bot_exception_uses_actual_login_and_branch(self):
        actual = pr()
        actual["body"] = ""
        actual["user"]["login"] = "renovate[bot]"
        actual["head"]["ref"] = "renovate/example"
        self.assertEqual(self.execute(actual), [])
        actual["head"]["ref"] = "feature/fake"
        self.assertTrue(self.execute(actual))

    def test_head_and_identity_are_validated(self):
        for mutate in (
            lambda p: p["head"].update(sha="b" * 40),
            lambda p: p["user"].update(id=True),
            lambda p: p.update(number=8),
            lambda p: p.update(body=[]),
            lambda p: p.update(user=None),
            lambda p: p.update(head={"ref": 5, "sha": SHA}),
            lambda p: p["user"].update(login=5),
        ):
            actual = pr()
            mutate(actual)
            with self.subTest(actual=actual), self.assertRaises(check.CheckError):
                self.execute(actual)
        invalid = copy.deepcopy(event())
        invalid["repository"]["full_name"] = "other/project"
        self.event_path.write_text(json.dumps(invalid), encoding="utf-8")
        with self.assertRaises(check.CheckError):
            self.execute(pr())

    def test_comment_and_api_failure_propagate(self):
        self.assertTrue(self.execute(pr(), [comment(1, author=2)]))
        marked_without_user = comment(1)
        marked_without_user["user"] = None
        self.assertTrue(self.execute(pr(), [marked_without_user]))
        ordinary_without_user = {"id": 2, "user": None, "body": "Обычный комментарий"}
        self.assertEqual(self.execute(pr(), [ordinary_without_user, comment(1)]), [])
        self.assertEqual(self.execute(pr(), [ordinary_without_user]), [])
        self.assertEqual(self.execute(pr(), [comment(1)]), [])
        with (
            patch.object(check, "get_json", side_effect=[(pr(), None), check.CheckError("API")]),
            self.assertRaises(check.CheckError),
        ):
            check.run(self.env)

    @patch.object(check.time, "sleep")
    @patch("urllib.request.build_opener")
    def test_protocol_failure_main_returns_sanitized_error(self, opener, sleep):
        opener.return_value.open.side_effect = http.client.BadStatusLine("secret")
        stderr = io.StringIO()
        with patch.dict(check.os.environ, self.env, clear=True), patch("sys.stderr", stderr):
            self.assertEqual(check.main([]), 2)
        self.assertEqual(opener.return_value.open.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertNotIn("secret", stderr.getvalue())
        self.assertIn("Не удалось проверить публикацию", stderr.getvalue())

    @patch.object(check.time, "sleep")
    def test_changed_comments_are_rejected(self, sleep):
        for updated in ([], [comment(1, body="изменено")]):
            responses = []
            for _ in range(check.SNAPSHOT_ATTEMPTS):
                responses.extend(
                    [(pr(), None), ([comment(1)], None), (pr(), None), (updated, None)]
                )
            with (
                patch.object(check, "get_json", side_effect=responses),
                self.assertRaises(check.CheckError) as caught,
            ):
                check.run(self.env)
            self.assertIn("Комментарии изменились", str(caught.exception))
            self.assertEqual(sleep.call_count, check.SNAPSHOT_ATTEMPTS - 1)
            sleep.reset_mock()

    @patch.object(check.time, "sleep")
    def test_transient_comment_change_retries_until_stable(self, sleep):
        late = comment(2, body="Обычный комментарий")
        responses = [
            (pr(), None),
            ([], None),
            (pr(), None),
            ([late], None),
            (pr(), None),
            ([late], None),
            (pr(), None),
            ([late], None),
        ]
        with patch.object(check, "get_json", side_effect=responses):
            self.assertEqual(check.run(self.env), [])
        sleep.assert_called_once_with(check.SNAPSHOT_RETRY_DELAY)

    @patch.object(check.time, "sleep")
    def test_retry_revalidates_comments_from_stable_snapshot(self, sleep):
        late_invalid = comment(1, author=2)
        responses = [
            (pr(), None),
            ([], None),
            (pr(), None),
            ([late_invalid], None),
            (pr(), None),
            ([late_invalid], None),
            (pr(), None),
            ([late_invalid], None),
        ]
        with patch.object(check, "get_json", side_effect=responses):
            self.assertTrue(check.run(self.env))
        sleep.assert_called_once_with(check.SNAPSHOT_RETRY_DELAY)

    def test_pr_changes_during_pagination_are_rejected(self):
        changed = pr()
        changed["head"]["sha"] = "b" * 40
        with (
            patch.object(
                check, "get_json", side_effect=[(pr(), None), ([], None), (changed, None)]
            ),
            self.assertRaises(check.CheckError),
        ):
            check.run(self.env)
        changed = pr()
        changed["body"] = "изменилось"
        with (
            patch.object(
                check, "get_json", side_effect=[(pr(), None), ([], None), (changed, None)]
            ),
            self.assertRaises(check.CheckError),
        ):
            check.run(self.env)

    def test_missing_environment_fails(self):
        for key in self.env:
            env = dict(self.env)
            del env[key]
            with self.subTest(key=key), self.assertRaises(check.CheckError):
                check.run(env)


class LocalModeTests(unittest.TestCase):
    def test_comment_file_and_previous_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp) / "comment.md"
            previous = Path(tmp) / "previous.md"
            first = report("| 1 · `01234567` | major | `a.py` | x | confirmed | y |")
            current.write_text(first, encoding="utf-8")
            self.assertEqual(check.main(["--comment-file", str(current)]), 0)
            previous.write_text(first, encoding="utf-8")
            current.write_text(
                first + "\n| 2 · `89abcdef` | minor | `b.py` | z | confirmed | w |",
                encoding="utf-8",
            )
            self.assertEqual(
                check.main(["--comment-file", str(current), "--previous-file", str(previous)]),
                0,
            )
            current.write_text(
                first.replace(" | confirmed |", " | false positive |"), encoding="utf-8"
            )
            self.assertEqual(
                check.main(["--comment-file", str(current), "--previous-file", str(previous)]),
                1,
            )

    def test_missing_previous_file_is_unchecked(self):
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp) / "comment.md"
            current.write_text(report(CR_ROW), encoding="utf-8")
            self.assertEqual(
                check.main(["--comment-file", str(current), "--previous-file", "missing.md"]),
                2,
            )

    def test_oversized_iteration_number_is_a_format_violation(self):
        huge = "| " + "9" * 5000 + " · `01234567` | major | `a.py` | эффект | confirmed | fix |"
        body = "\n".join((CR_MARKER, CR_HEADER, CR_DELIMITER, huge))
        self.assertTrue(any("итерации" in e for e in check.validate_comment(body)))
        with tempfile.TemporaryDirectory() as tmp:
            current = Path(tmp) / "comment.md"
            current.write_text(body, encoding="utf-8")
            errors = io.StringIO()
            with patch("sys.stderr", errors):
                self.assertEqual(check.main(["--comment-file", str(current)]), 1)
            self.assertNotIn("Traceback", errors.getvalue())
            self.assertIn("итерации", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
