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
