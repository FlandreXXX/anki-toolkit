"""Проверка решений публикации без записи в GitHub и AnkiWeb."""

import os
import unittest
from unittest.mock import patch

import deploy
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

    def test_previous_includes_last_delivery_or_manual_release(self):
        def published(number):
            return {
                "draft": False,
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

        for identifier, expected in [("23", [3, 2]), ("24", [3, 1]), ("", [3])]:
            with (
                patch.dict(os.environ, ADDON_ID=identifier),
                patch.object(release, "TAG", "v0.0.4"),
                patch.object(release, "pages", pages),
                patch.object(release, "download_previous") as download,
            ):
                release.previous_packages()
                self.assertEqual(
                    [call.args[0] for call in download.call_args_list],
                    [published(i) for i in expected],
                )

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

    def test_delivery_records_pending_before_upload_and_success_only_after_confirmation(self):
        events = []

        def record(path, **body):
            self.assertEqual(path, "statuses/sha")
            self.assertEqual(body["context"], "delivery")
            events.append(body["state"])

        def upload(values):
            self.assertEqual(values["password"], "synthetic")
            events.append("upload")
            if len(events) == 2:
                raise TimeoutError

        with (
            patch.object(deploy, "inputs", side_effect=dict),
            patch.object(release, "confirmed", return_value="sha"),
            patch.object(release, "api", record),
            patch.object(deploy, "invoke", upload),
            patch.dict(os.environ, CONTEXT="delivery", USERNAME="test", PASSWORD=""),
        ):
            with self.assertRaises(ValueError):
                deploy.send()
            self.assertEqual(events, [])
            os.environ.update(USERNAME="test", PASSWORD="synthetic")
            with self.assertRaises(TimeoutError):
                deploy.send()
            self.assertEqual(events, ["pending", "upload"])
            os.environ.update(USERNAME="test", PASSWORD="synthetic")
            deploy.send()
            self.assertEqual(events[2:], ["pending", "upload", "success"])
