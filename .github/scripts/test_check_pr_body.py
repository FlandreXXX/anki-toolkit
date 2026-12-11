"""Регрессии контракта PR body и доверенной проверки публикаций."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from check_pr_body import is_automation_pr, validate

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


def body_with(performance=NOT_APPLICABLE):
    return "\n\n".join(
        f"## {name}\n"
        + (
            performance
            if name == "Производительность"
            else f"Содержательная фактическая информация для раздела {name}."
        )
        for name in HEADINGS
    )


def valid_body():
    return body_with()


def replace_section(body, name, content):
    marker = f"## {name}\n"
    start = body.index(marker) + len(marker)
    end = body.index("\n\n", start) if "\n\n" in body[start:] else len(body)
    return body[:start] + content + body[end:]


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

    def test_inline_comment_keeps_section_text(self):
        body = replace_section(valid_body(), "CI", "<!-- пояснение -->\nФактическая информация.")
        self.assertEqual(validate(body), [])

    def test_hidden_example_does_not_invalidate_document(self):
        documented = valid_body() + "\n\n```md\n<!-- скрытый пример -->\n```"
        self.assertEqual(validate(documented), [])

    def test_duplicate_and_reordered_headings(self):
        self.assertTrue(
            any("повторяется" in e for e in validate(valid_body() + "\n\n## Цель\nЕщё."))
        )
        first, second = "## Цель\n", "## Реализация\n"
        swapped = valid_body().replace(first, "TEMP\n").replace(second, first)
        self.assertTrue(any("порядке" in e for e in validate(swapped.replace("TEMP\n", second))))

    def test_atx_closing_hashes_are_not_part_of_heading_name(self):
        body = "\n\n".join(
            f"## {name} ##\n" + (NOT_APPLICABLE if name == "Производительность" else "Факт.")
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

    def test_paragraph_rule_ignores_block_content(self):
        for content in (
            "- пункт списка\n  продолжение пункта",
            "1. первый\n2. второй",
            "> цитата\n> продолжение",
            "Факт.\n\n```text\nпервая\nвторая\n```",
            "Факт.\n\n    первая\n    вторая",
            "| столбец | значение |\n| --- | --- |\n| один | два |",
            "| один | два |\n| три | четыре |",
            "Заголовок\n-----------",
            "Статус: не применимо\nПричина: текст причины",
        ):
            with self.subTest(content=content):
                body = replace_section(valid_body(), "Реализация", content)
                self.assertEqual(validate(body), [], content)

    def test_performance_three_statuses(self):
        for performance in (NOT_APPLICABLE, MEASURED, NOT_MEASURED):
            with self.subTest(performance=performance[:20]):
                self.assertEqual(validate(body_with(performance)), [])

    def test_performance_requires_one_known_status(self):
        for performance in (
            "Измерения выполнены.",
            "Статус: N/A",
            "Статус: готово",
            NOT_APPLICABLE + "\nСтатус: измерено",
            "<!-- Статус: не применимо -->\nПричина: выполнены только тексты.",
        ):
            with self.subTest(performance=performance[:20]):
                self.assertTrue(
                    any("Статус" in error for error in validate(body_with(performance)))
                )

    def test_not_applicable_needs_concrete_reason(self):
        for reason in ("", "Причина: N/A", "Причина: не применимо", "Причина: <причина>"):
            with self.subTest(reason=reason):
                body = body_with("Статус: не применимо\n" + reason)
                self.assertTrue(any("причины" in error for error in validate(body)), reason)

    def test_not_measured_needs_all_fields(self):
        for line in (
            "Причина:",
            "Диагностика:",
            "Доказательство производительности:",
        ):
            with self.subTest(line=line):
                broken = "\n".join(x for x in NOT_MEASURED.splitlines() if not x.startswith(line))
                self.assertTrue(validate(body_with(broken)))
        claimed = NOT_MEASURED.replace("отсутствует", "есть")
        self.assertTrue(any("Доказательство" in e for e in validate(body_with(claimed))))

    def test_measured_requires_every_field_and_numeric_unit(self):
        for name in ("Сценарий", "База", "Кандидат", "Результат", "Вывод", "Регрессии"):
            with self.subTest(name=name):
                missing = "\n".join(
                    line for line in MEASURED.splitlines() if not line.startswith("- " + name + ":")
                )
                self.assertTrue(any(name in error for error in validate(body_with(missing))), name)
        bad = MEASURED.replace("100 ms → 80 ms (−20 %); разброс ±2 ms", "вроде быстрее")
        self.assertTrue(any("числового" in error for error in validate(body_with(bad))))

    def test_multiple_measured_scenarios_need_own_fields(self):
        secondary = "\n### `stats.cold` · профиль `cold`\n- Сценарий: `stats.cold`"
        problems = validate(body_with(MEASURED + secondary))
        self.assertTrue(any("stats.cold" in p and "Регрессии" in p for p in problems), problems)

    def test_implicit_reference_pairs(self):
        invalid = ("#123", "owner/repo#123", "См. #123.", "См. owner/repo#123.")
        for text in invalid:
            with self.subTest(text=text):
                body = replace_section(valid_body(), "Реализация", text)
                self.assertTrue(any("неявная ссылка" in e for e in validate(body)), text)
        allowed = (
            "№123",
            r"\#123",
            "`#123`",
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

    def test_bot_exception_uses_actual_account_and_branch(self):
        def payload(login, branch):
            return {"pull_request": {"user": {"login": login}, "head": {"ref": branch}}}

        self.assertTrue(is_automation_pr(payload("renovate[bot]", "renovate/python-3.x")))
        self.assertFalse(is_automation_pr(payload("someone", "renovate/fake")))
        self.assertFalse(is_automation_pr(payload("renovate[bot]", "feat/other")))


class CommandLineTests(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name("check_pr_body.py")), *args],
            capture_output=True,
            text=True,
        )

    def test_body_file_and_event_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "body.md"
            path.write_text(valid_body(), encoding="utf-8")
            self.assertEqual(self.run_script("--body-file", str(path)).returncode, 0)
            event = Path(tmp) / "event.json"
            payload = {
                "action": "edited",
                "pull_request": {
                    "body": valid_body(),
                    "user": {"login": "someone"},
                    "head": {"ref": "feat/x"},
                },
            }
            event.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 0)
            payload["pull_request"]["body"] = "## Цель\nТолько цель."
            event.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 1)

    def test_bot_event_and_invalid_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            event = Path(tmp) / "event.json"
            payload = {
                "pull_request": {
                    "body": "",
                    "user": {"login": "renovate[bot]"},
                    "head": {"ref": "renovate/python"},
                }
            }
            event.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(self.run_script("--event-path", str(event)).returncode, 0)
            event.write_text(json.dumps({"action": "edited"}), encoding="utf-8")
            result = self.run_script("--event-path", str(event))
            self.assertEqual(result.returncode, 2)
            self.assertIn("pull_request", result.stderr)

    def test_missing_file_is_not_a_validation_success(self):
        self.assertEqual(self.run_script("--body-file", "missing-body.md").returncode, 2)


WORKFLOWS = Path(__file__).resolve().parents[1] / "workflows"
TRUSTED = WORKFLOWS / "pr-body-trusted.yml"
CANDIDATE = WORKFLOWS / "pr-body.yml"
CR_HEADER = "| Итерация / reviewed HEAD | Уровень | Файл | Влияние | Решение | Исправление |"
CR_DELIMITER = "| --- | --- | --- | --- | --- | --- |"
CR_ROW = "| 1 · `01234567` | — | — | 0 замечаний | clean | — |"


class WorkflowContractTests(unittest.TestCase):
    def workflow(self, path):
        text = path.read_text(encoding="utf-8")
        return text, "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )

    def test_candidate_events_permissions_and_command(self):
        _, yaml = self.workflow(CANDIDATE)
        triggers = re.search(r"(?m)^on:\n((?:[ \t]+.*\n)+)", yaml + "\n").group(1)
        self.assertEqual(re.findall(r"(?m)^  (\w+):", triggers), ["pull_request"])
        self.assertIn("opened, edited, synchronize, reopened, ready_for_review", yaml)
        permissions = re.search(r"(?m)^permissions:\n((?:[ \t]+.*\n)+)", yaml + "\n").group(1)
        self.assertEqual(permissions.split(), ["contents:", "read", "pull-requests:", "read"])
        self.assertIn("persist-credentials: false", yaml)
        self.assertEqual(
            re.findall(r"(?m)^\s+run: (.+)$", yaml),
            ["python3 .github/scripts/check_coderabbit_comment.py"],
        )

    def test_trusted_runs_only_from_base_without_head_code(self):
        _, yaml = self.workflow(TRUSTED)
        triggers = re.search(r"(?m)^on:\n((?:[ \t]+.*\n)+)", yaml + "\n").group(1)
        self.assertEqual(re.findall(r"(?m)^  (\w+):", triggers), ["pull_request_target"])
        self.assertEqual(len(re.findall(r"uses: actions/checkout@", yaml)), 1)
        self.assertIn("ref: ${{ github.event.pull_request.base.sha }}", yaml)
        self.assertIn("persist-credentials: false", yaml)
        for forbidden in (
            "head.sha",
            "head.ref",
            "head.repo",
            "merge_commit_sha",
            "refs/pull",
            "secrets.",
            ": write",
            "write-all",
        ):
            self.assertNotIn(forbidden, yaml, forbidden)
        permissions = re.search(r"(?m)^permissions:\n((?:[ \t]+.*\n)+)", yaml + "\n").group(1)
        self.assertEqual(permissions.split(), ["contents:", "read", "pull-requests:", "read"])
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", yaml)
        self.assertIn("PR_NUMBER: ${{ github.event.pull_request.number }}", yaml)
        self.assertIn("name: Доверенная структура PR", yaml)

    def test_replaced_candidate_validator_does_not_change_trusted_result(self):
        # Точка входа и импортируемый валидатор берутся из base; подменённый head
        # присутствует в PYTHONPATH, но исполняться не должен.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_scripts = root / "base" / ".github" / "scripts"
            head_scripts = root / "head" / ".github" / "scripts"
            shim = root / "shim"
            for directory in (base_scripts, head_scripts, shim):
                directory.mkdir(parents=True)
            for name in ("check_coderabbit_comment.py", "check_pr_body.py", "markdown_subset.py"):
                for directory in (base_scripts, head_scripts):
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
        provenance["validator"] = getattr(sys.modules.get("check_pr_body"), "__file__", None)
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
            sha = "a" * 40
            event = root / "event.json"
            event.write_text(
                json.dumps(
                    {
                        "repository": {"full_name": "owner/repo"},
                        "pull_request": {"number": 17, "head": {"sha": sha}},
                    }
                ),
                encoding="utf-8",
            )
            fixture = root / "api.json"
            trace = root / "trace.json"
            env = dict(os.environ)
            env.update(
                {
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONPATH": os.pathsep.join((str(shim), str(head_scripts))),
                    "GITHUB_REPOSITORY": "owner/repo",
                    "PR_NUMBER": "17",
                    "GITHUB_TOKEN": "test-token",
                    "GITHUB_EVENT_PATH": str(event),
                    "API_FIXTURE": str(fixture),
                    "TRACE_PATH": str(trace),
                }
            )
            pr = {
                "number": 17,
                "user": {"id": 1, "login": "someone"},
                "head": {"ref": "feat/x", "sha": sha},
                "body": valid_body(),
            }
            comment = {
                "id": 1,
                "user": {"id": 1},
                "body": "\n".join(
                    ("<!-- coderabbit-disposition -->", CR_HEADER, CR_DELIMITER, CR_ROW)
                ),
            }
            cases = (
                ("valid", valid_body(), comment, 0, ""),
                ("invalid_body", "## Цель\nТолько цель.", comment, 1, "Отсутствует обязательный"),
                (
                    "invalid_comment",
                    valid_body(),
                    {**comment, "body": "<!-- coderabbit-disposition -->\nнет таблицы"},
                    1,
                    "заголовок накопительной таблицы",
                ),
            )
            expected_requests = [
                "https://api.github.com/repos/owner/repo/pulls/17",
                "https://api.github.com/repos/owner/repo/issues/17/comments?per_page=100&page=1",
                "https://api.github.com/repos/owner/repo/pulls/17",
            ]

            def run_case(body, current_comment):
                fixture.write_text(
                    json.dumps({"pr": {**pr, "body": body}, "comments": [current_comment]}),
                    encoding="utf-8",
                )
                result = subprocess.run(
                    [sys.executable, ".github/scripts/check_coderabbit_comment.py"],
                    cwd=root / "base",
                    env=env,
                    capture_output=True,
                    text=True,
                )
                provenance = json.loads(trace.read_text(encoding="utf-8"))
                self.assertIsNotNone(provenance["entry"], result.stderr)
                self.assertIsNotNone(provenance["validator"], result.stderr)
                self.assertEqual(
                    Path(provenance["entry"]).resolve(),
                    base_scripts / "check_coderabbit_comment.py",
                )
                self.assertEqual(
                    Path(provenance["validator"]).resolve(), base_scripts / "check_pr_body.py"
                )
                self.assertEqual(provenance["requests"], expected_requests)
                return result

            baseline = {}
            for name, body, current_comment, status, diagnostic in cases:
                with self.subTest(case=name, head="original"):
                    result = run_case(body, current_comment)
                    self.assertEqual(result.returncode, status, result.stderr)
                    self.assertIn(diagnostic, result.stderr)
                    baseline[name] = (result.returncode, result.stdout, result.stderr)

            (head_scripts / "check_coderabbit_comment.py").write_text(
                "print('ТОЧКА ВХОДА HEAD ВЫПОЛНЕНА')\n", encoding="utf-8"
            )
            (head_scripts / "check_pr_body.py").write_text(
                "raise RuntimeError('ВАЛИДАТОР HEAD ИМПОРТИРОВАН')\n", encoding="utf-8"
            )
            for name, body, current_comment, _, _ in cases:
                with self.subTest(case=name, head="replaced"):
                    result = run_case(body, current_comment)
                    self.assertEqual(
                        (result.returncode, result.stdout, result.stderr), baseline[name]
                    )

            head_result = subprocess.run(
                [sys.executable, ".github/scripts/check_coderabbit_comment.py"],
                cwd=root / "head",
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(head_result.returncode, 0, head_result.stderr)
            self.assertIn("ТОЧКА ВХОДА HEAD ВЫПОЛНЕНА", head_result.stdout)


if __name__ == "__main__":
    unittest.main()
