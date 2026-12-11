# Адаптировано из anki-deck-toolkit, AGPL-3.0: 0ffbb13db03301a615e4187d0d2745146d547f7e.
import unittest

from check_pr_body import REQUIRED, is_automation_pr, validate


def valid_body():
    return "\n\n".join(f"## {name}\n\nФакт." for name in REQUIRED)


class PrBodyTests(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(validate(valid_body()), [])
        self.assertEqual(validate(valid_body().replace("\n", "\r\n")), [])
        self.assertEqual(
            validate(valid_body().replace("## CI", "## Безопасность\n\nФакт.\n\n## CI")), []
        )

    def test_length(self):
        body = valid_body()
        body += "日" * (10000 - len(body))
        self.assertEqual(validate(body), [])
        self.assertTrue(validate(body + "字"))

    def test_order_and_duplicates(self):
        body = valid_body()
        self.assertTrue(validate(body.replace("## Цель", "## CI")))
        self.assertTrue(
            validate(
                body.replace("## Цель", "## Проверки").replace(
                    "## Проверки\n\nФакт.\n\n## CI", "## Цель\n\nФакт.\n\n## CI"
                )
            )
        )

    def test_hidden_heading(self):
        for hidden in (
            "<!--\n## Цель\n-->",
            "```md\n## Цель\n```",
            "> ## Цель",
            "    ## Цель",
            "<div>\n## Цель\n</div>\n",
            "- пункт\n  ## Цель",
            "## Це<!--x-->ль",
        ):
            with self.subTest(hidden=hidden):
                self.assertTrue(validate(valid_body().replace("## Цель", hidden)))

    def test_placeholders(self):
        for empty in (
            "",
            "TODO",
            "- [ ] TBD",
            "1. уточнить",
            "<!-- текст -->",
            "```\nтекст\n```",
            "> текст",
            "    текст",
            "---",
            "- **…**",
        ):
            with self.subTest(empty=empty):
                self.assertTrue(validate(valid_body().replace("Факт.", empty, 1)))

    def test_bot_identity(self):
        pr = {"user": {"login": "renovate[bot]", "type": "Bot"}, "head": {"ref": "renovate/python"}}
        self.assertTrue(is_automation_pr({"pull_request": pr}))
        pr["user"]["type"] = "User"
        self.assertFalse(is_automation_pr({"pull_request": pr}))
