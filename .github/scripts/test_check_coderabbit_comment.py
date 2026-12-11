# Адаптировано из anki-deck-toolkit, AGPL-3.0: 0ffbb13db03301a615e4187d0d2745146d547f7e.
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import check_coderabbit_comment as check
from test_check_pr_body import valid_body

HEADER = "| " + " | ".join(check.HEADER) + " |"
DELIMITER = "| --- | --- | --- | --- | --- | --- |"
ROW = "| 1 · `01234567` | major | `file.py` | Потеря данных | confirmed | Исправлено |"
CLEAN = "| 2 · `abcdef01` | — | — | 0 замечаний | clean | — |"
REPORT = "\n".join((check.MARKER, "", HEADER, DELIMITER, ROW))
REPO = "example/project"
NUMBER = 7
ISSUE_URL = f"{check.API}/repos/{REPO}/issues/{NUMBER}"


def comment(identifier=1, author=1, body=REPORT):
    return {"id": identifier, "user": {"id": author}, "body": body, "issue_url": ISSUE_URL}


def pr():
    repo = {"full_name": REPO}
    return {
        "number": NUMBER,
        "user": {"id": 1, "login": "author", "type": "User"},
        "head": {"sha": "a" * 40, "ref": "work", "repo": repo},
        "base": {"sha": "b" * 40, "ref": "main", "repo": repo},
        "body": valid_body(),
        "state": "open",
        "draft": True,
        "comments": 1,
    }


class CommentTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(check.validate_comment(REPORT), [])
        self.assertEqual(check.validate_comment(REPORT + "\n" + CLEAN, REPORT), [])
        self.assertEqual(check.validate_comment(REPORT.replace("Потеря данных", r"`a\|b`")), [])
        self.assertEqual(check.validate_comment(REPORT + "\n\nТекст a | b"), [])
        self.assertEqual(check.validate_comment(REPORT.replace("\n", "\r\n")), [])

    def test_hidden_marker_and_header(self):
        for body in (
            "```\n" + REPORT + "\n```",
            "<!--\n" + REPORT + "\n-->",
            REPORT.replace(check.MARKER, "> " + check.MARKER),
            REPORT.replace(check.MARKER, "    " + check.MARKER),
            "<script>\n" + REPORT + "\n</script>",
            REPORT.replace(HEADER, "<!--\n" + HEADER + "\n-->"),
            REPORT.replace(check.MARKER, check.MARKER * 2),
        ):
            with self.subTest(body=body):
                self.assertTrue(check.validate_comment(body))

    def test_invalid_rows(self):
        for replacement in (
            ROW.replace("01234567", "abcdef0"),
            ROW.replace("01234567", "ABCDEF01"),
            ROW.replace("major", "high"),
            ROW.replace("confirmed", "fixed"),
            ROW.replace("file.py", "dir/file.py"),
            ROW.replace("file.py", "file.py:12"),
            ROW.replace("Потеря данных", ""),
            ROW.replace("Потеря данных", "<!-- скрыто -->"),
            ROW.replace("Потеря данных", "<!-- a | b -->"),
            ROW.replace("Потеря данных", "a | b"),
            ROW.replace("1 ·", "2 ·"),
            ROW + "\n" + ROW.replace("01234567", "abcdef01"),
            ROW + "\n" + CLEAN.replace("2 ·", "3 ·"),
            ROW + "\n" + CLEAN + "\n" + CLEAN,
            ROW + "\n" + CLEAN.replace("0 замечаний", "Нет"),
            ROW + "\nтекст",
            ROW + "\n\n" + ROW,
            ROW + "\n\n" + HEADER + "\n" + DELIMITER + "\n" + ROW,
        ):
            with self.subTest(row=replacement):
                self.assertTrue(check.validate_comment(REPORT.replace(ROW, replacement)))

    def test_history(self):
        self.assertTrue(check.validate_comment(REPORT.replace("Исправлено", "Другое"), REPORT))
        self.assertTrue(check.validate_comment(REPORT, REPORT + "\n" + CLEAN))
        self.assertTrue(check.validate_comment(REPORT + "\n" + ROW, REPORT))

    def test_author_and_duplicates(self):
        self.assertEqual(check.validate_comments([], 1), [])
        self.assertEqual(check.validate_comments([comment()], 1), [])
        self.assertTrue(check.validate_comments([comment(author=2)], 1))
        self.assertTrue(check.validate_comments([comment(), comment(2)], 1))

    def test_cli_create_update(self):
        with tempfile.TemporaryDirectory() as directory:
            old = Path(directory) / "old.md"
            new = Path(directory) / "new.md"
            old.write_text(REPORT, encoding="utf-8")
            new.write_text(REPORT + "\n" + CLEAN, encoding="utf-8")
            command = [sys.executable, str(Path(check.__file__)), "--comment-file", str(new)]
            self.assertEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(
                subprocess.run(
                    [*command, "--previous-file", str(old)], capture_output=True
                ).returncode,
                0,
            )
            new.write_text(REPORT.replace("Исправлено", "Другое"), encoding="utf-8")
            self.assertEqual(
                subprocess.run(
                    [*command, "--previous-file", str(old)], capture_output=True
                ).returncode,
                1,
            )


class PaginationTests(unittest.TestCase):
    def test_full_page_without_link(self):
        first = [comment(i, body="обычный") for i in range(1, 101)]
        with (
            patch.object(
                check, "get_json", side_effect=[(first, None), ([comment(101)], None)]
            ) as request:
                self.assertEqual(len(check.list_comments(REPO, NUMBER, "token")), 101)
                self.assertEqual(request.call_count, 2)
            
            test_reject_unsafe_link(self):
            path = f"/repos/{REPO}/issues/{NUMBER}/comments"
            for url in (
                "https://evil.example" + path,
                "https://api.github.com/other",
                "http://api.github.com" + path,
            ),
            self.assertRaises(check.CheckError),
        ):
            check.next_page(f'<{url}?page=2&per_page=100>; rel="next"', path, 1)
        self.assertEqual(
            check.next_page(
                f'<https://api.github.com{path}?page=2&per_page=100>; rel="next"', path, 1
            ),
            2,
        )

    def test_duplicate_comment_id(self):
        first = [comment(i, body="обычный") for i in range(1, 101)]
        with (
            patch.object(check, "get_json", side_effect=[(first, None), ([comment()], None)]),
            self.assertRaises(check.CheckError),
        ):
            check.list_comments(REPO, NUMBER, "token")


class PublishedPrTests(unittest.TestCase):
    def test_snapshots_and_errors(self):
        original = pr()
        with tempfile.TemporaryDirectory() as directory:
            event = Path(directory) / "event.json"
            event.write_text(
                json.dumps({"repository": {"full_name": REPO}, "pull_request": original}),
                encoding="utf-8",
            )
            env = {
                "GITHUB_REPOSITORY": REPO,
                "PR_NUMBER": str(NUMBER),
                "GITHUB_TOKEN": "token",
                "GITHUB_EVENT_PATH": str(event),
            }
            with patch.object(
                check,
                "get_json",
                side_effect=[
                    (original, None),
                    ([comment()], None),
                    ([comment()], None),
                    (original, None),
                ],
            ):
                self.assertEqual(check.run(env), [])
            modified = copy.deepcopy(original)
            modified["head"]["sha"] = "c" * 40
            with (
                patch.object(check, "get_json", return_value=(modified, None)),
                self.assertRaises(check.CheckError),
            ):
                check.run(env)
            with (
                patch.object(
                    check,
                    "get_json",
                    side_effect=[
                        (original, None),
                        ([comment()], None),
                        ([comment(body="изменено")], None),
                    ],
                ),
                self.assertRaises(check.CheckError),
            ):
                check.run(env)
            with (
                patch.object(check, "get_json", side_effect=check.CheckError("API недоступен")),
                self.assertRaises(check.CheckError),
            ):
                check.run(env)
            modified = copy.deepcopy(original)
            modified["body"] += "изменение"
            with (
                patch.object(
                    check,
                    "get_json",
                    side_effect=[
                        (original, None),
                        ([comment()], None),
                        ([comment()], None),
                        (modified, None),
                    ],
                ),
                self.assertRaises(check.CheckError),
            ):
                check.run(env)
