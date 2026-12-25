"""Проверка решений публикации без записи в GitHub и AnkiWeb."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import deploy
import package_addon
import release


class Publication(unittest.TestCase):
    def test_numeric(self):
        self.assertGreater(release.semver("v0.10.0"), release.semver("v0.9.9"))
        for bad in ["v0.01.1", "v1.1", "v1.0.0\n", "1.2.3", "v1.2.3;exit"]:
            with self.assertRaises(ValueError):
                release.semver(bad)

    def test_notes(self):
        first = "## [Unreleased]\n## [0.2.0]\n"
        for text in ["", first, first + "- a\n" + first]:
            with self.assertRaises(ValueError):
                release.notes(text, "v0.2.0", None)
        body = release.notes(
            first + "- [a](url)\n## [0.1.1]\n- b\n## [0.1.0]\n- c", "v0.2.0", (0, 1, 0)
        )
        self.assertEqual(body, "- [a](url)\n\n- b")

    def test_notes_group_categories(self):
        text = """## [Unreleased]
- Будущее
## [0.2.0] - 2026-01-02
### Исправлено
- [Ссылка](url)
  продолжение

```md
### Пример
## [9.9.9]
```
### Другое
- Первый пункт
## [0.1.1]
### Добавлено
- Возможность
### Исправлено
- Ранее
### Другое
- Второй пункт
## [0.1.0]
- Старый выпуск"""
        expected = """### Добавлено

- Возможность

### Исправлено

- [Ссылка](url)
  продолжение

```md
### Пример
## [9.9.9]
```

- Ранее

### Другое

- Первый пункт

- Второй пункт"""
        self.assertEqual(release.notes(text, "v0.2.0", (0, 1, 0)), expected)
        self.assertEqual(release.notes(text, "v0.2.0", None), "- Старый выпуск\n\n" + expected)

    def test_notes_curated_block_matches_predecessor(self):
        curated = """### Добавлено

- Итоговая возможность

### Ограничения

- Известное ограничение"""
        block = f"<!-- release-notes:start from=v0.1.0 -->\n{curated}\n<!-- release-notes:end -->\n"
        tail = (
            "## [0.2.0]\n### Исправлено\n- Промежуточное исправление\n## [0.1.0]\n- Старый выпуск"
        )
        text = "## [Unreleased]\n" + block + tail
        self.assertEqual(release.notes(text, "v0.2.0", (0, 1, 0)), curated)
        self.assertEqual(
            release.notes(text.replace(block, ""), "v0.2.0", None),
            "- Старый выпуск\n\n### Исправлено\n\n- Промежуточное исправление",
        )
        with self.assertRaisesRegex(ValueError, "не соответствует предыдущему выпуску"):
            release.notes(text, "v0.2.0", (0, 2, 0))
        end = "<!-- release-notes:end -->\n"
        second = "<!-- release-notes:start from=v0.1.0 -->\n- Ещё\n" + end
        for broken in (
            text.replace(block, block.removesuffix(end)),
            text.replace(block, block.removeprefix("<!-- release-notes:start from=v0.1.0 -->\n")),
            text.replace(curated, ""),
            text.replace("from=v0.1.0", "from=bad"),
            "## [Unreleased]\n" + block + end + tail,
            "## [Unreleased]\n" + block + second + tail,
        ):
            with self.assertRaises(ValueError):
                release.notes(broken, "v0.2.0", (0, 1, 0))

    def test_notes_curated_block_preserves_indented_code_and_rejects_blank(self):
        curated = "    example()\n\n### Пример\n\n- Итог"
        block = (
            "<!-- release-notes:start from=v0.1.0 -->\n\n"
            f"{curated}\n \t\n<!-- release-notes:end -->\n"
        )
        tail = "## [0.2.0]\n- Исправление\n## [0.1.0]\n- Старый выпуск"
        text = "## [Unreleased]\n" + block + tail
        self.assertEqual(release.notes(text, "v0.2.0", (0, 1, 0)), curated)
        for blank in ("", "   \n\t\n"):
            empty = (
                "## [Unreleased]\n<!-- release-notes:start from=v0.1.0 -->\n"
                f"{blank}<!-- release-notes:end -->\n" + tail
            )
            with self.assertRaisesRegex(ValueError, "Пустой блок release notes"):
                release.notes(empty, "v0.2.0", (0, 1, 0))

    def test_notes_curated_block_respects_markdown_structure(self):
        curated = """### Исправлено

- Итог

```md
<!-- release-notes:end -->
<!-- release-notes:start from=v0.1.0 -->
```

    <!-- release-notes:end -->"""
        prefix = """## [Unreleased]
```md
<!-- release-notes:start from=v0.1.0 -->
<!-- release-notes:end -->
```
"""
        block = f"<!-- release-notes:start from=v0.1.0 -->\n{curated}\n<!-- release-notes:end -->\n"
        tail = "## [0.2.0]\n- Исправление\n## [0.1.0]\n- Старый выпуск"
        text = prefix + block + tail
        self.assertEqual(release.notes(text, "v0.2.0", (0, 1, 0)), curated)
        second = "<!-- release-notes:start from=v0.1.0 -->\n- Повтор\n<!-- release-notes:end -->\n"
        for broken, message in (
            (prefix + block + second + tail, "Повторный блок"),
            (prefix + block + "<!-- release-notes:end -->\n" + tail, "Завершение без начала"),
            (
                prefix + block.removesuffix("<!-- release-notes:end -->\n") + tail,
                "Незавершённый блок",
            ),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                release.notes(broken, "v0.2.0", (0, 1, 0))

    def test_notes_curated_block_ignores_hidden_html_markers(self):
        hidden_comment = """<!--
<!-- release-notes:start from=v0.1.0 -->
- Скрытый текст
<!-- release-notes:end -->
-->"""
        hidden_block = """<div>
<!-- release-notes:start from=v0.1.0 -->
- Скрытый текст
<!-- release-notes:end -->
</div>"""
        block = "<!-- release-notes:start from=v0.1.0 -->\n- Видимое\n<!-- release-notes:end -->\n"
        tail = "## [0.2.0]\n- Исправление\n## [0.1.0]\n- Старый выпуск"
        fallback = release.notes("## [Unreleased]\n" + tail, "v0.2.0", (0, 1, 0))
        with self.assertRaisesRegex(ValueError, "Завершение без начала release notes"):
            release.notes("## [Unreleased]\n" + hidden_comment + "\n" + tail, "v0.2.0", (0, 1, 0))
        result = release.notes(
            "## [Unreleased]\n" + hidden_block + "\n\n" + tail, "v0.2.0", (0, 1, 0)
        )
        self.assertEqual(result, fallback)
        self.assertNotIn("Скрытый текст", result)
        self.assertEqual(
            release.notes(
                "## [Unreleased]\n" + hidden_block + "\n\n" + block + tail,
                "v0.2.0",
                (0, 1, 0),
            ),
            "- Видимое",
        )

    def test_id(self):
        for value in ["", "0", "01", "4294967296", "１", "5\n", "4e1", " 8", "5;exit"]:
            with patch.dict(os.environ, ADDON_ID=value), self.assertRaises(ValueError):
                deploy.inputs()

    def test_provenance(self):
        for event, ref, repo in [
            ("pull_request", "heads/main", release.REPO),
            ("push", "tags/v0.1.0", release.REPO),
            ("push", "heads/main", "fork/toolkit"),
        ]:
            with (
                patch.dict(
                    os.environ,
                    GITHUB_EVENT_NAME=event,
                    GITHUB_REF="refs/" + ref,
                    GITHUB_REPOSITORY=repo,
                ),
                self.assertRaises(ValueError),
            ):
                release.current()

    def test_existing(self):
        with (
            patch.object(release, "current", return_value="new"),
            patch.object(release, "main_push", return_value="new"),
            patch.object(release, "assets", return_value={"a": "digest"}),
            patch.object(release, "api") as api,
        ):
            published = {"draft": False, "target_commitish": "old", "assets": []}
            with patch.object(release, "state", return_value=("old", published, None)):
                release.publish()
            api.assert_not_called()
            for target, item in [("bad", published), ("new", None)]:
                with (
                    patch.object(release, "state", return_value=(target, item, None)),
                    self.assertRaises(ValueError),
                ):
                    release.publish()
            api.assert_not_called()
            with self.assertRaises(ValueError):
                release.validate(
                    {"assets": [{"name": "a", "digest": "bad"}]}, {"a": "digest"}, True
                )

    def test_delivery(self):
        with patch.dict(os.environ, DEPLOY="false"), patch.object(deploy, "fetch") as fetch:
            deploy.prepare()
            fetch.assert_not_called()

    def test_download_rejects_substitution_without_passing_credentials(self):
        with (
            patch.dict(os.environ, GH_TOKEN="test", PASSWORD="test"),
            patch.object(deploy.subprocess, "run") as download,
            patch.object(deploy, "checksum", return_value="0" * 64),
            self.assertRaises(ValueError),
        ):
            deploy.fetch()
        self.assertEqual(download.call_args.kwargs["env"], {"PATH": os.environ["PATH"]})
        self.assertIn(
            "https://raw.githubusercontent.com/danny900714/upload-anki-addon/"
            f"{deploy.REVISION}/dist/index.js",
            download.call_args.args[0],
        )

    def test_package_verification_detects_replaced_files(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for name in package_addon.files():
                (folder / name).write_bytes(b"original")
            (folder / "SHA256SUMS").write_bytes(package_addon.sums(folder))
            for name in package_addon.files():
                (folder / name).write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    package_addon.verify(folder)
                (folder / name).write_bytes(b"original")

    def test_uploader_action_must_be_present_and_intact(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "uploader.mjs"
            with patch.object(deploy, "ACTION", path), patch.object(deploy, "DIGEST", "digest"):
                with self.assertRaises(ValueError):
                    deploy.ensure_action()
                path.write_text("bundle", "utf8")
                with patch.object(deploy, "DIGEST", deploy.checksum(path)):
                    deploy.ensure_action()
                    path.write_text("changed", "utf8")
                    with self.assertRaises(ValueError):
                        deploy.ensure_action()

    def test_api_handles_empty_delete_response(self):
        with patch.object(release.subprocess, "check_output", return_value=b"") as output:
            self.assertIsNone(release.api("releases/1", method="DELETE"))
        self.assertEqual(
            output.call_args.args[0],
            ["gh", "api", f"{release.ROOT}/releases/1", "--method", "DELETE"],
        )

    def test_annotated_tag_predecessor_is_resolved(self):
        item = {"tag_name": "v0.1.0", "target_commitish": "commit-sha"}
        calls = []

        def api(path):
            calls.append(path)
            if path == "git/ref/tags/v0.1.0":
                return {"object": {"type": "tag", "sha": "tag-sha"}}
            if path == "git/tags/tag-sha":
                return {"object": {"type": "commit", "sha": "commit-sha"}}
            raise AssertionError(path)

        with (
            patch.object(release, "api", api),
            patch.object(release.subprocess, "run") as download,
            patch.object(release, "checksum", return_value="digest"),
        ):
            release.download_previous(item, "archive.ankiaddon", "sha256:digest")
        self.assertEqual(calls, ["git/ref/tags/v0.1.0", "git/tags/tag-sha"])
        download.assert_called_once()

    def test_stale_untagged_draft_is_replaced(self):
        tags = []
        releases = [
            {
                "id": 1,
                "draft": True,
                "tag_name": "v2.3.4",
                "name": "v2.3.4",
                "target_commitish": "a" * 40,
                "author": {"login": "github-actions[bot]"},
                "body": "## [Unreleased]\n## [2.3.4]\n- Старое",
                "assets": [],
            }
        ]
        deleted = []
        uploaded = []
        expected = {"one": "sha256:one"}

        def api(path, **body):
            if path == "releases":
                draft = dict(body, id=2, assets=[])
                releases.append(draft)
                return draft
            if path == "releases/1":
                if body:
                    self.assertEqual(body, {"method": "DELETE"})
                    deleted.append(1)
                    releases.remove(next(r for r in releases if r["id"] == 1))
                    return None
                return next(r for r in releases if r["id"] == 1)
            self.assertEqual(path, "releases/2")
            draft = next(r for r in releases if r["id"] == 2)
            if body:
                self.assertEqual(body, {"method": "PATCH", "draft": False})
                draft["draft"] = False
                tags.append({"name": release.TAG, "commit": {"sha": "sha"}})
            return draft

        def upload(args, check):
            name = release.Path(args[args.index("--input") + 1]).name
            self.assertTrue(check)
            uploaded.append(name)
            draft = next(r for r in releases if r["id"] == 2)
            draft["assets"].append({"name": name, "digest": "sha256:" + name})

        with (
            patch.object(release, "TAG", "v2.3.4"),
            patch.object(
                release.Path, "read_text", return_value="## [Unreleased]\n## [2.3.4]\n- Тест"
            ),
            patch.object(release, "api", api),
            patch.object(release, "current", return_value="sha"),
            patch.object(release, "main_push", return_value="sha"),
            patch.object(
                release, "pages", side_effect=lambda path: tags if path == "tags" else releases
            ),
            patch.object(release, "assets", return_value=expected),
            patch.object(release.subprocess, "run", upload),
        ):
            release.publish()
            self.assertEqual(deleted, [1])
            self.assertEqual(uploaded, ["one"])
            self.assertFalse(releases[0]["draft"])

    def test_foreign_draft_is_not_deleted(self):
        draft = {
            "id": 1,
            "draft": True,
            "tag_name": "v2.3.4",
            "name": "v2.3.4",
            "target_commitish": "a" * 40,
            "author": {"login": "owner"},
            "body": "- Старое",
            "assets": [],
        }
        with (
            patch.object(release, "TAG", "v2.3.4"),
            patch.object(
                release.Path, "read_text", return_value="## [Unreleased]\n## [2.3.4]\n- Тест"
            ),
            patch.object(release, "current", return_value="sha"),
            patch.object(release, "main_push", return_value="sha"),
            patch.object(
                release, "pages", side_effect=lambda path: [] if path == "tags" else [draft]
            ),
            patch.object(release, "assets", return_value={"one": "sha256:one"}),
            patch.object(release, "api") as api,
            patch.object(release.subprocess, "run") as upload,
        ):
            with self.assertRaisesRegex(ValueError, "Конфликт черновика"):
                release.publish()
            api.assert_not_called()
            upload.assert_not_called()

    def test_changed_draft_is_not_deleted(self):
        draft = {
            "id": 1,
            "draft": True,
            "tag_name": "v2.3.4",
            "name": "v2.3.4",
            "target_commitish": "a" * 40,
            "author": {"login": "github-actions[bot]"},
            "body": "- Старое",
            "assets": [],
        }
        calls = []

        def api(path, **body):
            calls.append((path, body))
            self.assertEqual(path, "releases/1")
            self.assertEqual(body, {})
            return {**draft, "target_commitish": "b" * 40}

        with (
            patch.object(release, "TAG", "v2.3.4"),
            patch.object(
                release.Path, "read_text", return_value="## [Unreleased]\n## [2.3.4]\n- Тест"
            ),
            patch.object(release, "current", return_value="sha"),
            patch.object(release, "main_push", return_value="sha"),
            patch.object(
                release, "pages", side_effect=lambda path: [] if path == "tags" else [draft]
            ),
            patch.object(release, "assets", return_value={"one": "sha256:one"}),
            patch.object(release, "api", api),
            patch.object(release.subprocess, "run") as upload,
        ):
            with self.assertRaisesRegex(ValueError, "Конфликт черновика"):
                release.publish()
            upload.assert_not_called()
        self.assertEqual(calls, [("releases/1", {})])

    def test_previous_artifact_must_match_send_time_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            archive = folder / "a.ankiaddon"
            archive.write_bytes(b"archive")
            expected = "sha256:" + release.checksum(archive)
            with patch.object(
                release,
                "predecessor_releases",
                return_value=[({}, archive.name, expected)],
            ):
                release.verify_previous(folder)
                extra = folder / "extra.ankiaddon"
                extra.write_bytes(b"extra")
                release.verify_previous(folder)
                extra.unlink()
                archive.write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    release.verify_previous(folder)
            with (
                patch.object(
                    release,
                    "predecessor_releases",
                    return_value=[({}, "missing.ankiaddon", expected)],
                ),
                self.assertRaises(ValueError),
            ):
                release.verify_previous(folder)

    def test_empty_starter_is_replaced_only_in_verified_draft(self):
        releases = []
        tags = []
        uploaded = []
        deleted = []
        expected = {"one": "sha256:one"}

        def api(path, **body):
            if path == "releases":
                draft = dict(
                    body,
                    id=1,
                    assets=[
                        {
                            "id": 9,
                            "name": "one",
                            "digest": None,
                            "size": 0,
                            "state": "starter",
                        }
                    ],
                )
                releases.append(draft)
                return draft
            if path == "releases/assets/9":
                self.assertEqual(body, {"method": "DELETE"})
                deleted.append(9)
                releases[0]["assets"] = [
                    asset for asset in releases[0]["assets"] if asset["id"] != 9
                ]
                return {}
            self.assertEqual(path, "releases/1")
            if body:
                self.assertEqual(body, {"method": "PATCH", "draft": False})
                releases[0]["draft"] = False
                tags.append({"name": release.TAG, "commit": {"sha": "sha"}})
            return releases[0]

        def upload(args, check):
            name = release.Path(args[args.index("--input") + 1]).name
            self.assertTrue(check)
            uploaded.append(name)
            releases[0]["assets"].append({"name": name, "digest": "sha256:" + name})

        with (
            patch.object(release, "TAG", "v2.3.4"),
            patch.object(
                release.Path, "read_text", return_value="## [Unreleased]\n## [2.3.4]\n- Тест"
            ),
            patch.object(release, "api", api),
            patch.object(release, "current", return_value="sha"),
            patch.object(release, "main_push", return_value="sha"),
            patch.object(
                release, "pages", side_effect=lambda path: tags if path == "tags" else releases
            ),
            patch.object(release, "assets", return_value=expected),
            patch.object(release.subprocess, "run", upload),
        ):
            release.publish()
            self.assertEqual(deleted, [9])
            self.assertEqual(uploaded, ["one"])
            self.assertFalse(releases[0]["draft"])

    def test_partial_release_resumes_without_replacing_assets(self):
        releases = []
        tags = []
        uploaded = []

        def api(path, **body):
            if path == "releases":
                draft = dict(body, id=1, assets=[])
                releases.append(draft)
                return draft
            self.assertEqual(path, "releases/1")
            if body:
                self.assertEqual(body, {"method": "PATCH", "draft": False})
                releases[0]["draft"] = False
                tags.append({"name": release.TAG, "commit": {"sha": "sha"}})
            return releases[0]

        def upload(args, check):
            name = release.Path(args[args.index("--input") + 1]).name
            self.assertTrue(check)
            self.assertNotIn(name, uploaded)
            uploaded.append(name)
            releases[0]["assets"].append({"name": name, "digest": "sha256:" + name})
            if len(uploaded) == 1:
                raise TimeoutError

        expected = {"one": "sha256:one", "two": "sha256:two"}
        with (
            patch.object(release, "TAG", "v2.3.4"),
            patch.object(
                release.Path, "read_text", return_value="## [Unreleased]\n## [2.3.4]\n- Тест"
            ),
            patch.object(release, "api", api),
            patch.object(release, "current", return_value="sha"),
            patch.object(release, "main_push", return_value="sha"),
            patch.object(
                release, "pages", side_effect=lambda path: tags if path == "tags" else releases
            ),
            patch.object(release, "assets", return_value=expected),
            patch.object(release.subprocess, "run", upload),
        ):
            with self.assertRaises(TimeoutError):
                release.publish()
            self.assertTrue(releases[0]["draft"])
            release.publish()
            release.publish()
            self.assertCountEqual(uploaded, expected)
            self.assertEqual(len(releases), 1)
            self.assertFalse(releases[0]["draft"])

    def test_acceptance_and_delivery_select_predecessors_for_their_goal(self):
        def published(number):
            return {
                "draft": False,
                "immutable": True,
                "tag_name": f"v0.0.{number}",
                "target_commitish": str(number) * 40,
                "assets": [{"name": f"anki-toolkit-0.0.{number}.ankiaddon", "digest": "sha256:d"}],
            }

        def pages(path):
            if path == "releases":
                return [published(i) for i in [2, 1, 3]]
            if path == f"commits/{'2' * 40}/statuses":
                return [{"context": "ankiweb/v0.0.2/23/d", "state": "success"}]
            return []

        # Обычная приёмка не требует подтверждения доставки AnkiWeb.
        with (
            patch.dict(os.environ, ADDON_ID="24"),
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(release, "pages", pages),
            patch.object(release, "download_previous") as download,
        ):
            release.previous_packages()
            self.assertEqual(
                [call.args[0] for call in download.call_args_list],
                [published(3)],
            )

        # Выпуск с подтверждением должен оставаться доступным для приёмки.
        current = {
            **published(4),
            "tag_name": "v0.0.4",
            "target_commitish": "4" * 40,
            "assets": [{"name": "anki-toolkit-0.0.4.ankiaddon", "digest": "sha256:d"}],
        }
        with (
            patch.dict(os.environ, ADDON_ID="23"),
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(release, "stable_releases", return_value=[current]),
            patch.object(
                release,
                "delivery_state",
                side_effect=lambda sha, context: (
                    "success" if sha == "4" * 40 and context == "ankiweb/v0.0.4/23/d" else None
                ),
            ),
            patch.object(release, "download_previous") as download,
        ):
            release.previous_packages()
            self.assertEqual([call.args[0] for call in download.call_args_list], [current])

        # После публикации TAG приёмка сохраняет и последний выпуск строго ниже него.
        after_publish = [current, published(3), published(2), published(1)]

        def pages_after_publish(path):
            if path == "releases":
                return after_publish
            if path == f"commits/{'2' * 40}/statuses":
                return [{"context": "ankiweb/v0.0.2/23/d", "state": "success"}]
            return []

        with (
            patch.dict(os.environ, ADDON_ID="23"),
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(release, "pages", pages_after_publish),
        ):
            self.assertEqual(
                [item[0]["tag_name"] for item in release.predecessor_releases("acceptance")],
                ["v0.0.4", "v0.0.3", "v0.0.2"],
            )
            self.assertEqual(
                [item[0]["tag_name"] for item in release.predecessor_releases("delivery")],
                ["v0.0.3", "v0.0.2"],
            )

        # Подтверждённая доставка текущего TAG не должна обрывать поиск выпуска ниже него.
        def pages_current_delivered(path):
            if path == "releases":
                return after_publish
            if path == f"commits/{'4' * 40}/statuses":
                return [{"context": "ankiweb/v0.0.4/23/d", "state": "success"}]
            return []

        with (
            patch.dict(os.environ, ADDON_ID="23"),
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(release, "pages", pages_current_delivered),
        ):
            self.assertEqual(
                [item[0]["tag_name"] for item in release.predecessor_releases("acceptance")],
                ["v0.0.4", "v0.0.3"],
            )
            with self.assertRaisesRegex(ValueError, "подтверждённой доставки"):
                release.predecessor_releases("delivery")

        with (
            patch.dict(os.environ, ADDON_ID="23"),
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(
                release, "stable_releases", return_value=[dict(published(2), immutable=False)]
            ),
            patch.object(release, "pages", pages),
            self.assertRaisesRegex(ValueError, "неизменяемость"),
        ):
            release.predecessor_releases("acceptance")

        for goal, identifier, expected in [
            ("acceptance", "23", [3, 2]),
            ("acceptance", "", [3]),
            ("delivery", "23", [3, 2]),
            ("delivery", "", [3]),
        ]:
            with (
                patch.dict(os.environ, ADDON_ID=identifier),
                patch.object(release, "TAG", "v0.0.4"),
                patch.object(release, "pages", pages),
            ):
                self.assertEqual(
                    [item[0] for item in release.predecessor_releases(goal)],
                    [published(i) for i in expected],
                )

        with (
            patch.dict(os.environ, ADDON_ID="24"),
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(release, "pages", pages),
            self.assertRaisesRegex(ValueError, "подтверждённой доставки"),
        ):
            release.predecessor_releases("delivery")

        with (
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(release, "stable_releases", return_value=[]),
            patch.dict(os.environ, ADDON_ID="23"),
        ):
            self.assertEqual(release.predecessor_releases("acceptance"), [])
            with self.assertRaisesRegex(ValueError, "подтверждённой доставки"):
                release.predecessor_releases("delivery")

    def test_release_list_is_retried_until_stable_and_fails_when_unstable(self):
        first = [{"tag_name": "v0.0.1", "draft": False, "prerelease": False, "assets": []}]
        second = [
            {"tag_name": "v0.0.2", "draft": False, "prerelease": False, "assets": []},
            *first,
        ]
        with patch.object(release, "pages", side_effect=[first, second, second, second]):
            self.assertEqual(
                [item["tag_name"] for item in release.stable_releases()],
                ["v0.0.2", "v0.0.1"],
            )
        with (
            patch.object(release, "pages", side_effect=[first, second] * 3),
            self.assertRaisesRegex(ValueError, "менялся"),
        ):
            list(release.stable_releases())

    def test_retry_after_main_moves_requires_latest_release_and_exact_bytes(self):
        tags = [{"name": release.TAG, "commit": {"sha": "original"}}]
        item = {
            "tag_name": release.TAG,
            "draft": False,
            "target_commitish": "original",
            "assets": [],
        }
        with (
            patch.object(release, "main_push", return_value="original"),
            patch.object(release, "api", return_value={"object": {"sha": "new"}}),
            patch.object(release, "pages", lambda path: tags if path == "tags" else [item]),
            patch.object(release, "assets", return_value={}) as assets,
        ):
            with self.assertRaises(ValueError):
                release.current()
            self.assertEqual(release.confirmed(), "original")
            assets.return_value = {"archive": "changed"}
            with self.assertRaises(ValueError):
                release.confirmed()
            assets.return_value = {}
            tags.append(
                {"name": f"v{release.semver(release.TAG)[0] + 1}.0.0", "commit": {"sha": "new"}}
            )
            with self.assertRaises(ValueError):
                release.confirmed()

    def test_delivery_success_or_unknown_is_never_retried(self):
        with (
            patch.dict(os.environ, DEPLOY="true"),
            patch.object(release, "state", return_value=("sha", None, None)),
            patch.object(release, "main_push", return_value="sha"),
            patch.object(release, "confirmed", return_value="sha"),
            patch.object(release, "unresolved_delivery", return_value=False),
            patch.object(deploy, "inputs", return_value={"addon-id": "23"}),
            patch.object(deploy, "checksum", return_value="digest"),
            patch.object(deploy, "fetch") as fetch,
        ):
            status = {"context": f"ankiweb/{release.TAG}/23/digest", "state": "pending"}
            with patch.object(release, "pages", return_value=[status]):
                with self.assertRaises(ValueError):
                    deploy.prepare()
                status["state"] = "success"
                deploy.prepare()
            fetch.assert_not_called()

    def test_existing_release_confirmed_after_main_moves(self):
        item = {
            "draft": False,
            "tag_name": release.TAG,
            "target_commitish": "a" * 40,
            "assets": [],
        }
        with (
            patch.object(release, "main_push", return_value="a" * 40),
            patch.object(release, "state", return_value=("a" * 40, item, None)),
            patch.object(release, "assets", return_value={}),
            patch.object(release, "current", side_effect=AssertionError("current")),
            patch.object(release, "api", side_effect=AssertionError("api")),
        ):
            release.publish()

    def test_unknown_previous_delivery_blocks_new_send(self):
        old = {
            "draft": False,
            "tag_name": "v0.0.3",
            "target_commitish": "3" * 40,
            "assets": [],
        }
        history = []
        base = "ankiweb/v0.0.3/23/digest"

        def pages(path):
            if path == "releases":
                return [old]
            if path == f"commits/{'3' * 40}/statuses":
                return history
            return []

        with (
            patch.dict(os.environ, ADDON_ID="23"),
            patch.object(release, "TAG", "v0.0.4"),
            patch.object(release, "pages", pages),
        ):
            cases = [
                ([{"context": base, "state": "pending"}], True),
                (
                    [
                        {"context": base, "state": "success"},
                        {"context": base, "state": "pending"},
                    ],
                    False,
                ),
                (
                    [
                        {"context": base, "state": "failure"},
                        {"context": base, "state": "pending"},
                    ],
                    False,
                ),
                (
                    [
                        {"context": base, "state": "success"},
                        {"context": base, "state": "error"},
                        {"context": base, "state": "pending"},
                    ],
                    False,
                ),
                (
                    [
                        {"context": base, "state": "pending"},
                        {"context": base, "state": "success"},
                    ],
                    True,
                ),
                ([{"context": "ankiweb/v0.0.3/24/digest", "state": "pending"}], False),
                ([{"context": "ankiweb/v0.0.3/23/other", "state": "pending"}], True),
                (
                    [
                        {"context": base, "state": "success"},
                        {"context": "ankiweb/v0.0.3/23/other", "state": "pending"},
                    ],
                    True,
                ),
            ]
            for entries, expected in cases:
                history[:] = entries
                self.assertEqual(release.unresolved_delivery("23"), expected, entries)

        with (
            patch.object(release, "confirmed", return_value="sha"),
            patch.object(release, "unresolved_delivery", return_value=True),
            self.assertRaisesRegex(ValueError, "предыдущей версии"),
        ):
            deploy.eligible({"addon-id": "23"})

    def test_version_and_changelog(self):
        release.notes(release.Path("CHANGELOG.md").read_text("utf8"), release.TAG, None)
        source = "__version__ = '2.3.4'  # версия\n# конец\n"
        with patch.object(release.Path, "read_text", return_value=source) as read:
            self.assertEqual(package_addon.version(), "2.3.4")
            read.return_value = source * 2
            with self.assertRaises(ValueError):
                package_addon.version()

    def test_calendar_versions(self):
        for value in ("26.9.5", "26.09.5"):
            self.assertEqual(package_addon.point(value), 260905)
        for value in ("26.11", "26.11.0"):
            self.assertEqual(package_addon.point(value), 261100)
        for value in ("26", "26.0", "26.13", "26.1.100", "26.11rc1", "26.11b1", "26.1.2.3"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                package_addon.point(value)

    def test_desktop_update(self):
        def project(root, pin, *, anki=None, aqt=None):
            (root / "pyproject.toml").write_text(
                f'[project]\ndependencies = ["aqt[qt]=={pin}"]', "utf8"
            )
            (root / "uv.lock").write_text(
                f'package = [{{name="anki", version="{anki or pin}"}}, '
                f'{{name="aqt", version="{aqt or pin}"}}]',
                "utf8",
            )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "minimum").mkdir()
            project(root / "minimum", "26.9.5")
            with patch.object(package_addon, "DESKTOP", root):
                for pin, expected in (("26.9.5", 260905), ("26.11", 261100)):
                    project(root, pin)
                    self.assertEqual(package_addon.bounds(), (260905, expected))
                self.assertEqual(deploy.branches(), "26.09.5-26.11+")
                package_addon.verify_host(root, "26.11", "26.11.0", "26.11")
                with self.assertRaisesRegex(ValueError, "Фактическая версия"):
                    package_addon.verify_host(root, "26.11", "26.9.5", "26.11")
                for pin in ("26.11rc1", "26.12"):
                    project(root, pin, anki="26.11", aqt="26.11")
                    with self.assertRaises(ValueError):
                        deploy.branches()
                # Обновление основного закрепления меняет только верхнюю границу.
                project(root, "27.01")
                self.assertEqual(package_addon.bounds(), (260905, 270100))
                self.assertEqual(deploy.branches(), "26.09.5-27.01+")
                # Минимум меняется отдельно и не затрагивает верхнюю границу.
                project(root / "minimum", "26.11")
                self.assertEqual(package_addon.bounds(), (261100, 270100))
                self.assertEqual(deploy.branches(), "26.11-27.01+")
                project(root, "26.11")
                project(root / "minimum", "26.12")
                with self.assertRaisesRegex(ValueError, "Стенд старше"):
                    package_addon.bounds()
                project(root / "minimum", "26.9.5")
                project(root, "26.11", anki="26.9.5")
                with self.assertRaisesRegex(ValueError, "anki"):
                    package_addon.bounds()
                project(root, "26.11", aqt="26.9.5")
                with self.assertRaisesRegex(ValueError, "aqt"):
                    package_addon.bounds()

    def test_prepare_blocks_unconfirmed_predecessor_before_fetch(self):
        with (
            patch.dict(os.environ, DEPLOY="true"),
            patch.object(release, "state", return_value=("sha", None, None)),
            patch.object(release, "main_push", return_value="sha"),
            patch.object(release, "confirmed", return_value="sha"),
            patch.object(deploy, "inputs", return_value={"addon-id": "23"}),
            patch.object(release, "unresolved_delivery", return_value=False),
            patch.object(release, "delivery_state", return_value=None),
            patch.object(deploy, "checksum", return_value="digest"),
            patch.object(
                release,
                "predecessor_releases",
                side_effect=ValueError("Нет подтверждённой доставки предшественника AnkiWeb"),
            ),
            patch.object(deploy, "fetch") as fetch,
            self.assertRaisesRegex(ValueError, "подтверждённой доставки"),
        ):
            deploy.prepare()
        fetch.assert_not_called()

    def test_invalid_command(self):
        with patch.object(release, "api") as api, patch.object(release, "verify") as verify:
            for args in ([], ["pubish"], ["publish", "check"]):
                with self.assertRaises(SystemExit):
                    release.main(args)
            api.assert_not_called()
            verify.assert_not_called()

    def test_stable_namespace(self):
        self.assertFalse(release.stable("build-7"))
        self.assertFalse(release.stable("v9.0.0-rc.1"))
        with self.assertRaises(ValueError):
            release.stable("v1.02.3")

    def test_delivery_records_pending_before_upload_and_success_only_after_confirmation(self):
        events = []
        context = "ankiweb/v2.3.4/23/digest"
        statuses = []

        def record(path, **body):
            self.assertEqual(path, "statuses/sha")
            self.assertEqual(body["context"], context)
            events.append(body["state"])
            statuses.insert(0, body)

        def upload(values):
            self.assertEqual(values["password"], "synthetic")
            events.append("upload")
            if len(events) == 2:
                raise TimeoutError

        def send(value=context, password="synthetic"):
            with patch.dict(
                os.environ, DEPLOY="true", CONTEXT=value, USERNAME="test", PASSWORD=password
            ):
                deploy.send()

        with (
            patch.object(release, "TAG", "v2.3.4"),
            patch.object(deploy, "inputs", side_effect=lambda: {"addon-id": "23"}),
            patch.object(deploy, "checksum", return_value="digest"),
            patch.object(release, "confirmed", return_value="sha") as confirmed,
            patch.object(release, "unresolved_delivery", return_value=False),
            patch.object(release, "pages", return_value=statuses),
            patch.object(release, "predecessor_releases", return_value=[]),
            patch.object(release, "api", record),
            patch.object(release, "verify_previous") as verify_previous,
            patch.object(deploy, "ensure_action") as ensure_action,
            patch.object(deploy, "invoke", upload),
        ):
            with self.assertRaises(ValueError):
                send(password="")
            for bad in (
                "delivery",
                context.replace("/23/", "/24/"),
                context + "x",
                context.replace("v2", "v3"),
            ):
                with self.assertRaises(ValueError):
                    send(bad)
            confirmed.side_effect = ValueError("Выпуск не подтверждён")
            with self.assertRaises(ValueError):
                send()
            confirmed.side_effect = None
            self.assertEqual(events, [])
            verify_previous.side_effect = ValueError("Предшественник")
            with self.assertRaises(ValueError):
                send()
            self.assertEqual(events, [])
            verify_previous.side_effect = None
            ensure_action.side_effect = ValueError("Загрузчик")
            with self.assertRaises(ValueError):
                send()
            self.assertEqual(events, [])
            ensure_action.side_effect = None
            with self.assertRaises(TimeoutError):
                send()
            for state in ("pending", "error"):
                statuses[0]["state"] = state
                with self.assertRaises(ValueError):
                    send()
            self.assertEqual(events, ["pending", "upload"])
            statuses[0]["state"] = "failure"
            send()
            send()
            self.assertEqual(events[2:], ["pending", "upload", "success"])
