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

    def test_delivery_success_or_unknown_is_never_retried(self):
        with (
            patch.dict(os.environ, DEPLOY="true"),
            patch.object(release, "state", return_value=("sha", None, None)),
            patch.object(release, "current", return_value="sha"),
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
