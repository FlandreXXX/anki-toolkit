"""Проверки счётчика без учётных данных и обращения к внешним сервисам."""

import json
import os
import subprocess
import sys
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import ankiweb_downloads
from publish_badge import check_attempt, git, publish

OTHER = bytes.fromhex("0a 04 08 01 30 63")
TARGET_ID = 2104278619
TARGET = bytes.fromhex("08 db fc b2 eb 07")


def encode_varint(value: int) -> bytes:
    result = bytearray()
    while value >= 128:
        result.append(128 | (value & 127))
        value >>= 7
    result.append(value)
    return bytes(result)


def listing(value: bytes, target: bytes = TARGET) -> bytes:
    item = target + value
    return OTHER + bytes([10, len(item)]) + item


class BadgeTests(unittest.TestCase):
    def test_account(self):
        with TemporaryDirectory() as directory, patch("ankiweb_downloads.HTTPSConnection") as https:
            output = Path(directory) / "output"
            client = https.return_value
            login, items = MagicMock(), MagicMock()
            login.__enter__.return_value = login
            items.__enter__.return_value = items
            login.status = items.status = 200
            login.length = items.length = 0
            login.getheaders.return_value = [("Set-Cookie", "ankiweb=session; Secure; HttpOnly")]
            login.read.return_value = b"\x08\x01"
            target = b"\x08" + encode_varint(ankiweb_downloads.configured_addon())
            items.read.return_value = listing(b"\x30\xac\x02", target)
            client.getresponse.side_effect = [login, items]
            env = {"USERNAME": "u", "PASSWORD": "p", "GITHUB_OUTPUT": str(output)}
            with patch.dict(os.environ, env):
                ankiweb_downloads.main()
            https.assert_called_once_with("ankiweb.net", timeout=30)
            first, second = client.request.call_args_list
            self.assertEqual(first.args[:3], ("POST", "/svc/account/login", b"\x0a\x01u\x12\x01p"))
            self.assertEqual(second.args[:3], ("POST", "/svc/shared/list-mine", b""))
            self.assertEqual(second.args[3]["Cookie"], "has_auth=1; ankiweb=session")
            self.assertEqual(output.read_text(), "downloads=300\n")

    def test_failure_is_private(self):
        with (
            patch("ankiweb_downloads.HTTPSConnection") as https,
            patch.dict(os.environ, USERNAME="u", PASSWORD="p"),
        ):
            client = https.return_value
            response = client.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.length = 0
            response.read.return_value = b"\x08\x03"
            for error in (None, TimeoutError("session")):
                client.request.side_effect = error
                with self.assertRaises(SystemExit) as exc:
                    ankiweb_downloads.main()
                self.assertNotIn("session", str(exc.exception))
            self.assertEqual(client.request.call_count, 2)

    def test_invalid_response(self):
        response = MagicMock(status=200, length=0, chunked=False, headers={})
        response.read.return_value = b"abc"
        with self.assertRaises(ValueError):
            ankiweb_downloads.read_message(response, 2)
        response.read.assert_called_once_with(3)
        response.length = 1
        with self.assertRaises(ValueError):
            ankiweb_downloads.read_message(response, 4)
        response.length = None
        response.headers = {"Content-Length": "abc"}
        with self.assertRaises(ValueError):
            ankiweb_downloads.read_message(response, 4)
        response.headers = {}
        self.assertEqual(ankiweb_downloads.read_message(response, 4), b"abc")

    def test_counter(self):
        zero = listing(b"\x30\x00")
        self.assertEqual(ankiweb_downloads.downloads(zero, TARGET_ID), 0)
        self.assertEqual(ankiweb_downloads.downloads(listing(b""), TARGET_ID), 0)
        fixed = b"\x3d\x01\x02\x03\x04" + b"\x39" + b"\x01" * 8
        self.assertEqual(
            ankiweb_downloads.downloads(fixed + listing(b"\x30\xac\x02"), TARGET_ID), 300
        )
        for data in (
            OTHER,
            zero + zero,
            zero[:-1],
            listing(b"\x30\x00\x30\x00"),
            listing(b"\x30\x80\x80\x80\x80\x10"),
            listing(b"\x35\x01\x02\x03\x04"),
            listing(b"\x31" + b"\x00" * 8),
            b"\x09" + TARGET + b"\x30\x00",
            b"\x3d\x01\x02",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                ankiweb_downloads.downloads(data, TARGET_ID)

    def test_attempt(self):
        with patch.dict(os.environ, {"READ_ATTEMPT": "1", "GITHUB_RUN_ATTEMPT": "1"}):
            check_attempt()
        for env in (
            {"READ_ATTEMPT": "1", "GITHUB_RUN_ATTEMPT": "2"},
            {"GITHUB_RUN_ATTEMPT": "1"},
        ):
            with patch.dict(os.environ, env, clear=True), self.assertRaises(SystemExit) as exc:
                check_attempt()
            self.assertIn("Повторите весь запуск", str(exc.exception))

    def test_entrypoint(self):
        script = Path(__file__).resolve().parent / "publish_badge.py"
        env = {**os.environ, "READ_ATTEMPT": "1", "GITHUB_RUN_ATTEMPT": "2", "DOWNLOADS": "42"}
        with TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-I", "-X", "utf8", str(script)],
                cwd=directory,
                env=env,
                capture_output=True,
                encoding="utf-8",
                check=False,
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Повторите весь запуск", result.stderr)

    def test_publication(self):
        with TemporaryDirectory() as directory, chdir(directory):
            git("init", "--bare", "remote")
            git("init", "-b", "main", "work")
            with chdir("work"):
                git("remote", "add", "origin", "../remote")
                git(
                    "-c",
                    "user.name=test",
                    "-c",
                    "user.email=test@example.org",
                    "commit",
                    "--allow-empty",
                    "-m",
                    "База",
                )
                base = git("rev-parse", "HEAD")
                publish("0")
                first = git("ls-remote", "origin", "refs/heads/badges").split()[0]
                self.assertEqual(git("rev-list", "--parents", "-1", first), first)
                self.assertEqual(git("ls-tree", "--name-only", first), "ankiweb-downloads.json")
                publish("0")
                for invalid in ("", "-1", "1.5", "4294967296", "0\nx=1"):
                    with self.assertRaises(ValueError):
                        publish(invalid)
                self.assertEqual(git("ls-remote", "origin").split()[0], first)
                publish("42")
                last = git("ls-remote", "origin").split()[0]
                self.assertEqual(git("rev-parse", last + "^"), first)
                self.assertEqual(
                    json.loads(git("show", last + ":ankiweb-downloads.json")),
                    {
                        "schemaVersion": 1,
                        "label": "AnkiWeb downloads",
                        "message": "42",
                        "color": "blue",
                    },
                )
                self.assertEqual(git("rev-parse", "main"), base)
                blob = git("rev-parse", last + ":ankiweb-downloads.json")
                tree = git("mktree", data=f"100644 blob {blob}\tankiweb-downloads.json \n")
                foreign = git(
                    "-c",
                    "user.name=test",
                    "-c",
                    "user.email=test@example.org",
                    "commit-tree",
                    tree,
                    "-p",
                    last,
                    "-m",
                    "Другой файл",
                )
                git("push", "origin", f"{foreign}:refs/heads/badges")
                with self.assertRaises(ValueError):
                    publish("43")
                self.assertEqual(git("ls-remote", "origin").split()[0], foreign)
